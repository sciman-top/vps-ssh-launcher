"""Tests for the parameterized fork port (three-way merge + gate) script."""

from __future__ import annotations

import importlib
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
        # Vet is scoped to the packages the overlay touches. The first real
        # run (v8.1.29, 2026-12-16) spent ~85s on two tree-wide vet runs whose
        # only finding was upstream-native; a scoped finding is ours by
        # construction, so no pristine comparison is needed and none remains.
        self.assertIn('git -C "$MERGE" apply --numstat "$NEW_PATCH"', payload)
        self.assertIn("go vet $VET_PKGS", payload)
        self.assertIn("OVERLAY_VET_FAILED", payload)
        self.assertNotIn("go vet ./...", payload)
        self.assertNotIn("PRISTINE_VET_CONTAINED", payload)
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

    def test_overlay_vet_packages_replays_on_real_bash(self) -> None:
        """Vet scope = Go packages the exported overlay still has sources in."""
        bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if not bash.is_file():
            self.skipTest("Git Bash is unavailable")
        payload = _payload(PORT_PS1.read_text(encoding="utf-8"))
        start = payload.index("overlay_vet_packages() {")
        end = payload.index('git -C "$MERGE" apply --numstat "$NEW_PATCH"')
        block = payload[start:end]
        script = (
            "set -Eeuo pipefail\n"
            "WORKDIR=$(mktemp -d)\n"
            "trap 'rm -rf \"$WORKDIR\"' EXIT\n"
            'MERGE="$WORKDIR/tree"\n'
            'mkdir -p "$MERGE/internal/config" "$MERGE/internal/new" "$MERGE/internal/gone" "$MERGE/docs"\n'
            'touch "$MERGE/main.go" "$MERGE/internal/config/a.go" "$MERGE/internal/config/b_test.go"\n'
            'touch "$MERGE/internal/new/renamed.go" "$MERGE/internal/gone/notes.txt" "$MERGE/docs/x.md"\n'
            "cat > \"$WORKDIR/numstat.txt\" <<'EOF'\n"
            "12\t3\tinternal/config/config_v8.go\n"
            "1\t0\tinternal/runtime/executor/codex_executor_stream.go\n"
            "0\t9\tinternal/gone/old.go\n"
            "2\t2\tdocs/x.md\n"
            "-\t-\tassets/blob.bin\n"
            "5\t0\tinternal/{old => new}/renamed.go\n"
            "1\t0\tmain.go\n"
            "EOF\n" + block + 'overlay_vet_packages "$WORKDIR/numstat.txt"\n'
            ': > "$WORKDIR/none.txt"\n'
            'echo "none=[$(overlay_vet_packages "$WORKDIR/none.txt")] rc=$?"\n'
        )
        result = subprocess.run(
            [bash.as_posix(), "-c", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        lines = result.stdout.splitlines()
        # Touched and present: config (incl. its _test.go), the new side of a
        # rename, and the repo root. Excluded: a directory absent from the
        # merge tree, a directory the overlay left without Go files, and a
        # non-Go path.
        self.assertEqual(lines[0], ".")
        self.assertEqual(lines[1], "./internal/config")
        self.assertEqual(lines[2], "./internal/new")
        # An overlay without Go files yields an empty list without failing
        # under set -e / pipefail (grep finds nothing).
        self.assertEqual(lines[3], "none=[] rc=0")

    def test_remote_path_grammar_is_shared_across_the_chain(self) -> None:
        """Dots inside a segment are fine; a "." or ".." segment is not.

        The chain scripts each carried their own remote-path pattern: port
        and rebuild refused dots (so -StageDir /var/tmp/cpa-port-v8.1.29 was
        rejected on 2026-12-16), while transfer, rollout and -CacheDir
        accepted them together with traversal segments -- and
        ArchiveProvenance ends with rm -rf on -RemoteStageDir.
        """
        segment = r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*"
        grammar = rf"(?:/{segment})*$"
        scripts = ROOT / "scripts"
        attribute = re.compile(
            r"\[ValidatePattern\((['\"])([^'\"]*)\1\)\]\s*\r?\n\s*\[string\]\$(\w+)"
        )
        expected = {
            "cpa_fork_port.ps1": {
                "StageDir": rf"^/(?:root|var/tmp)/{segment}{grammar}"
            },
            "cpa_fork_rebuild.ps1": {
                "StageDir": rf"^/(?:root|var/tmp)/{segment}{grammar}",
                "CacheDir": rf"^/(?:root|var/tmp|home)/{segment}{grammar}",
            },
            "cpa_fork_rollout.ps1": {
                "RemoteBinaryPath": rf"^/var/tmp/{segment}{grammar}",
                "RemoteStageDir": rf"^/var/tmp/{segment}{grammar}",
            },
        }
        accepted = (
            "/var/tmp/cpa-port-v8.1.29",
            "/var/tmp/cpa-v8.1.29-fork-provenance",
            "/var/tmp/cpa-v8.1.29-fork-provenance/"
            "CLIProxyAPI-8.1.29-daily-cap-overload-retry-hold-bound",
            "/var/tmp/cpa-fork-sync-AbC123",
            "/var/tmp/cpa-port-v8129",
        )
        refused = (
            "/var/tmp/..",
            "/var/tmp/x/..",
            "/var/tmp/.",
            "/var/tmp/x/./y",
            "/var/tmp/a.b/",
            "/var/tmp/.hidden",
            "/var/tmp/trailing..",
            "/var/tmp/has space",
        )
        for name, wanted in expected.items():
            found = {
                param: pattern
                for _quote, pattern, param in attribute.findall(
                    (scripts / name).read_text(encoding="utf-8")
                )
                if param in wanted
            }
            self.assertEqual(found, wanted, name)
            primary = found[next(iter(wanted))]
            for path in accepted:
                self.assertTrue(re.fullmatch(primary, path), (name, path))
            for path in refused:
                self.assertFalse(
                    any(re.fullmatch(pattern, path) for pattern in found.values()),
                    (name, path),
                )
        # transfer.py is Python: exercise its validator, not its source text.
        transfer = importlib.import_module("scripts.cpa_fork_transfer")
        for path in accepted:
            transfer._validate_pattern(path, transfer._REMOTE_TMP_DIR_RE, "X")
        for path in refused:
            with self.assertRaises(ValueError, msg=path):
                transfer._validate_pattern(path, transfer._REMOTE_TMP_DIR_RE, "X")

    def test_compare_fail_sets_replays_on_real_bash(self) -> None:
        """Only merged-tree-unique failures may block the port."""
        bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if not bash.is_file():
            self.skipTest("Git Bash is unavailable")
        payload = _payload(PORT_PS1.read_text(encoding="utf-8"))
        start = payload.index("# ==COMPARE_FAIL_SETS==")
        end = payload.index("# ==MERGED_VET==")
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
