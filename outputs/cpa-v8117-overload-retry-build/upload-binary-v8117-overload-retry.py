#!/usr/bin/env python3
"""Upload the locally built v8.1.17 fork binary (daily-cap + overload-retry), its build
manifest and the combined overlay patch to the bwg stage dir via paramiko SFTP, then verify
the remote sha256 of each.

usage: upload-binary-v8117-overload-retry.py <binary sha256> <local binary path>
"""
import hashlib
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import paramiko  # noqa: E402

from vps_ssh_launcher import config as launcher_config  # noqa: E402

REMOTE_DIR = "/var/tmp/cpa-v8117-overload-retry-output"
REMOTE_BINARY = f"{REMOTE_DIR}/CLIProxyAPI-8.1.17-daily-cap-overload-retry"
LOCAL_PATCH = REPO / "scripts/patches/cpa-v8.1.17-daily-cap-overload-retry.patch"
PATCH_SHA = "3d0bc53ab4d4904ca73a242535f64e4ef6a9e5318553cb4c234432db86a0045e"
KNOWN_HOSTS = launcher_config.app_config_dir() / "known_hosts"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class _Args:
    password = None
    password_stdin = False
    key = None
    allow_agent = False


def connect() -> paramiko.SSHClient:
    cfg = launcher_config.load_config(launcher_config.user_config_path())
    entry = (cfg.get("profiles") or {})["bwg"]
    password, key = launcher_config.resolve_auth_for_entry(
        entry, _Args(), config_dir=launcher_config.app_config_dir()
    )
    host = str(entry["host"]).strip()
    port = int(entry.get("port", 22))
    user = str(entry["user"]).strip()
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    pinned = False
    for store in (KNOWN_HOSTS, Path.home() / ".ssh" / "known_hosts"):
        if not store.exists():
            continue
        probe = paramiko.SSHClient()
        probe.load_host_keys(store)
        found = probe.get_host_keys().lookup(f"[{host}]:{port}") or probe.get_host_keys().lookup(host)
        if found is not None:
            client.load_host_keys(store)
            pinned = True
            break
    if not pinned:
        raise SystemExit(f"HOST_KEY_NOT_PINNED for bwg ({host}:{port}) in any known_hosts store")
    client.connect(
        host,
        port=port,
        username=user,
        password=password,
        pkey=paramiko.RSAKey.from_private_key_file(key) if key else None,
        look_for_keys=False,
        allow_agent=False,
    )
    return client


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    expect_sha, binary_arg = sys.argv[1], Path(sys.argv[2])
    manifest = binary_arg.with_name("build-manifest.json")
    if sha256_file(LOCAL_PATCH) != PATCH_SHA:
        print(f"LOCAL_PATCH_SHA_MISMATCH {LOCAL_PATCH}")
        return 2
    got = sha256_file(binary_arg)
    if got != expect_sha:
        print(f"LOCAL_SHA_MISMATCH {binary_arg} got={got}")
        return 2
    manifest_text = manifest.read_text(encoding="utf-8")
    if f'"binary_sha256": "{expect_sha}"' not in manifest_text:
        print("MANIFEST_BINARY_MISMATCH")
        return 2
    if '"overlays": "daily-cap+overload-retry"' not in manifest_text:
        print("MANIFEST_OVERLAY_MISMATCH")
        return 2
    client = connect()
    try:
        sftp = client.open_sftp()
        _, stdout, _ = client.exec_command(f"mkdir -m 700 -p {REMOTE_DIR}")
        stdout.channel.recv_exit_status()
        sftp.put(str(binary_arg), REMOTE_BINARY)
        sftp.chmod(REMOTE_BINARY, 0o755)
        sftp.put(str(manifest), f"{REMOTE_DIR}/build-manifest.json")
        sftp.put(str(LOCAL_PATCH), f"{REMOTE_DIR}/overlay-input")
        sftp.close()
        checks = (
            f'[ "$(sha256sum {REMOTE_BINARY} | cut -d" " -f1)" = "{expect_sha}" ] || exit 22; '
            f'[ "$(sha256sum {REMOTE_DIR}/overlay-input | cut -d" " -f1)" = "{PATCH_SHA}" ] || exit 23; '
            f"chmod 600 {REMOTE_DIR}/build-manifest.json {REMOTE_DIR}/overlay-input; "
            "echo BINARY_UPLOAD_VERIFIED_OK"
        )
        _, stdout, stderr = client.exec_command(checks)
        rc = stdout.channel.recv_exit_status()
        print(stdout.read().decode("utf-8", errors="replace").strip())
        err = stderr.read().decode("utf-8", errors="replace").strip()
        if err:
            print("STDERR:", err)
        return rc
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
