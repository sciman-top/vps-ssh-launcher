#!/usr/bin/env python3
"""Upload the locally built v8.1.15 fork binary, its build manifest and the
overlay patch to the bwg stage dir via paramiko SFTP, then verify the remote
sha256 of each. Same connection discipline as outputs/cpa-v819-build/
upload_plugin_041.py: launcher target.json creds, strict host-key pinning
against the launcher known_hosts store, secrets never printed.

usage: upload-binary-v8115.py <binary sha256> <local binary path>
"""
import hashlib
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import paramiko  # noqa: E402

from vps_ssh_launcher import config as launcher_config  # noqa: E402

REMOTE_DIR = "/var/tmp/cpa-v8115-reviewed-output"
REMOTE_BINARY = f"{REMOTE_DIR}/CLIProxyAPI-8.1.15-daily-cap"
LOCAL_PATCH = REPO / "scripts/patches/cpa-v8.1.15-daily-cap.patch"
PATCH_SHA = "d43651216dc3ecda43f90e4c3973c2efc3e0fa76408744b12a61664a6258428b"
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
    client = connect()
    try:
        sftp = client.open_sftp()
        _, stdout, _ = client.exec_command(f"mkdir -m 700 -p {REMOTE_DIR}")
        stdout.channel.recv_exit_status()
        sftp.put(str(binary_arg), REMOTE_BINARY)
        # sftp.put lands the file with the remote umask; the image step and the
        # swap transaction read it as root, but anything that executes the stage
        # file needs the executable bit the local install set.
        sftp.chmod(REMOTE_BINARY, 0o755)
        sftp.put(str(manifest), f"{REMOTE_DIR}/build-manifest.json")
        sftp.put(str(LOCAL_PATCH), f"{REMOTE_DIR}/overlay-input")
        sftp.close()
        checks = (
            f'[ "$(sha256sum {REMOTE_BINARY} | cut -d" " -f1)" = "{expect_sha}" ] || exit 22; '
            f'[ "$(sha256sum {REMOTE_DIR}/overlay-input | cut -d" " -f1)" = "{PATCH_SHA}" ] || exit 23; '
            f'chmod 600 {REMOTE_DIR}/build-manifest.json {REMOTE_DIR}/overlay-input; '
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
