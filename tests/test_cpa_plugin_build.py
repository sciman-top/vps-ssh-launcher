"""Tests for the parameterized hardened plugin build script."""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BUILD_PS1 = ROOT / "scripts" / "cpa_plugin_build.ps1"


class CpaPluginBuildScriptTests(unittest.TestCase):
    def test_plugin_build_payload_passes_git_bash_syntax_check(self) -> None:
        bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if not bash.is_file():
            self.skipTest("Git Bash is unavailable")
        text = BUILD_PS1.read_text(encoding="utf-8")
        payloads = re.findall(r"@'\r?\n(.*?)\r?\n'@", text, flags=re.DOTALL)
        self.assertEqual(
            len(payloads), 1, "expected exactly 1 plugin build bash payload"
        )
        normalized = (
            payloads[0]
            .replace("\r\n", "\n")
            .replace("__PATCHBLOCK__", "true  # generated per-patch lines")
        )
        result = subprocess.run(
            [str(bash), "-l", "-n"],
            input=normalized,
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, f"bash -n failed: {result.stderr}")

    def test_plugin_build_encodes_the_hardened_lessons(self) -> None:
        text = BUILD_PS1.read_text(encoding="utf-8")
        # LF identity by construction: the CRLF drift (2026-12-15) stays closed.
        self.assertIn('git -C "$REPO" -c core.autocrlf=false archive', text)
        # Patches verified per element, paired, and applied in order. The
        # per-patch lines are generated with an index placeholder in the name.
        self.assertIn(
            "REFUSE -PatchSha256s must pair one-to-one with -PatchPaths.", text
        )
        self.assertIn("Patch SHA mismatch for", text)
        self.assertIn("SHA_MISMATCH", text)
        self.assertIn("apply --check", text)
        # gofmt gate is scoped to patch-touched files (upstream carries drift).
        self.assertIn("GOFMT_DIRTY_UPSTREAM", text)
        self.assertIn("PATCHED_FILE_UNFORMATTED", text)
        self.assertIn("apply --numstat", text)
        # Toolchain pin and version injection for the registration assertion.
        self.assertIn("GOTOOLCHAIN=local", text)
        self.assertIn("-buildmode=c-shared", text)
        self.assertIn("-X ${VERSION_VAR}=${VERSION}", text)
        # Dry-run stops before vet/test/build (input validation only).
        payload = re.findall(r"@'\r?\n(.*?)\r?\n'@", text, flags=re.DOTALL)[0]
        self.assertLess(payload.index("DRY_RUN_OK"), payload.index("PLUGIN_VET_OK"))
        self.assertIn("PLUGIN_STAGE_CLEANED", text)
        # The artifact must not land inside the repo (private-workdir rule).
        self.assertIn("REFUSE -OutPath must stay outside the repository", text)
        self.assertIn("cpa-plugin-go", text)
        # Multi-plugin repo layout: go steps run at the module root, which is
        # the tree root by default or -ModuleSubdir inside the tree; patches
        # and the gofmt gate stay at the tree root (2026-12-22, the luode0320
        # repo keeps traework/ as its own module and the manual 12-21 builds
        # predate this script's first real-repo run).
        self.assertIn("MODULE_SUBDIR='__MODULESUBDIR__'", text)
        self.assertIn('MODULE_SUBDIR_NO_GOMOD', text)
        self.assertIn('(cd "$MODDIR" && go vet ./...)', text)
        self.assertIn('(cd "$MODDIR" && go test -count=1 ./...)', text)
        self.assertIn('(cd "$MODDIR" && CGO_ENABLED=1 go build', text)
        self.assertIn('MODDIR="$TREE/$MODULE_SUBDIR"', text)

    def test_gofmt_patch_touched_gate_replays_on_real_bash(self) -> None:
        """Only files the overlay changed must be gofmt-clean (upstream drift ok)."""
        bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if not bash.is_file():
            self.skipTest("Git Bash is unavailable")
        text = BUILD_PS1.read_text(encoding="utf-8")
        payload = re.findall(r"@'\r?\n(.*?)\r?\n'@", text, flags=re.DOTALL)[0]
        start = payload.index("# gofmt gate scoped")
        end = payload.index("command -v go")
        block = payload[start:end]

        def run(
            dirty_fixture: str, patched_fixture: str
        ) -> subprocess.CompletedProcess[str]:
            script = (
                "set -Eeuo pipefail\n"
                "log() { printf '%s\\n' \"$*\"; }\n"
                # Git Bash cannot apply -m 700 to NTFS paths; the WSL payload
                # keeps the real mode, this replay only exercises the gate.
                "mkdir() { local args=(); while [ $# -gt 0 ]; do "
                'case "$1" in -m) shift 2;; *) args+=("$1"); shift;; esac; done; '
                'command mkdir -p "${args[@]}"; }\n'
                "STAGE=$(mktemp -d)\n"
                "trap 'rm -rf \"$STAGE\"' EXIT\n"
                f'printf "{dirty_fixture}" > "$STAGE/dirty.txt"\n'
                f'printf "{patched_fixture}" > "$STAGE/patched-files.txt"\n'
                'gofmt() { cat "$STAGE/dirty.txt"; }\n'
                'TREE="$STAGE/src"\n'
                'mkdir -m 700 -p "$TREE"\n'
                + block.replace(
                    'done < "$PATCHED_FILES"', 'done < "$STAGE/patched-files.txt"'
                )
            )
            return subprocess.run(
                [bash.as_posix(), "-c", script],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )

        # Upstream drift only: passes.
        result = run("internal\\nlegacy\\n", "session_auth.go\\n")
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertIn("GOFMT_DIRTY_UPSTREAM", result.stdout)
        self.assertIn("GOFMT_PATCHED_FILES_CLEAN", result.stdout)
        # The patch itself left a dirty file: refuses and names it.
        result = run("session_auth.go\\n", "session_auth.go\\n")
        self.assertEqual(result.returncode, 20, (result.stdout, result.stderr))
        self.assertIn("PATCHED_FILE_UNFORMATTED session_auth.go", result.stdout)


if __name__ == "__main__":
    unittest.main()
