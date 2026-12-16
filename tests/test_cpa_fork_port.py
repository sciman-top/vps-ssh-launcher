"""Tests for the parameterized fork port (three-way merge + gate) script."""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PORT_PS1 = ROOT / "scripts" / "cpa_fork_port.ps1"


def _payload(text: str) -> str:
    payloads = re.findall(r"@'\r?\n(.*?)\r?\n'@", text, flags=re.DOTALL)
    assert len(payloads) == 1, (
        f"expected exactly 1 port bash payload, got {len(payloads)}"
    )
    # re.findall with flags types as a union; narrow before returning.
    payload = payloads[0]
    assert isinstance(payload, str)
    return payload.replace("\r\n", "\n")


class CpaForkPortScriptTests(unittest.TestCase):
    def test_port_payload_passes_git_bash_syntax_check(self) -> None:
        bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if not bash.is_file():
            self.skipTest("Git Bash is unavailable")
        result = subprocess.run(
            [str(bash), "-l", "-n"],
            input=_payload(PORT_PS1.read_text(encoding="utf-8")),
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, f"bash -n failed: {result.stderr}")

    def test_port_encodes_the_process_lessons(self) -> None:
        text = PORT_PS1.read_text(encoding="utf-8")
        payload = _payload(text)
        # Merge base derives from the pinned patch (no reusable stale branch).
        self.assertIn("checkout -q -b overlay", payload)
        self.assertIn("apply --whitespace=nowarn", payload)
        # Pristine trees export LF and rsync with --delete but never touch .git
        # (2026-12-15: rsync deleted the repo it was writing).
        self.assertEqual(
            payload.count('git -C "$REPO" -c core.autocrlf=false archive'),
            3,
            "from, to, and verify trees must all export with autocrlf=false",
        )
        self.assertEqual(payload.count("rsync -a --delete --exclude=/.git"), 2)
        # Exported patch must reproduce the merge tree before any test runs.
        self.assertIn("REPRO_IDENTICAL", payload)
        self.assertIn("REPRO_MISMATCH", payload)
        # Merge conflicts stop the port with a distinct code.
        self.assertIn("MERGE_CONFLICTS", payload)
        self.assertIn("exit 30", payload)
        # Gates: merged tree first, package-level ^FAIL rows (build failures
        # included), serial isolation, pristine comparison, flake verdict.
        self.assertIn("go test ./internal/... ./sdk/... ./cmd/...", payload)
        self.assertIn("awk 'NF >= 2 && $1 == \"FAIL\" { print $2 }'", payload)
        self.assertIn("go test -p 1 -count=1 $PKGS", payload)
        self.assertIn("MERGED_UNIQUE_FAILURES", payload)
        self.assertIn("FLAKY_ISOLATED_OK", payload)
        self.assertIn("PRISTINE_CONTAINED", payload)
        self.assertIn("FULL_PRISTINE_GATE", payload)
        # Vet runs the same verdict rule: pristine-tag findings (v8.1.29
        # copylocks in host_test.go) ride upstream, merged-unique ones block.
        self.assertIn("PRISTINE_VET_CONTAINED", payload)
        self.assertIn("MERGED_UNIQUE_VET_FAILURES", payload)
        # Toolchain pin by builder-tag Go version; persistent shared caches.
        self.assertIn("GOTOOLCHAIN=local", payload)
        self.assertIn("${HOME:-/root}/.cache/vps-ssh-launcher/cpa-fork-go", payload)
        # Driver-side guards.
        self.assertIn("REFUSE an explicit -Overlays identity is required", text)
        self.assertIn("REFUSE -OutPatch must point into scripts/patches", text)
        self.assertIn("REFUSE -OutPatch must stay inside the repository", text)
        self.assertIn("No patch under scripts/patches matches -PatchSha256", text)
        # stderr/merged inside WSL (2026-12-05 stream-offset lesson).
        self.assertIn("exec bash -l '$wslScriptPath' 2>&1", text)

    def test_fail_package_extraction_replays_on_real_bash(self) -> None:
        """^FAIL package rows only: --- FAIL lines and bare summaries stay out."""
        bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if not bash.is_file():
            self.skipTest("Git Bash is unavailable")
        payload = _payload(PORT_PS1.read_text(encoding="utf-8"))
        start = payload.index("fail_packages()")
        end = payload.index("compare_fail_sets()")
        block = payload[start:end]
        script = (
            "set -Eeuo pipefail\n"
            "cat > /tmp/port-fixture-log <<'EOF'\n"
            "ok   github.com/x/y\t0.01s\n"
            "FAIL\tgithub.com/x/a\t0.50s\n"
            "--- FAIL: TestX (0.00s)\n"
            "FAIL\tgithub.com/x/b [build failed]\n"
            "FAIL\n"
            "EOF\n"
            "fail_packages() {\n" + block[block.index("  # Package-level") :] + "\n"
            "fail_packages /tmp/port-fixture-log\n"
            "rm -f /tmp/port-fixture-log\n"
        )
        result = subprocess.run(
            [bash.as_posix(), "-c", script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertEqual(result.stdout.split(), ["github.com/x/a", "github.com/x/b"])

    def test_compare_fail_sets_replays_on_real_bash(self) -> None:
        """Only merged-tree-unique failures may block the port."""
        bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if not bash.is_file():
            self.skipTest("Git Bash is unavailable")
        payload = _payload(PORT_PS1.read_text(encoding="utf-8"))
        start = payload.index("# ==COMPARE_FAIL_SETS==")
        end = payload.index('(cd "$MERGE" && go vet')
        block = payload[start:end]
        script = (
            "set -Eeuo pipefail\n"
            "WORKDIR=$(mktemp -d)\n"
            "trap 'rm -rf \"$WORKDIR\"' EXIT\n"
            'cd "$WORKDIR"\n' + block + "\n"
            # Inputs are fail_packages() outputs: bare package lists.
            'printf "github.com/x/a\\ngithub.com/x/b\\n" > merged.txt\n'
            'printf "github.com/x/b\\n" > pristine.txt\n'
            "compare_fail_sets merged.txt pristine.txt unique.txt\n"
            'echo "unique=$(cat unique.txt | tr "\\n" ",")"\n'
            'printf "github.com/x/b\\n" > merged2.txt\n'
            "compare_fail_sets merged2.txt pristine.txt unique2.txt\n"
            'echo "unique2=$(cat unique2.txt | tr "\\n" ",")"\n'
        )
        result = subprocess.run(
            [bash.as_posix(), "-c", script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertIn("unique=github.com/x/a,", result.stdout)
        self.assertIn("unique2=", result.stdout)


if __name__ == "__main__":
    unittest.main()
