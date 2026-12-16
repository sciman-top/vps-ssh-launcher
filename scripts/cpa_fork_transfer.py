#!/usr/bin/env python3
"""Parameterized, hash-verified artifact transfer for CPA fork rollouts.

Replaces per-generation copy-pasted upload/sync scripts under ``outputs/`` with
two auditable subcommands:

- ``upload-binary``: verify a locally built fork binary, its ``build-manifest.json``
and overlay patch by SHA-256, upload the binary gzip-compressed via SFTP
(known_hosts RejectPolicy) to a validated ``/var/tmp/...`` stage directory on
the target profile (default ``bwg``), decompress it on the remote host, verify
both the compressed and the decompressed remote SHA-256 (the decompressed hash
is the identity every later stage pins), set 0755/0600 permissions, and remove
the transport copy.
- ``sync-image``: export a pinned fork image from ``--source-profile`` (default
``bwg``) via ``docker save | gzip -1``, verify SHA-256 locally, upload via SFTP to
``--target-profile`` (default ``aliyun``), verify remote SHA-256,
``docker load``, and confirm the loaded image ID matches ``--expected-image-id``.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shlex
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence, cast

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from vps_ssh_launcher import config as launcher_config  # noqa: E402

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_IMAGE_ID_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_IMAGE_REF_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9._-]+$")
_REMOTE_TMP_DIR_RE = re.compile(r"^/var/tmp/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_OVERLAYS_RE = re.compile(r"^[a-z0-9]+(?:[+-][a-z0-9]+)*$")
_PROFILE_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class _SftpLike(Protocol):
    def put(self, localpath: str, remotepath: str) -> Any: ...
    def get(self, remotepath: str, localpath: str) -> Any: ...
    def chmod(self, path: str, mode: int) -> Any: ...
    def close(self) -> Any: ...


class _ChannelLike(Protocol):
    def recv_exit_status(self) -> int: ...


class _StreamLike(Protocol):
    channel: _ChannelLike

    def read(self) -> bytes: ...


class _SshClientLike(Protocol):
    def open_sftp(self) -> _SftpLike: ...
    def exec_command(self, command: str) -> tuple[Any, _StreamLike, _StreamLike]: ...
    def close(self) -> Any: ...


Connector = Callable[[str], _SshClientLike]


class _AuthArgs:
    password = None
    password_stdin = False
    key = None
    allow_agent = False


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def gzip_file(source: Path, target: Path) -> str:
    """Compress ``source`` to a level-6 gzip file at ``target``; return its sha256.

    The fork binary is ~87 MB and the cross-border uplink measured ~0.35 MB/s
    (2026-12-15), so the transport copy is compressed and expanded back on the
    remote host; the decompressed bytes are what every later stage pins by the
    original SHA-256, so compression cannot drift the verified identity.
    """

    with (
        source.open("rb") as source_handle,
        gzip.open(target, "wb", compresslevel=6) as target_handle,
    ):
        shutil.copyfileobj(source_handle, target_handle, length=1 << 20)
    return sha256_file(target)


def _validate_pattern(value: str, pattern: re.Pattern[str], label: str) -> str:
    cleaned = value.strip()
    if not pattern.fullmatch(cleaned):
        raise ValueError(f"INVALID_{label}: {value!r}")
    return cleaned


def connect_profile(profile: str) -> _SshClientLike:
    import paramiko

    _validate_pattern(profile, _PROFILE_RE, "PROFILE")
    cfg = launcher_config.load_config(launcher_config.user_config_path())
    profiles = cfg.get("profiles") or {}
    if profile not in profiles:
        raise SystemExit(f"UNKNOWN_PROFILE: {profile}")
    entry = profiles[profile]
    password, key = launcher_config.resolve_auth_for_entry(
        entry, _AuthArgs(), config_dir=launcher_config.app_config_dir()
    )
    host = str(entry["host"]).strip()
    port = int(entry.get("port", 22))
    user = str(entry["user"]).strip()

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    known_hosts_candidates = (
        launcher_config.app_config_dir() / "known_hosts",
        Path.home() / ".ssh" / "known_hosts",
    )
    pinned = False
    for store in known_hosts_candidates:
        if not store.exists():
            continue
        probe = paramiko.SSHClient()
        probe.load_host_keys(str(store))
        found = probe.get_host_keys().lookup(
            f"[{host}]:{port}"
        ) or probe.get_host_keys().lookup(host)
        if found is not None:
            client.load_host_keys(str(store))
            pinned = True
            break
    if not pinned:
        raise SystemExit(
            f"HOST_KEY_NOT_PINNED for {profile} ({host}:{port}) in any known_hosts store"
        )
    client.connect(
        host,
        port=port,
        username=user,
        password=password,
        pkey=paramiko.RSAKey.from_private_key_file(key) if key else None,
        look_for_keys=False,
        allow_agent=False,
    )
    return cast(_SshClientLike, client)


def _exec_checked(client: _SshClientLike, cmd: str) -> str:
    # All interpolated arguments are strict regex-validated and shlex-quoted by callers.
    _, stdout, stderr = client.exec_command(cmd)  # nosec B601
    rc = stdout.channel.recv_exit_status()
    out = stdout.read().decode("utf-8", errors="replace").strip()
    err = stderr.read().decode("utf-8", errors="replace").strip()
    if rc != 0:
        raise SystemExit(f"CMD_FAILED rc={rc} cmd={cmd}\nOUT: {out}\nERR: {err}")
    return out


def upload_binary(
    *,
    profile: str,
    binary_path: Path,
    binary_sha256: str,
    patch_path: Path,
    patch_sha256: str,
    overlays: str,
    remote_dir: str,
    remote_binary_name: str | None = None,
    manifest_path: Path | None = None,
    connector: Connector = connect_profile,
) -> int:
    _validate_pattern(profile, _PROFILE_RE, "PROFILE")
    expect_bin = _validate_pattern(binary_sha256, _SHA256_RE, "BINARY_SHA256")
    expect_patch = _validate_pattern(patch_sha256, _SHA256_RE, "PATCH_SHA256")
    expect_overlays = _validate_pattern(overlays, _OVERLAYS_RE, "OVERLAYS")
    stage_dir = _validate_pattern(remote_dir, _REMOTE_TMP_DIR_RE, "REMOTE_DIR")
    bin_name = _validate_pattern(
        remote_binary_name or binary_path.name,
        _SAFE_FILENAME_RE,
        "REMOTE_BINARY_NAME",
    )

    manifest = manifest_path or binary_path.with_name("build-manifest.json")
    for required, tag in (
        (binary_path, "LOCAL_BINARY_MISSING"),
        (patch_path, "LOCAL_PATCH_MISSING"),
        (manifest, "LOCAL_MANIFEST_MISSING"),
    ):
        if not required.is_file():
            print(f"{tag} {required}")
            return 2

    actual_patch = sha256_file(patch_path)
    if actual_patch != expect_patch:
        print(f"LOCAL_PATCH_SHA_MISMATCH got={actual_patch} want={expect_patch}")
        return 2

    actual_bin = sha256_file(binary_path)
    if actual_bin != expect_bin:
        print(f"LOCAL_BINARY_SHA_MISMATCH got={actual_bin} want={expect_bin}")
        return 2

    try:
        manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"MANIFEST_UNREADABLE {exc}")
        return 2
    if not isinstance(manifest_data, dict):
        print("MANIFEST_NOT_OBJECT")
        return 2
    if manifest_data.get("binary_sha256") != expect_bin:
        print(
            f"MANIFEST_BINARY_MISMATCH got={manifest_data.get('binary_sha256')!r} want={expect_bin!r}"
        )
        return 2
    if manifest_data.get("overlays") != expect_overlays:
        print(
            f"MANIFEST_OVERLAY_MISMATCH got={manifest_data.get('overlays')!r} want={expect_overlays!r}"
        )
        return 2
    if manifest_data.get("artifact_sha256") != expect_patch:
        print(
            f"MANIFEST_ARTIFACT_MISMATCH got={manifest_data.get('artifact_sha256')!r} want={expect_patch!r}"
        )
        return 2

    remote_bin = f"{stage_dir}/{bin_name}"
    remote_bin_gz = remote_bin + ".gz"
    remote_manifest = f"{stage_dir}/build-manifest.json"
    remote_patch = f"{stage_dir}/overlay-input"

    with tempfile.TemporaryDirectory(prefix="cpa-fork-upload-") as transport_dir:
        transport_copy = Path(transport_dir) / (binary_path.name + ".gz")
        transport_sha = gzip_file(binary_path, transport_copy)
        transport_mb = transport_copy.stat().st_size / (1024 * 1024)
        print(f"BINARY_TRANSPORT_GZ_OK sha={transport_sha} size_mb={transport_mb:.1f}")

        client = connector(profile)
        try:
            _exec_checked(client, f"mkdir -m 700 -p {shlex.quote(stage_dir)}")
            sftp = client.open_sftp()
            try:
                sftp.put(str(transport_copy), remote_bin_gz)
                sftp.put(str(manifest), remote_manifest)
                sftp.put(str(patch_path), remote_patch)
            finally:
                sftp.close()
            checks = (
                f'[ "$(sha256sum {shlex.quote(remote_bin_gz)} | cut -d" " -f1)" = {shlex.quote(transport_sha)} ] || exit 22; '
                f"gunzip -c {shlex.quote(remote_bin_gz)} > {shlex.quote(remote_bin)}; "
                f'[ "$(sha256sum {shlex.quote(remote_bin)} | cut -d" " -f1)" = {shlex.quote(expect_bin)} ] || exit 23; '
                f"chmod 700 {shlex.quote(remote_bin)}; "
                f"rm -f {shlex.quote(remote_bin_gz)}; "
                f"chmod 600 {shlex.quote(remote_manifest)} {shlex.quote(remote_patch)}; "
                "echo BINARY_UPLOAD_VERIFIED_OK"
            )
            out = _exec_checked(client, checks)
            print(out)
            return 0
        finally:
            client.close()


def sync_image(
    *,
    image_ref: str,
    expected_image_id: str,
    source_profile: str = "bwg",
    target_profile: str = "aliyun",
    remote_tar_name: str = "cpa-fork-sync-image.tar.gz",
    connector: Connector = connect_profile,
) -> int:
    ref = _validate_pattern(image_ref, _IMAGE_REF_RE, "IMAGE_REF")
    expect_id = _validate_pattern(expected_image_id, _IMAGE_ID_RE, "EXPECTED_IMAGE_ID")
    src = _validate_pattern(source_profile, _PROFILE_RE, "SOURCE_PROFILE")
    dst = _validate_pattern(target_profile, _PROFILE_RE, "TARGET_PROFILE")
    tar_name = _validate_pattern(remote_tar_name, _SAFE_FILENAME_RE, "REMOTE_TAR_NAME")
    # Passed only to `umask 077 && mktemp -d` on the remote Linux host (unique 0700 dir).
    remote_tmp_template = "/var/tmp/cpa-fork-sync-XXXXXXXX"  # nosec B108

    with tempfile.TemporaryDirectory(prefix="cpa-fork-img-sync-") as td:
        local_tar = Path(td) / tar_name
        src_client = connector(src)
        src_remote_dir = ""
        try:
            src_id = _exec_checked(
                src_client,
                f"docker image inspect --format '{{{{.Id}}}}' {shlex.quote(ref)}",
            )
            if src_id != expect_id:
                raise SystemExit(
                    f"SOURCE_IMAGE_ID_MISMATCH got={src_id} want={expect_id}"
                )
            src_remote_dir = _validate_pattern(
                _exec_checked(
                    src_client,
                    f"umask 077 && mktemp -d {shlex.quote(remote_tmp_template)}",
                ),
                _REMOTE_TMP_DIR_RE,
                "SOURCE_STAGE_DIR",
            )
            src_remote_tar = f"{src_remote_dir}/{tar_name}"
            print("SOURCE_EXPORT_START")
            src_sha = _exec_checked(
                src_client,
                f"umask 077 && docker save {shlex.quote(ref)} | gzip -1 > {shlex.quote(src_remote_tar)} "
                f"&& sha256sum {shlex.quote(src_remote_tar)} | awk '{{print $1}}'",
            )
            _validate_pattern(src_sha, _SHA256_RE, "SOURCE_TAR_SHA")
            print(f"SOURCE_EXPORT_OK sha={src_sha}")
            sftp = src_client.open_sftp()
            try:
                sftp.get(src_remote_tar, str(local_tar))
            finally:
                sftp.close()
        finally:
            if src_remote_dir:
                _exec_checked(
                    src_client,
                    f"rm -rf --one-file-system {shlex.quote(src_remote_dir)}",
                )
            src_client.close()

        local_sha = sha256_file(local_tar)
        if local_sha != src_sha:
            raise SystemExit(f"LOCAL_SHA_MISMATCH got={local_sha} want={src_sha}")
        size_mb = local_tar.stat().st_size / (1024 * 1024)
        print(f"LOCAL_DOWNLOAD_OK size_mb={size_mb:.1f}")

        dst_client = connector(dst)
        dst_remote_dir = ""
        try:
            dst_remote_dir = _validate_pattern(
                _exec_checked(
                    dst_client,
                    f"umask 077 && mktemp -d {shlex.quote(remote_tmp_template)}",
                ),
                _REMOTE_TMP_DIR_RE,
                "TARGET_STAGE_DIR",
            )
            dst_remote_tar = f"{dst_remote_dir}/{tar_name}"
            sftp = dst_client.open_sftp()
            try:
                sftp.put(str(local_tar), dst_remote_tar)
            finally:
                sftp.close()
            dst_sha = _exec_checked(
                dst_client,
                f"sha256sum {shlex.quote(dst_remote_tar)} | awk '{{print $1}}'",
            )
            if dst_sha != src_sha:
                raise SystemExit(f"TARGET_SHA_MISMATCH got={dst_sha} want={src_sha}")
            print("TARGET_UPLOAD_OK")
            _exec_checked(
                dst_client,
                f"gunzip -c {shlex.quote(dst_remote_tar)} | docker load",
            )
            got_id = _exec_checked(
                dst_client,
                f"docker image inspect --format '{{{{.Id}}}}' {shlex.quote(ref)}",
            )
            if got_id != expect_id:
                raise SystemExit(
                    f"TARGET_IMAGE_ID_MISMATCH got={got_id} want={expect_id}"
                )
            print(f"IMAGE_SYNC_OK target={dst} image={ref} id={got_id}")
        finally:
            if dst_remote_dir:
                _exec_checked(
                    dst_client,
                    f"rm -rf --one-file-system {shlex.quote(dst_remote_dir)}",
                )
            dst_client.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Hash-verified CPA fork binary upload and cross-host image sync."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    up = sub.add_parser(
        "upload-binary",
        help="Verify and upload a locally built fork binary, manifest, and patch to a remote stage dir.",
    )
    up.add_argument("--profile", default="bwg")
    up.add_argument("--binary-path", required=True, type=Path)
    up.add_argument("--binary-sha256", required=True)
    up.add_argument("--patch-path", required=True, type=Path)
    up.add_argument("--patch-sha256", required=True)
    up.add_argument("--overlays", required=True)
    up.add_argument("--remote-dir", required=True)
    up.add_argument("--remote-binary-name", default=None)
    up.add_argument("--manifest-path", default=None, type=Path)

    sy = sub.add_parser(
        "sync-image",
        help="Export a verified fork Docker image from source profile and load it onto target profile.",
    )
    sy.add_argument("--image-ref", required=True)
    sy.add_argument("--expected-image-id", required=True)
    sy.add_argument("--source-profile", default="bwg")
    sy.add_argument("--target-profile", default="aliyun")
    sy.add_argument("--remote-tar-name", default="cpa-fork-sync-image.tar.gz")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "upload-binary":
        return upload_binary(
            profile=args.profile,
            binary_path=args.binary_path,
            binary_sha256=args.binary_sha256,
            patch_path=args.patch_path,
            patch_sha256=args.patch_sha256,
            overlays=args.overlays,
            remote_dir=args.remote_dir,
            remote_binary_name=args.remote_binary_name,
            manifest_path=args.manifest_path,
        )
    if args.command == "sync-image":
        return sync_image(
            image_ref=args.image_ref,
            expected_image_id=args.expected_image_id,
            source_profile=args.source_profile,
            target_profile=args.target_profile,
            remote_tar_name=args.remote_tar_name,
        )
    raise SystemExit(f"UNSUPPORTED_COMMAND: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
