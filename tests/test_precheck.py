"""test_precheck.py - behavioral contract for scripts/precheck.ps1.

The precheck is the seconds-level filter before the gate suite (2026-12-16
upgrade-cycle analysis, candidate 5). These tests run the real script against
a throwaway git repo so the changed-file partitioning and the leg semantics
are exercised, not just the text: a clean tree passes, a formatting drift
fails with the leg named, the stem mapping runs the mapped test file, a
changed tests support module widens to the whole tree, and -Tests appends
explicit targets while refusing ones that do not exist. The authoritative
gate contract stays in test_ci_meta.py / run_gates.ps1 itself.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "precheck.ps1"
LIB = ROOT / "scripts" / "lib" / "project_environment.ps1"


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=str(root),
        capture_output=True,
        check=True,
        timeout=60,
    )


def _materialize_repo(base: Path) -> Path:
    """Copy the script plus its shared lib into a committed throwaway repo.

    The fixture files must be committed: git status is the precheck's only
    change oracle, so untracked fixture files would look like changes.
    """
    root = base / "repo"
    (root / "scripts" / "lib").mkdir(parents=True)
    (root / "tests").mkdir()
    shutil.copyfile(SCRIPT, root / "scripts" / "precheck.ps1")
    shutil.copyfile(LIB, root / "scripts" / "lib" / "project_environment.ps1")
    _git(root, "init")
    _git(root, "add", "-A")
    _git(
        root,
        "-c",
        "user.email=precheck-test@example.com",
        "-c",
        "user.name=precheck-test",
        "commit",
        "-q",
        "-m",
        "fixture",
    )
    return root


class PrecheckScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        if shutil.which("pwsh") is None:
            self.skipTest("PowerShell 7 is unavailable")
        self._tmp = tempfile.TemporaryDirectory(prefix="precheck-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = _materialize_repo(Path(self._tmp.name))

    def _run(self, *extra: str) -> subprocess.CompletedProcess[str]:
        pwsh = shutil.which("pwsh")
        assert pwsh is not None
        env = os.environ.copy()
        # The legs run ruff/mypy/pytest through the shared resolver; pin it
        # to this interpreter so the temp repo cannot fall back to a PATH
        # python without the dev tooling.
        env["VPS_SSH_LAUNCHER_PYTHON"] = sys.executable
        # Bytes, not text=True: a thrown REFUSE renders in the system locale
        # (GBK here) and a strict UTF-8 reader would die on it.
        raw = subprocess.run(
            [
                pwsh,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(self.root / "scripts" / "precheck.ps1"),
                *extra,
            ],
            cwd=str(self.root),
            env=env,
            capture_output=True,
            check=False,
            timeout=180,
        )
        return subprocess.CompletedProcess(
            raw.args,
            raw.returncode,
            raw.stdout.decode("utf-8", errors="replace"),
            raw.stderr.decode("utf-8", errors="replace"),
        )

    def _write(self, relative: str, content: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_clean_tree_passes_without_any_leg(self) -> None:
        result = self._run()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PRECHECK_RESULT=PASS (working tree clean)", result.stdout)
        self.assertIn("PRECHECK_EXIT=0", result.stdout)

    def test_format_drift_fails_with_the_leg_named(self) -> None:
        # ruff check's default rule set keeps `x=1` legal; only the formatter
        # flags it, which pins that the leg list names the failing leg alone.
        self._write("scripts/_fixture_bad.py", "x=1\n")
        result = self._run()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("PRECHECK_RESULT=FAIL (legs: precheck:format)", result.stdout)
        self.assertIn("PRECHECK_EXIT=1", result.stdout)

    def test_stem_mapping_runs_the_mapped_test_and_reports_its_failure(self) -> None:
        self._write("scripts/demo.py", "VALUE = 1\n")
        self._write(
            "tests/test_demo.py",
            "import unittest\n\n\nclass Demo(unittest.TestCase):\n"
            '    def test_demo(self) -> None:\n        self.fail("fixture")\n',
        )
        result = self._run()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("==> precheck:pytest targets: tests/test_demo.py", result.stdout)
        self.assertIn("PRECHECK_RESULT=FAIL (legs: precheck:test)", result.stdout)

    def test_support_module_change_widens_to_the_whole_tests_tree(self) -> None:
        self._write("tests/conftest.py", "SUPPORT = 1\n")
        result = self._run()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("==> precheck:pytest targets: tests ", result.stdout)
        # The fixture tests tree collects nothing: exit 5 is tolerated, the
        # leg still counts as passed, and the empty-tree report stays PASS.
        self.assertIn("==> precheck:test OK (exit 5)", result.stdout)
        self.assertIn("PRECHECK_RESULT=PASS", result.stdout)

    def test_tests_parameter_appends_and_refuses_missing_targets(self) -> None:
        self._write("scripts/demo.py", "VALUE = 1\n")
        self._write(
            "tests/test_extra.py",
            "import unittest\n\n\nclass Extra(unittest.TestCase):\n"
            "    def test_extra(self) -> None:\n        self.assertTrue(True)\n",
        )
        result = self._run("-Tests", "tests/test_extra.py")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("targets: tests/test_extra.py (extend with -Tests", result.stdout)
        self.assertIn("PRECHECK_RESULT=PASS", result.stdout)

        missing = self._run("-Tests", "tests/missing.py")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("does not exist", missing.stderr)


if __name__ == "__main__":
    unittest.main()
