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

Both subcommands accept ``--generation-file``: values the earlier chain steps
recorded (``scripts/lib/cpa_generation.ps1`` holds the rules) fill arguments
that were omitted. An explicit argument wins, one that contradicts the file is
refused, and each subcommand records its own result only after the host
verified it.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence, cast

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from vps_ssh_launcher import config as launcher_config  # noqa: E402

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_IMAGE_ID_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_IMAGE_REF_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9._-]+$")
_TAG_RE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")
# One path grammar for every chain script: a segment may carry dots inside a
# name such as v8.1.29, but may not be "." or ".." itself.
_REMOTE_TMP_DIR_RE = re.compile(
    r"^/var/tmp/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*"
    r"(?:/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)*$"
)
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


def load_generation(path: Path | None) -> dict[str, Any]:
    """Read the generation file; no path or a missing file reads as empty.

    Same rules as scripts/lib/cpa_generation.ps1: one JSON object whose values
    only ever appear after a step's apply succeeded.
    """
    if path is None:
        return {}
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise SystemExit(f"GENERATION_UNREADABLE {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"GENERATION_UNREADABLE {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"GENERATION_NOT_OBJECT {path}")
    return cast(dict[str, Any], data)


def generation_value(
    generation: dict[str, Any],
    name: str,
    explicit: str | None,
    pattern: re.Pattern[str] | None,
    label: str,
) -> str | None:
    """Resolve one argument: explicit wins, a contradiction is refused.

    A value taken from the file must satisfy the argument's own pattern
    (``None`` disables that for free-form paths). ``None`` means neither side
    has a value. Dotted names walk nested sections.
    """
    node: Any = generation
    for part in name.split("."):
        if not isinstance(node, dict) or part not in node:
            node = None
            break
        node = node[part]
    from_file = None if node is None or isinstance(node, dict) else str(node)
    if explicit is not None:
        if from_file is not None and from_file != explicit:
            raise SystemExit(
                f"GENERATION_MISMATCH --{label} '{explicit}' contradicts the "
                f"generation file, which has {name}='{from_file}'"
            )
        return explicit
    if from_file is None:
        return None
    if pattern is not None and not pattern.fullmatch(from_file):
        raise SystemExit(
            f"GENERATION_INVALID --{label}: {name}='{from_file}' fails its "
            "argument pattern"
        )
    return from_file


def generation_path_value(
    generation: dict[str, Any], name: str, explicit: Path | None, label: str
) -> Path | None:
    """Path variant: the file holds an absolute or repo-relative path."""
    from_file = generation_value(generation, name, None, None, label)
    if explicit is not None:
        if from_file is not None and Path(from_file).resolve() != explicit.resolve():
            raise SystemExit(
                f"GENERATION_MISMATCH --{label} '{explicit}' contradicts the "
                f"generation file, which has {name}='{from_file}'"
            )
        return explicit
    if from_file is None:
        return None
    candidate = Path(from_file)
    return candidate if candidate.is_absolute() else REPO / candidate


def _required_str(label: str, value: str | None) -> str:
    if value is None or not value:
        raise SystemExit(
            f"MISSING_ARGUMENT --{label} is required: pass it or point "
            "--generation-file at a generation that has it"
        )
    return value


def _required_path(label: str, value: Path | None) -> Path:
    if value is None:
        raise SystemExit(
            f"MISSING_ARGUMENT --{label} is required: pass it or point "
            "--generation-file at a generation that has it"
        )
    return value


def record_generation(path: Path | None, fields: dict[str, Any]) -> None:
    """Merge ``fields`` into the generation file by atomic replace; no path is a no-op."""
    if path is None:
        return
    data = load_generation(path)
    data.update(fields)
    data["schema"] = 1
    data["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    # The replace can lose a short race against a scanner that opened the
    # freshly written temporary (WinError 5 under parallel test workers,
    # 2026-12-17); a bounded retry keeps the atomic swap otherwise silent.
    delay = 0.05
    while True:
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if delay > 1.0:
                raise
            time.sleep(delay)
            delay *= 2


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
    jump_name = entry.get("jump")
    if isinstance(jump_name, str) and jump_name.strip():
        # Honor the same profile-level jump the launcher CLI consumes
        # (connection.py): connect the jump profile first, then reach the
        # target over a direct-tcpip channel. Needed when SG allowlists only
        # accept the jump host's egress for the target's SSH port.
        jump_entry = profiles.get(jump_name.strip())
        if not isinstance(jump_entry, dict):
            raise SystemExit(f"UNKNOWN_JUMP_PROFILE: {jump_name}")
        jump_password, jump_key = launcher_config.resolve_auth_for_entry(
            jump_entry, _AuthArgs(), config_dir=launcher_config.app_config_dir()
        )
        jump_host = str(jump_entry["host"]).strip()
        jump_port = int(jump_entry.get("port", 22))
        jump_user = str(jump_entry["user"]).strip()
        jump_client = paramiko.SSHClient()
        jump_client.set_missing_host_key_policy(paramiko.RejectPolicy())
        jump_pinned = False
        for store in known_hosts_candidates:
            if not store.exists():
                continue
            probe = paramiko.SSHClient()
            probe.load_host_keys(str(store))
            found = probe.get_host_keys().lookup(
                f"[{jump_host}]:{jump_port}"
            ) or probe.get_host_keys().lookup(jump_host)
            if found is not None:
                jump_client.load_host_keys(str(store))
                jump_pinned = True
                break
        if not jump_pinned:
            raise SystemExit(
                f"HOST_KEY_NOT_PINNED for jump {jump_name} ({jump_host}:{jump_port})"
            )
        jump_client.connect(
            jump_host,
            port=jump_port,
            username=jump_user,
            password=jump_password,
            pkey=(
                paramiko.RSAKey.from_private_key_file(jump_key) if jump_key else None
            ),
            look_for_keys=False,
            allow_agent=False,
        )
        transport = jump_client.get_transport()
        if transport is None or not transport.is_active():
            raise SystemExit("JUMP_CONNECTION_FAILED no active transport")
        channel = transport.open_channel("direct-tcpip", (host, port), ("127.0.0.1", 0))
        if channel is None:
            raise SystemExit("JUMP_CHANNEL_REFUSED direct-tcpip denied")
        client.connect(
            host,
            port=port,
            username=user,
            password=password,
            pkey=paramiko.RSAKey.from_private_key_file(key) if key else None,
            sock=channel,
            look_for_keys=False,
            allow_agent=False,
        )
        return cast(_SshClientLike, client)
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
    # Written only after the host verified the upload (None: no file).
    generation_file: Path | None = None,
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
            record_generation(
                generation_file,
                {
                    "remote_binary_path": remote_bin,
                    "upload": {
                        "profile": profile,
                        "remote_dir": stage_dir,
                        "uploaded_at": datetime.now(timezone.utc).strftime(
                            "%Y-%m-%dT%H:%M:%SZ"
                        ),
                    },
                },
            )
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
    # Written only after the target loaded and matched the image (None: no file).
    generation_file: Path | None = None,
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
            record_generation(
                generation_file,
                {
                    "image_sync": {
                        "target_profile": dst,
                        "image_ref": ref,
                        "image_id": got_id,
                        "synced_at": datetime.now(timezone.utc).strftime(
                            "%Y-%m-%dT%H:%M:%SZ"
                        ),
                    }
                },
            )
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
    # Every value argument may instead come from --generation-file: an
    # explicit one wins, one that contradicts the file is refused.
    up.add_argument("--profile", default="bwg")
    up.add_argument("--binary-path", default=None, type=Path)
    up.add_argument("--binary-sha256", default=None)
    up.add_argument("--patch-path", default=None, type=Path)
    up.add_argument("--patch-sha256", default=None)
    up.add_argument("--overlays", default=None)
    up.add_argument("--remote-dir", default=None)
    up.add_argument("--remote-binary-name", default=None)
    up.add_argument("--manifest-path", default=None, type=Path)
    up.add_argument("--generation-file", default=None, type=Path)

    sy = sub.add_parser(
        "sync-image",
        help="Export a verified fork Docker image from source profile and load it onto target profile.",
    )
    sy.add_argument("--image-ref", default=None)
    sy.add_argument("--expected-image-id", default=None)
    sy.add_argument("--source-profile", default="bwg")
    sy.add_argument("--target-profile", default="aliyun")
    sy.add_argument("--remote-tar-name", default="cpa-fork-sync-image.tar.gz")
    sy.add_argument("--generation-file", default=None, type=Path)
    return parser


def resolve_upload_arguments(args: argparse.Namespace) -> dict[str, Any]:
    """Keyword arguments for upload_binary with the generation file applied."""
    generation = load_generation(args.generation_file)
    binary_sha = generation_value(
        generation, "binary_sha256", args.binary_sha256, _SHA256_RE, "binary-sha256"
    )
    patch_sha = generation_value(
        generation, "patch_sha256", args.patch_sha256, _SHA256_RE, "patch-sha256"
    )
    overlays = generation_value(
        generation, "overlays", args.overlays, _OVERLAYS_RE, "overlays"
    )
    remote_dir = generation_value(
        generation, "remote_dir", args.remote_dir, _REMOTE_TMP_DIR_RE, "remote-dir"
    )
    binary_path = generation_path_value(
        generation, "binary_path", args.binary_path, "binary-path"
    )
    patch_path = generation_path_value(
        generation, "patch_path", args.patch_path, "patch-path"
    )
    return {
        "profile": args.profile,
        "binary_path": _required_path("binary-path", binary_path),
        "binary_sha256": _required_str("binary-sha256", binary_sha),
        "patch_path": _required_path("patch-path", patch_path),
        "patch_sha256": _required_str("patch-sha256", patch_sha),
        "overlays": _required_str("overlays", overlays),
        "remote_dir": _required_str("remote-dir", remote_dir),
        "remote_binary_name": args.remote_binary_name,
        "manifest_path": args.manifest_path,
        "generation_file": args.generation_file,
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "upload-binary":
        return upload_binary(**resolve_upload_arguments(args))
    if args.command == "sync-image":
        generation = load_generation(args.generation_file)
        image_ref = _required_str(
            "--image-ref",
            generation_value(
                generation, "image_ref", args.image_ref, _IMAGE_REF_RE, "image-ref"
            ),
        )
        image_id = _required_str(
            "--expected-image-id",
            generation_value(
                generation,
                "image_id",
                args.expected_image_id,
                _IMAGE_ID_RE,
                "expected-image-id",
            ),
        )
        return sync_image(
            image_ref=image_ref,
            expected_image_id=image_id,
            source_profile=args.source_profile,
            target_profile=args.target_profile,
            remote_tar_name=args.remote_tar_name,
            generation_file=args.generation_file,
        )
    raise SystemExit(f"UNSUPPORTED_COMMAND: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
