"""Tests for parameterized CPA fork rollout and artifact transfer workflow."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ROLLOUT_PS1 = ROOT / "scripts" / "cpa_fork_rollout.ps1"
_TRANSFER_PATH = ROOT / "scripts" / "cpa_fork_transfer.py"
_spec = importlib.util.spec_from_file_location("cpa_fork_transfer", _TRANSFER_PATH)
if _spec is None or _spec.loader is None:  # pragma: no cover - import plumbing
    raise RuntimeError("cannot load cpa_fork_transfer module")
cpa_fork_transfer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cpa_fork_transfer)


class _FakeChannel:
    def __init__(self, rc: int = 0) -> None:
        self._rc = rc

    def recv_exit_status(self) -> int:
        return self._rc


class _FakeStream:
    def __init__(self, payload: bytes, rc: int = 0) -> None:
        self._payload = payload
        self.channel = _FakeChannel(rc)

    def read(self) -> bytes:
        return self._payload


class _FakeSftp:
    def __init__(self, files: dict[str, bytes], modes: dict[str, int]) -> None:
        self.files = files
        self.modes = modes
        self.closed = False

    def put(self, localpath: str, remotepath: str) -> None:
        self.files[remotepath] = Path(localpath).read_bytes()

    def get(self, remotepath: str, localpath: str) -> None:
        Path(localpath).write_bytes(self.files[remotepath])

    def chmod(self, path: str, mode: int) -> None:
        self.modes[path] = mode

    def close(self) -> None:
        self.closed = True


class _FakeSshClient:
    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.files: dict[str, bytes] = {}
        self.modes: dict[str, int] = {}
        self.commands: list[str] = []
        self.closed = False

    def open_sftp(self) -> _FakeSftp:
        return _FakeSftp(self.files, self.modes)

    def exec_command(self, command: str) -> tuple[Any, _FakeStream, _FakeStream]:
        self.commands.append(command)
        rc, out, err = self.handler(command, self)
        return (
            io.BytesIO(),
            _FakeStream(out.encode("utf-8"), rc),
            _FakeStream(err.encode("utf-8"), rc),
        )

    def close(self) -> None:
        self.closed = True


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class CpaForkTransferTests(unittest.TestCase):
    def test_upload_binary_verifies_inputs_and_uploads_with_modes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_bytes = b"ELF-mock-cpa-binary" * 64
            patch_bytes = b"diff --git a/x b/x\n"
            bin_sha = _sha256_bytes(bin_bytes)
            patch_sha = _sha256_bytes(patch_bytes)

            bin_path = root / "CLIProxyAPI-8.1.18-daily-cap-overload-retry"
            patch_path = root / "cpa-v8.1.18.patch"
            manifest_path = root / "build-manifest.json"
            bin_path.write_bytes(bin_bytes)
            patch_path.write_bytes(patch_bytes)
            manifest_path.write_text(
                json.dumps(
                    {
                        "binary_sha256": bin_sha,
                        "artifact_sha256": patch_sha,
                        "overlays": "daily-cap+overload-retry",
                    }
                ),
                encoding="utf-8",
            )

            seen_profile: list[str] = []
            client_holder: list[_FakeSshClient] = []

            def _handler(cmd: str, client: _FakeSshClient) -> tuple[int, str, str]:
                if cmd.startswith("mkdir -m 700 -p"):
                    return 0, "", ""
                if "BINARY_UPLOAD_VERIFIED_OK" in cmd:
                    # The remote check expands the transport copy back to the
                    # binary; replay gunzip + sha here exactly as the host does.
                    import gzip as gzip_module

                    remote_gz = (
                        "/var/tmp/cpa-v8118-fork-output/"
                        "CLIProxyAPI-8.1.18-daily-cap-overload-retry.gz"
                    )
                    remote_bin = remote_gz[: -len(".gz")]
                    client.files[remote_bin] = gzip_module.decompress(
                        client.files[remote_gz]
                    )
                    client.modes[remote_bin] = 0o700
                    del client.files[remote_gz]
                    return 0, "BINARY_UPLOAD_VERIFIED_OK", ""
                return 1, "", f"unexpected: {cmd}"

            def _connect(profile: str) -> _FakeSshClient:
                seen_profile.append(profile)
                c = _FakeSshClient(_handler)
                client_holder.append(c)
                return c

            rc = cpa_fork_transfer.upload_binary(
                profile="bwg",
                binary_path=bin_path,
                binary_sha256=bin_sha,
                patch_path=patch_path,
                patch_sha256=patch_sha,
                overlays="daily-cap+overload-retry",
                remote_dir="/var/tmp/cpa-v8118-fork-output",
                connector=_connect,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(seen_profile, ["bwg"])
            client = client_holder[0]
            self.assertTrue(client.closed)
            remote_bin = "/var/tmp/cpa-v8118-fork-output/CLIProxyAPI-8.1.18-daily-cap-overload-retry"
            # The staged bytes are the decompressed binary (the identity every
            # later stage pins), and the transport copy is gone.
            self.assertEqual(client.files[remote_bin], bin_bytes)
            self.assertEqual(client.modes[remote_bin], 0o700)
            self.assertNotIn(remote_bin + ".gz", client.files)
            # The uploaded transport copy was gzip of the original binary.
            gz_cmd = next(
                command
                for command in client.commands
                if "BINARY_UPLOAD_VERIFIED_OK" in command
            )
            self.assertIn("gunzip -c", gz_cmd)
            self.assertIn(remote_bin + ".gz", gz_cmd)
            self.assertIn("exit 23", gz_cmd)
            self.assertEqual(
                client.files["/var/tmp/cpa-v8118-fork-output/overlay-input"],
                patch_bytes,
            )
            self.assertIn(
                "/var/tmp/cpa-v8118-fork-output/build-manifest.json", client.files
            )

    def test_upload_binary_fails_closed_on_decompressed_sha_mismatch(self) -> None:
        """A corrupted transport copy must abort before the stage is trusted."""

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_bytes = b"ELF-mock-cpa-binary"
            patch_bytes = b"diff --git a/x b/x\n"
            bin_sha = _sha256_bytes(bin_bytes)
            patch_sha = _sha256_bytes(patch_bytes)
            bin_path = root / "CLIProxyAPI-test"
            patch_path = root / "test.patch"
            bin_path.write_bytes(bin_bytes)
            patch_path.write_bytes(patch_bytes)
            (root / "build-manifest.json").write_text(
                json.dumps(
                    {
                        "binary_sha256": bin_sha,
                        "artifact_sha256": patch_sha,
                        "overlays": "daily-cap",
                    }
                ),
                encoding="utf-8",
            )

            def _handler(cmd: str, _client: _FakeSshClient) -> tuple[int, str, str]:
                if cmd.startswith("mkdir -m 700 -p"):
                    return 0, "", ""
                if "BINARY_UPLOAD_VERIFIED_OK" in cmd:
                    # The remote gunzip produced corrupted bytes: fail at the
                    # decompressed-sha gate (exit 23) like the host would.
                    return 23, "", "sha mismatch"
                return 1, "", f"unexpected: {cmd}"

            with self.assertRaises(SystemExit) as ctx:
                cpa_fork_transfer.upload_binary(
                    profile="bwg",
                    binary_path=bin_path,
                    binary_sha256=bin_sha,
                    patch_path=patch_path,
                    patch_sha256=patch_sha,
                    overlays="daily-cap",
                    remote_dir="/var/tmp/cpa-test",
                    connector=lambda _p: _FakeSshClient(_handler),
                )
            self.assertIn("CMD_FAILED rc=23", str(ctx.exception))

    def test_upload_binary_rejects_manifest_mismatch_before_connect(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_bytes = b"binary-bytes"
            patch_bytes = b"patch-bytes"
            bin_sha = _sha256_bytes(bin_bytes)
            patch_sha = _sha256_bytes(patch_bytes)
            bin_path = root / "CLIProxyAPI-test"
            patch_path = root / "test.patch"
            (root / "build-manifest.json").write_text(
                json.dumps(
                    {
                        "binary_sha256": bin_sha,
                        "artifact_sha256": patch_sha,
                        "overlays": "daily-cap",
                    }
                ),
                encoding="utf-8",
            )
            bin_path.write_bytes(bin_bytes)
            patch_path.write_bytes(patch_bytes)

            def _should_not_connect(_profile: str) -> _FakeSshClient:
                raise AssertionError(
                    "connector must not be called on manifest mismatch"
                )

            rc = cpa_fork_transfer.upload_binary(
                profile="bwg",
                binary_path=bin_path,
                binary_sha256=bin_sha,
                patch_path=patch_path,
                patch_sha256=patch_sha,
                overlays="daily-cap+overload-retry",
                remote_dir="/var/tmp/cpa-test",
                connector=_should_not_connect,
            )
            self.assertEqual(rc, 2)

    def test_upload_binary_rejects_unsafe_remote_dir(self) -> None:
        with self.assertRaises(ValueError):
            cpa_fork_transfer.upload_binary(
                profile="bwg",
                binary_path=Path("x"),
                binary_sha256="a" * 64,
                patch_path=Path("p"),
                patch_sha256="b" * 64,
                overlays="daily-cap",
                remote_dir="/etc/evil",
            )

    def test_sync_image_roundtrip_verifies_sha_and_image_id(self) -> None:
        image_ref = "cli-proxy-api-fork:v8.1.18-daily-cap-overload-retry"
        image_id = "sha256:" + "9" * 64
        tar_bytes = b"gzipped-docker-tar-payload"
        tar_sha = _sha256_bytes(tar_bytes)
        clients: dict[str, _FakeSshClient] = {}

        src_dir = "/var/tmp/cpa-fork-sync-src00001"
        dst_dir = "/var/tmp/cpa-fork-sync-dst00001"
        src_tar = f"{src_dir}/cpa-fork-sync-image.tar.gz"
        dst_tar = f"{dst_dir}/cpa-fork-sync-image.tar.gz"

        def _src_handler(cmd: str, client: _FakeSshClient) -> tuple[int, str, str]:
            if cmd.startswith("docker image inspect"):
                return 0, image_id, ""
            if "mktemp -d" in cmd:
                return 0, src_dir, ""
            if "docker save" in cmd:
                client.files[src_tar] = tar_bytes
                return 0, tar_sha, ""
            if cmd.startswith("rm -rf"):
                client.files.pop(src_tar, None)
                return 0, "", ""
            return 1, "", f"unexpected src cmd: {cmd}"

        def _dst_handler(cmd: str, client: _FakeSshClient) -> tuple[int, str, str]:
            if "mktemp -d" in cmd:
                return 0, dst_dir, ""
            if cmd.startswith("sha256sum"):
                return 0, _sha256_bytes(client.files[dst_tar]), ""
            if "docker load" in cmd:
                return 0, "Loaded image", ""
            if cmd.startswith("rm -rf"):
                client.files.pop(dst_tar, None)
                return 0, "", ""
            if cmd.startswith("docker image inspect"):
                return 0, image_id, ""
            return 1, "", f"unexpected dst cmd: {cmd}"

        def _connect(profile: str) -> _FakeSshClient:
            c = _FakeSshClient(_src_handler if profile == "bwg" else _dst_handler)
            clients[profile] = c
            return c

        rc = cpa_fork_transfer.sync_image(
            image_ref=image_ref,
            expected_image_id=image_id,
            connector=_connect,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(set(clients), {"bwg", "aliyun"})
        self.assertTrue(clients["bwg"].closed)
        self.assertTrue(clients["aliyun"].closed)
        self.assertNotIn(src_tar, clients["bwg"].files)
        self.assertNotIn(dst_tar, clients["aliyun"].files)

    def test_sync_image_fails_closed_on_source_image_id_mismatch(self) -> None:
        def _src_handler(_cmd: str, _client: _FakeSshClient) -> tuple[int, str, str]:
            return 0, "sha256:" + "0" * 64, ""

        with self.assertRaises(SystemExit) as ctx:
            cpa_fork_transfer.sync_image(
                image_ref="cli-proxy-api-fork:v8.1.18-daily-cap-overload-retry",
                expected_image_id="sha256:" + "9" * 64,
                connector=lambda _p: _FakeSshClient(_src_handler),
            )
        self.assertIn("SOURCE_IMAGE_ID_MISMATCH", str(ctx.exception))


class CpaForkRolloutScriptTests(unittest.TestCase):
    def test_rollout_uses_single_quoted_herestrings_and_guards_placeholders(
        self,
    ) -> None:
        text = ROLLOUT_PS1.read_text(encoding="utf-8")
        # Every remote bash payload uses single-quoted @'...'@ so PowerShell
        # never expands bash variables locally (double-quoted @" must appear at EOL).
        self.assertIsNone(re.search(r'@"\s*$', text, flags=re.MULTILINE))
        self.assertIn("REFUSE unfilled template placeholder", text)
        # BuildImage Dockerfile sed tokens use @TOKEN@ so they never trip the
        # PowerShell __PLACEHOLDER__ check.
        self.assertIn("FROM @BASE_REF@@@BASE_DIGEST@", text)

    def test_rollout_covers_all_four_actions_with_safety_gates(self) -> None:
        text = ROLLOUT_PS1.read_text(encoding="utf-8")
        for marker in (
            "'BuildImage'",
            "'SwapBwg'",
            "'SwapAliyun'",
            "'ArchiveProvenance'",
            "GLIBC_SYMBOL_ABOVE_2_36",
            "BOOKWORM_SMOKE_OK",
            "OVERLAY_IDENTITY_OK",
            "BUILT_BINARY_SHA_OK",
            "exec 9>/run/vps-ssh-launcher-maintenance.lock",
            "exec 8</run/cpa-admission/requests.lock",
            "ROLLBACK_BEGIN",
            "AUTH_DISABLED_SET_CHANGED",
            "SWAP_OK",
            "PROVENANCE_OK",
            "[int]$MinModels = 5",
            "plugin registered plugin_id=workbuddy-provider .*version=1\\.2\\.2-hardened\\.1",
            "SAME_TAG_REBUILD",
            "BASE_DIGEST_DRIFT",
            "BASE_DIGEST_MISMATCH",
        ):
            self.assertIn(marker, text)

    def test_all_embedded_bash_payloads_pass_git_bash_syntax_check(self) -> None:
        bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if not bash.is_file():
            self.skipTest("Git Bash is unavailable")
        text = ROLLOUT_PS1.read_text(encoding="utf-8")
        payloads = re.findall(r"@'\r?\n(.*?)\r?\n'@", text, flags=re.DOTALL)
        self.assertEqual(len(payloads), 4, "expected exactly 4 rollout bash payloads")
        for idx, payload in enumerate(payloads, start=1):
            with self.subTest(payload_index=idx):
                normalized = payload.replace("\r\n", "\n")
                result = subprocess.run(
                    [str(bash), "-l", "-n"],
                    input=normalized,
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(
                    result.returncode,
                    0,
                    f"bash -n failed for payload #{idx}: {result.stderr}",
                )

    def test_rollout_dry_run_rejects_missing_required_action_params(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 is unavailable")
        result = subprocess.run(
            [
                pwsh,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROLLOUT_PS1),
                "-Action",
                "SwapBwg",
                "-UpstreamTag",
                "v8.1.18",
            ],
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("REFUSE -Action SwapBwg requires -OldImageRef", result.stderr)

    def test_rollout_target_profile_is_restricted_to_build_image(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 is unavailable")
        result = subprocess.run(
            [
                pwsh,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROLLOUT_PS1),
                "-Action",
                "SwapBwg",
                "-UpstreamTag",
                "v8.1.18",
                "-TargetProfile",
                "aliyun",
            ],
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "REFUSE -TargetProfile applies only to -Action BuildImage.",
            result.stderr,
        )

    def test_build_image_combines_binary_gates_into_one_docker_run(self) -> None:
        text = ROLLOUT_PS1.read_text(encoding="utf-8")
        payloads = re.findall(r"@'\r?\n(.*?)\r?\n'@", text, flags=re.DOTALL)
        build_payload = payloads[0]
        self.assertEqual(build_payload.count("docker run --rm"), 1)
        self.assertIn("RUNNING_CONTAINER='__CONTAINER__'", build_payload)
        self.assertIn("aliyun_build.image_id", text)
        self.assertIn("aliyun_running", text)


if __name__ == "__main__":
    unittest.main()
