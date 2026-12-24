"""Tests for the parameterized plugin rollout (Stage / IsolatedCheck / Swap)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ROLLOUT_PS1 = ROOT / "scripts" / "cpa_plugin_rollout.ps1"


def _payloads(text: str) -> list[str]:
    payloads = re.findall(r"@'\r?\n(.*?)\r?\n'@", text, flags=re.DOTALL)
    assert len(payloads) == 2, (
        f"expected exactly 2 rollout bash payloads, got {len(payloads)}"
    )
    return payloads


def _normalize(payload: str) -> str:
    # Placeholder-driven payloads are syntactically complete only after the
    # driver fills them; blank the markers for the syntax check.
    return re.sub(r"__[A-Z0-9_]{3,}__", "placeholder", payload.replace("\r\n", "\n"))


class CpaPluginRolloutScriptTests(unittest.TestCase):
    def test_rollout_payloads_pass_git_bash_syntax_check(self) -> None:
        bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if not bash.is_file():
            self.skipTest("Git Bash is unavailable")
        payloads = _payloads(ROLLOUT_PS1.read_text(encoding="utf-8"))
        for idx, payload in enumerate(payloads, start=1):
            with self.subTest(payload_index=idx):
                result = subprocess.run(
                    [str(bash), "-l", "-n"],
                    input=_normalize(payload),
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

    def test_rollout_covers_all_three_stages_with_safety_gates(self) -> None:
        text = ROLLOUT_PS1.read_text(encoding="utf-8")
        for marker in (
            "'Stage'",
            "'IsolatedCheck'",
            "'Swap'",
            "--network none",
            "ISOLATED_REGISTRATION_INCOMPLETE",
            "ISOLATED_FAULT_LINES_PRESENT",
            "exec 9>/run/vps-ssh-launcher-maintenance.lock",
            "exec 8</run/cpa-admission/requests.lock",
            "PLUGIN_SWAP_PREVIEW",
            "DRY_RUN_OK",
            "ROLLBACK_RESTORED",
            "PLUGINS_PARAMETERIZED_DEPLOYED",
            "START_LOG_FAULT_PATTERN",
            "POST_SWAP_SHA_MISMATCH",
            "config_unchanged=1 image_unchanged=1",
            "token|key|secret|sid",
        ):
            self.assertIn(marker, text)
        # Single container recreate for the whole plan; the swap never touches
        # the image or config (asserted both pre and post).
        self.assertEqual(
            text.count('docker compose -f "$dir/compose.yml" up -d --force-recreate'), 2
        )
        self.assertIn("config-version: 8", text)
        self.assertIn("isolated-check-placeholder", text)
        # Plan validation guards.
        self.assertIn("REFUSE duplicate plan entry", text)
        self.assertIn("must be 64 hex", text)
        self.assertIn("REFUSE local candidate hash mismatch", text)
        self.assertIn("is not in [$($allowedNames -join ', ')]", text)

    def test_registration_specs_use_escaped_versions(self) -> None:
        text = ROLLOUT_PS1.read_text(encoding="utf-8")
        self.assertIn("[regex]::Escape", text)
        self.assertIn("plugin registered plugin_id=", text)

    def test_stage_uses_gzip_transport_with_dual_sha256_verification(self) -> None:
        text = ROLLOUT_PS1.read_text(encoding="utf-8")
        for marker in (
            "IO.Compression.GZipStream",
            ".__REMOTE__.part.gz",
            "__GZ_SHA__",
            'gunzip -c "$d/.__REMOTE__.part.gz" > "$d/.__REMOTE__.part"',
            'rm -f "$d/.__REMOTE__.part.gz"',
            "__SHA__",
        ):
            self.assertIn(marker, text)

    def test_plan_refusals_fire_before_any_remote_access(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 is unavailable")
        config_path = (
            Path(os.environ.get("APPDATA", "")) / "vps-ssh-launcher" / "target.json"
        )
        if not config_path.is_file():
            self.skipTest("launcher user config is unavailable on this host")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            candidate = root / "candidate.so"
            candidate.write_bytes(b"\x7fELF-fixture")
            sha = __import__("hashlib").sha256(candidate.read_bytes()).hexdigest()

            cases = {
                "bad-name": [
                    {
                        "name": "evil-provider",
                        "candidate_path": str(candidate),
                        "candidate_sha256": sha,
                        "old_sha256": "b" * 64,
                        "version": "1.0.0-hardened.1",
                    }
                ],
                "duplicate": [
                    {
                        "name": "traework-provider",
                        "candidate_path": str(candidate),
                        "candidate_sha256": sha,
                        "old_sha256": "b" * 64,
                        "version": "1.0.0-hardened.1",
                    },
                    {
                        "name": "traework-provider",
                        "candidate_path": str(candidate),
                        "candidate_sha256": sha,
                        "old_sha256": "b" * 64,
                        "version": "1.0.0-hardened.1",
                    },
                ],
                "hash-mismatch": [
                    {
                        "name": "traework-provider",
                        "candidate_path": str(candidate),
                        "candidate_sha256": "a" * 64,
                        "old_sha256": "b" * 64,
                        "version": "1.0.0-hardened.1",
                    }
                ],
            }
            for case, plan in cases.items():
                with self.subTest(case=case):
                    plan_path = root / f"plan-{case}.json"
                    plan_path.write_text(json.dumps(plan), encoding="utf-8")
                    result = subprocess.run(
                        [
                            pwsh,
                            "-NoProfile",
                            "-File",
                            str(ROLLOUT_PS1),
                            "-Plan",
                            str(plan_path),
                            "-StageDir",
                            "/root/cpa-plugins-test",
                            "-IsolatedImage",
                            "cli-proxy-api-fork:v9.9.9-fixture",
                        ],
                        capture_output=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=60,
                        check=False,
                    )
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("REFUSE", result.stderr)


if __name__ == "__main__":
    unittest.main()
