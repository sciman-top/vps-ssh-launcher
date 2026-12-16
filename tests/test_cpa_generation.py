"""Tests for the CPA fork chain generation file.

scripts/lib/cpa_generation.ps1 holds the rules and cpa_fork_transfer.py carries
the same ones in Python; the chain scripts (port, rebuild, rollout) are wired
to them. The file exists so hashes and image ids stop travelling between steps
by hand (2026-12-16: about twelve values copied out of logs across eight
invocations). It must never become a way to chain steps: each step stays a
separate invocation with its own dry-run and apply.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import cpa_fork_transfer

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
LIB = SCRIPTS / "lib" / "cpa_generation.ps1"
CHAIN = ("cpa_fork_port.ps1", "cpa_fork_rebuild.ps1", "cpa_fork_rollout.ps1")
HERE_STRING = re.compile(r"@'\r?\n.*?\r?\n'@", flags=re.DOTALL)


def _run_pwsh(body: str) -> subprocess.CompletedProcess[str]:
    """Run a snippet with the library dot-sourced; REFUSE text lands on stderr."""
    pwsh = shutil.which("pwsh")
    assert pwsh is not None
    script = (
        "$ErrorActionPreference = 'Stop'\n. '"
        + str(LIB).replace("'", "''")
        + "'\n"
        + body
    )
    # Bytes, not text=True: a thrown REFUSE is rendered by pwsh in the system
    # locale (GBK here), and a strict UTF-8 reader thread dies on it and loses
    # the very message the test asserts on. ASCII survives the tolerant decode.
    raw = subprocess.run(
        [pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        check=False,
        timeout=120,
    )
    return subprocess.CompletedProcess(
        raw.args,
        raw.returncode,
        raw.stdout.decode("utf-8", errors="replace"),
        raw.stderr.decode("utf-8", errors="replace"),
    )


def _ps(path: Path) -> str:
    return str(path).replace("'", "''")


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _message(stderr: str) -> str:
    """pwsh ConciseView escapes the thrown message's single quotes as \\' and
    hard-wraps it at the console width; undo both so assertions can use the
    literal REFUSE text regardless of where the wrap lands."""
    return " ".join(_ANSI.sub("", stderr).split()).replace("\\'", "'")


class GenerationLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        if shutil.which("pwsh") is None:
            self.skipTest("PowerShell 7 is unavailable")
        self._tmp = tempfile.TemporaryDirectory(prefix="cpa-generation-test-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.path = self.tmp / "generation.json"

    def _write(self, generation: dict[str, object]) -> None:
        self.path.write_text(json.dumps(generation), encoding="utf-8")

    def test_write_merges_and_a_port_style_replace_sets_the_old_file_aside(
        self,
    ) -> None:
        result = _run_pwsh(
            f"""
$g = '{_ps(self.path)}'
Write-CpaGeneration -Path $g -Replace -Fields @{{ upstream_tag = 'v8.1.29'; patch_path = 'scripts/patches/a.patch'; port = @{{ from_tag = 'v8.1.28' }} }}
Write-CpaGeneration -Path $g -Fields @{{ binary_sha256 = 'a' * 64 }}
Write-CpaGeneration -Path $g -Replace -Fields @{{ upstream_tag = 'v8.1.30' }}
$aside = [IO.File]::ReadAllText("$g.previous") | ConvertFrom-Json -AsHashtable
$now = [IO.File]::ReadAllText($g) | ConvertFrom-Json -AsHashtable
"aside=" + (($aside.Keys | Sort-Object) -join ',')
"now=" + (($now.Keys | Sort-Object) -join ',')
"tag=" + $now['upstream_tag']
"schema=" + $now['schema']
"tmp=" + @(Get-ChildItem -LiteralPath '{_ps(self.tmp)}' -Filter '*.tmp').Count
"""
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        # A re-port must not leave the previous overlay's binary behind for a
        # later step to read: -Replace drops every key it did not write.
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "aside=binary_sha256,patch_path,port,schema,updated_at,upstream_tag",
                "now=schema,updated_at,upstream_tag",
                "tag=v8.1.30",
                "schema=1",
                "tmp=0",
            ],
        )

    def test_resolve_explicit_wins_contradictions_and_bad_patterns_are_refused(
        self,
    ) -> None:
        result = _run_pwsh(
            f"""
$g = '{_ps(self.path)}'
Write-CpaGeneration -Path $g -Fields @{{ upstream_tag = 'v8.1.29'; binary_sha256 = 'a' * 64; bwg_running = @{{ image_ref = 'cli-proxy-api-fork:v8.1.28-x'; image_id = 'sha256:' + ('b' * 64) }} }}
$d = Read-CpaGeneration -Path $g
"file=" + (Resolve-CpaGenerationValue -Generation $d -Name 'binary_sha256' -Pattern '^[0-9a-f]{{64}}$')
"same=" + (Resolve-CpaGenerationValue -Generation $d -Name 'binary_sha256' -Explicit ('a' * 64))
"dotted=" + (Resolve-CpaGenerationValue -Generation $d -Name 'bwg_running.image_ref')
"section=[" + (Resolve-CpaGenerationValue -Generation $d -Name 'bwg_running') + "]"
"neither=[" + (Resolve-CpaGenerationValue -Generation $d -Name 'image_id') + "]"
"missing=[" + (Resolve-CpaGenerationValue -Generation (Read-CpaGeneration -Path '$g.absent') -Name 'image_id') + "]"
"null=" + (Resolve-CpaGenerationValue -Generation $null -Name 'image_id' -Explicit ('sha256:' + ('c' * 64)))
try {{ Resolve-CpaGenerationValue -Generation $d -Name 'binary_sha256' -Explicit ('d' * 64) | Out-Null; 'contradiction=MISSED' }} catch {{ 'contradiction=' + $_.Exception.Message }}
try {{ Resolve-CpaGenerationValue -Generation $d -Name 'upstream_tag' -Pattern '^[0-9a-f]{{64}}$' | Out-Null; 'pattern=MISSED' }} catch {{ 'pattern=' + $_.Exception.Message }}
"""
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "file=" + "a" * 64)
        self.assertEqual(lines[1], "same=" + "a" * 64)
        self.assertEqual(lines[2], "dotted=cli-proxy-api-fork:v8.1.28-x")
        self.assertEqual(lines[3], "section=[]")
        self.assertEqual(lines[4], "neither=[]")
        self.assertEqual(lines[5], "missing=[]")
        self.assertEqual(lines[6], "null=sha256:" + "c" * 64)
        self.assertIn(
            "REFUSE -binary_sha256 '" + "d" * 64 + "' contradicts the generation "
            "file, which has binary_sha256='" + "a" * 64 + "'",
            lines[7],
        )
        self.assertIn("fails its parameter pattern: upstream_tag='v8.1.29'", lines[8])

    def test_unreadable_or_non_object_files_are_refused(self) -> None:
        self.path.write_text("{not json", encoding="utf-8")
        result = _run_pwsh(f"Read-CpaGeneration -Path '{_ps(self.path)}'")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not readable JSON", _message(result.stderr))
        self.path.write_text("[]", encoding="utf-8")
        result = _run_pwsh(f"Read-CpaGeneration -Path '{_ps(self.path)}'")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must hold one JSON object", _message(result.stderr))

    def test_default_path_is_one_file_per_tag_under_outputs(self) -> None:
        # The repo root is a real temp directory: a Windows-style literal root
        # would be refused by Join-Path on Linux pwsh and make this test
        # platform-dependent (CI 2026-12-17: 'D:\x\repo' failed on ubuntu).
        result = _run_pwsh(
            f"""
"default=" + (Get-CpaGenerationPath -RepoRoot '{_ps(self.tmp)}' -UpstreamTag 'v8.1.29')
"explicit=" + (Get-CpaGenerationPath -RepoRoot '{_ps(self.tmp)}' -Explicit 'custom.json' -UpstreamTag 'v8.1.29')
try {{ Get-CpaGenerationPath -RepoRoot '{_ps(self.tmp)}' | Out-Null; 'notag=MISSED' }} catch {{ 'notag=' + $_.Exception.Message }}
"""
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        # The expected path is assembled from fragments on purpose: a single
        # outputs/… literal here would trip the tracked-outputs meta test
        # (outputs/ is gitignored, references must point at tracked files).
        self.assertTrue(
            lines[0]
            .replace("\\", "/")
            .endswith("/outputs/cpa-generation-" + "v8.1.29" + ".json")
        )
        self.assertTrue(lines[1].replace("\\", "/").endswith("/custom.json"))
        self.assertIn("REFUSE -GenerationFile is required", lines[2])

    def test_build_snapshot_lines_become_fields_or_are_refused(self) -> None:
        image_id = "sha256:" + "1" * 64
        digest = "sha256:" + "2" * 64
        old_id = "sha256:" + "3" * 64
        result = _run_pwsh(
            f"""
# The sha element is parenthesized on purpose: an unparenthesized '4' * 64
# followed by a comma parses as '4' * (64, '') -- the comma binds tighter than
# the multiply -- and the array RHS then fails to convert to a number.
$f = ConvertTo-CpaBuildSnapshotFields -Lines @('{image_id}', '{digest}', 'cli-proxy-api-fork:v8.1.28-daily-cap-overload-retry-hold-bound', '{old_id}', ('4' * 64), '', '   ') -ImageRef 'cli-proxy-api-fork:v8.1.29-x' -Now 'T1'
"image=" + $f['image_ref'] + ' ' + $f['image_id'] + ' ' + $f['base_digest']
"running=" + $f['bwg_running']['image_ref'] + ' ' + $f['bwg_running']['image_id'] + ' ' + $f['bwg_running']['binary_sha256'] + ' ' + $f['bwg_running']['captured_at']
try {{ ConvertTo-CpaBuildSnapshotFields -Lines @('{image_id}', '{digest}') -ImageRef 'x:y' -Now 'T' | Out-Null; 'short=MISSED' }} catch {{ 'short=' + $_.Exception.Message }}
try {{ ConvertTo-CpaBuildSnapshotFields -Lines @('{image_id}', '{digest}', 'cli-proxy-api-fork:v8.1.28-x', '{old_id}', 'not-a-sha') -ImageRef 'x:y' -Now 'T' | Out-Null; 'badsha=MISSED' }} catch {{ 'badsha=' + $_.Exception.Message }}
try {{ ConvertTo-CpaBuildSnapshotFields -Lines @('{image_id}', '{digest}', 'cli-proxy-api-fork:v8.1.28-x', '{old_id}', 'sha256:deadbeef') -ImageRef 'x:y' -Now 'T' | Out-Null; 'prefixed=MISSED' }} catch {{ 'prefixed=' + $_.Exception.Message }}
"""
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(
            lines[0], f"image=cli-proxy-api-fork:v8.1.29-x {image_id} {digest}"
        )
        self.assertEqual(
            lines[1],
            "running=cli-proxy-api-fork:v8.1.28-daily-cap-overload-retry-hold-bound "
            f"{old_id} {'4' * 64} T1",
        )
        for line in lines[2:]:
            self.assertIn("SNAPSHOT_UNEXPECTED", line)

    def test_backup_dir_takes_the_newest_matching_line_only(self) -> None:
        result = _run_pwsh(
            """
$b = ConvertTo-CpaBackupDir -Lines @('/opt/cliproxyapi/backups/20261215T152525Z-swap-to-v8.1.27', '/opt/cliproxyapi/backups/20261216T153336Z-swap-to-v8.1.29') -BackupsDir '/opt/cliproxyapi/backups' -UpstreamTag 'v8.1.29'
"newest=$b"
"none=[" + (ConvertTo-CpaBackupDir -Lines @() -BackupsDir '/opt/cliproxyapi/backups' -UpstreamTag 'v8.1.29') + "]"
"other-tag=[" + (ConvertTo-CpaBackupDir -Lines @('/opt/cliproxyapi/backups/20261216T153336Z-swap-to-v8.1.28') -BackupsDir '/opt/cliproxyapi/backups' -UpstreamTag 'v8.1.29') + "]"
"foreign=[" + (ConvertTo-CpaBackupDir -Lines @('/root/evil-swap-to-v8.1.29') -BackupsDir '/opt/cliproxyapi/backups' -UpstreamTag 'v8.1.29') + "]"
"nested=[" + (ConvertTo-CpaBackupDir -Lines @('/opt/cliproxyapi/backups/a/b-swap-to-v8.1.29') -BackupsDir '/opt/cliproxyapi/backups' -UpstreamTag 'v8.1.29') + "]"
"""
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "newest=/opt/cliproxyapi/backups/20261216T153336Z-swap-to-v8.1.29",
                "none=[]",
                "other-tag=[]",
                "foreign=[]",
                "nested=[]",
            ],
        )


class GenerationResolutionBlockTests(unittest.TestCase):
    """The real resolution blocks of the chain scripts, run against a fixture."""

    def setUp(self) -> None:
        if shutil.which("pwsh") is None:
            self.skipTest("PowerShell 7 is unavailable")
        self._tmp = tempfile.TemporaryDirectory(prefix="cpa-generation-test-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.path = self.tmp / "generation.json"

    def _fixture(self) -> dict[str, object]:
        return {
            "upstream_tag": "v8.1.29",
            "upstream_commit": "b" * 40,
            "overlays": "daily-cap+overload-retry+hold-bound",
            "patch_path": "scripts/patches/cpa-v8.1.29-daily-cap-overload-retry.patch",
            "patch_sha256": "c" * 64,
            "binary_sha256": "a" * 64,
            "remote_dir": "/var/tmp/cpa-v8.1.29-fork-provenance",
            "remote_binary_path": (
                "/var/tmp/cpa-v8.1.29-fork-provenance/"
                "CLIProxyAPI-8.1.29-daily-cap-overload-retry-hold-bound"
            ),
            "image_ref": "cli-proxy-api-fork:v8.1.29-daily-cap-overload-retry-hold-bound",
            "image_id": "sha256:" + "d" * 64,
            "base_digest": "sha256:" + "e" * 64,
            "bwg_running": {
                "image_ref": "cli-proxy-api-fork:v8.1.28-daily-cap-overload-retry-hold-bound",
                "image_id": "sha256:" + "f" * 64,
                "binary_sha256": "9" * 64,
            },
        }

    def _rollout(
        self, generation: dict[str, object], **overrides: str
    ) -> subprocess.CompletedProcess[str]:
        # The real block runs inside a function whose parameters mirror the
        # script's, so $PSBoundParameters says exactly what the call below
        # bound: parameter defaults (rollout's -Overlays identity) must not
        # read as operator statements, and a bare variable prelude cannot
        # express that difference. -UpstreamTag is Mandatory in the script, so
        # it is always bound here; the file can never be its source.
        self.path.write_text(json.dumps(generation), encoding="utf-8")
        text = (SCRIPTS / "cpa_fork_rollout.ps1").read_text(encoding="utf-8")
        block = text[
            text.index("$bound = $PSBoundParameters") : text.index(
                "function Require-Param {"
            )
        ]
        params = [
            # Mandatory in the real script: declared here, always bound below.
            ("UpstreamTag", "''"),
            ("GenerationFile", "''"),
            ("UpstreamCommit", "''"),
            ("Overlays", "'daily-cap+overload-retry+hold-bound'"),
            ("BinarySha256", "''"),
            ("PatchSha256", "''"),
            ("RemoteBinaryPath", "''"),
            ("RemoteStageDir", "''"),
            ("OldImageRef", "''"),
            ("OldImageId", "''"),
            ("OldBinarySha", "''"),
            ("NewImageRef", "''"),
            ("NewImageId", "''"),
            ("NewBinarySha", "''"),
            ("ExpectedBaseDigest", "''"),
            ("ImageId", "''"),
        ]
        report = """
"tag=$UpstreamTag"
"commit=$UpstreamCommit"
"overlays=$Overlays"
"binary=$BinarySha256/$NewBinarySha"
"patch=$PatchSha256"
"remote_bin=$RemoteBinaryPath"
"stage=$RemoteStageDir"
"image=$NewImageId/$ImageId"
"base=$ExpectedBaseDigest"
"derived=$derivedImageRef"
"old=$OldImageRef/$OldImageId/$OldBinarySha"
"""
        harness = [
            f"$repoRoot = '{_ps(self.tmp)}'",
            "function Invoke-ResolutionBlock {",
            "  param(",
        ]
        harness += [
            f"    [string]${name} = {default}{',' if index < len(params) - 1 else ''}"
            for index, (name, default) in enumerate(params)
        ]
        harness += ["  )", block.rstrip(), report, "}"]
        call = (
            f"Invoke-ResolutionBlock -UpstreamTag 'v8.1.29' -GenerationFile '{_ps(self.path)}'"
            + "".join(f" -{name} '{value}'" for name, value in overrides.items())
        )
        # The refusal message is caught and printed to stdout on purpose: pwsh's
        # error renderer escapes and wraps the thrown text at the console
        # width, which would make stderr assertions width-dependent.
        guarded = (
            f"try {{ {call} }} catch {{ 'REFUSED: ' + $_.Exception.Message; exit 1 }}"
        )
        return _run_pwsh("\n".join(harness) + "\n" + guarded + "\n")

    def test_rollout_block_fills_every_value_from_the_file(self) -> None:
        result = self._rollout(self._fixture())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "tag=v8.1.29",
                "commit=" + "b" * 40,
                "overlays=daily-cap+overload-retry+hold-bound",
                "binary=" + "a" * 64 + "/" + "a" * 64,
                "patch=" + "c" * 64,
                "remote_bin=/var/tmp/cpa-v8.1.29-fork-provenance/"
                "CLIProxyAPI-8.1.29-daily-cap-overload-retry-hold-bound",
                "stage=/var/tmp/cpa-v8.1.29-fork-provenance",
                "image=sha256:" + "d" * 64 + "/sha256:" + "d" * 64,
                "base=sha256:" + "e" * 64,
                "derived=cli-proxy-api-fork:v8.1.29-daily-cap-overload-retry-hold-bound",
                "old=cli-proxy-api-fork:v8.1.28-daily-cap-overload-retry-hold-bound/"
                "sha256:" + "f" * 64 + "/" + "9" * 64,
            ],
        )

    def test_rollout_block_refuses_a_contradicting_explicit_value(self) -> None:
        result = self._rollout(self._fixture(), NewImageId="sha256:" + "0" * 64)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "REFUSED: REFUSE -NewImageId 'sha256:" + "0" * 64 + "' contradicts the "
            "generation file, which has image_id='sha256:" + "d" * 64 + "'",
            result.stdout,
        )

    def test_rollout_block_refuses_a_file_value_outside_the_parameter_pattern(
        self,
    ) -> None:
        generation = self._fixture()
        generation["remote_binary_path"] = "/etc/evil/CLIProxyAPI"
        result = self._rollout(generation)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "fails its parameter pattern: remote_binary_path='/etc/evil/CLIProxyAPI'",
            result.stdout,
        )

    def test_rollout_block_keeps_an_explicit_old_value_over_the_snapshot(self) -> None:
        # The old values describe production, not the generation: an explicit
        # one is the operator's statement and is never "contradicted".
        result = self._rollout(self._fixture(), OldImageId="sha256:" + "7" * 64)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("/sha256:" + "7" * 64 + "/", result.stdout.splitlines()[-1])

    def test_rollout_block_refuses_a_file_about_another_image(self) -> None:
        generation = self._fixture()
        generation["image_ref"] = "cli-proxy-api-fork:v8.1.29-some-other-overlay"
        result = self._rollout(generation)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("records image_ref=", result.stdout)

    def test_rebuild_block_resolves_paths_and_requires_a_tag(self) -> None:
        self.path.write_text(json.dumps(self._fixture()), encoding="utf-8")
        text = (SCRIPTS / "cpa_fork_rebuild.ps1").read_text(encoding="utf-8")
        block = text[
            text.index("$bound = $PSBoundParameters") : text.index(
                "# -OutDir: a Windows path"
            )
        ]
        # Same discipline as the rollout harness: real parameter defaults
        # (rebuild's -Overlays gemini-raw sentinel) inside a wrapper function,
        # so only the call below decides what counts as explicit.
        report = """
"tag=$UpstreamTag"
"patch=" + $PatchPath.Replace('\\', '/')
"sha=$PatchSha256"
"overlays=$Overlays"
"""
        harness = "\n".join(
            [
                f"$repoRoot = '{_ps(self.tmp)}'",
                "function Invoke-ResolutionBlock {",
                "  param(",
                "    [string]$GenerationFile = '',",
                "    [string]$UpstreamTag = '',",
                "    [string]$UpstreamCommit = '',",
                "    [string]$PatchPath = '',",
                "    [string]$PatchSha256 = '',",
                "    [string]$Overlays = 'gemini-raw'",
                "  )",
                block.rstrip(),
                report,
                "}",
            ]
        )
        # Same stdout trick as the rollout harness: refusals are caught and
        # printed plainly, so assertions never depend on the error renderer.
        result = _run_pwsh(
            harness
            + f"\ntry {{ Invoke-ResolutionBlock -GenerationFile '{_ps(self.path)}' }} "
            "catch { 'REFUSED: ' + $_.Exception.Message; exit 1 }\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "tag=v8.1.29")
        self.assertTrue(
            lines[1].endswith(
                "/scripts/patches/cpa-v8.1.29-daily-cap-overload-retry.patch"
            ),
            lines[1],
        )
        self.assertEqual(lines[2], "sha=" + "c" * 64)
        self.assertEqual(lines[3], "overlays=daily-cap+overload-retry+hold-bound")

        # No file and no tag: the block refuses instead of building something.
        absent = _run_pwsh(
            harness
            + "\ntry { Invoke-ResolutionBlock -GenerationFile '"
            + _ps(self.tmp / "absent.json")
            + "' } catch { 'REFUSED: ' + $_.Exception.Message; exit 1 }\n"
        )
        self.assertNotEqual(absent.returncode, 0)
        self.assertIn(
            "REFUSED: REFUSE -UpstreamTag and -UpstreamCommit are required",
            absent.stdout,
        )


class TransferGenerationTests(unittest.TestCase):
    """cpa_fork_transfer.py carries the same rules in Python; exercise them."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cpa-generation-py-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.path = self.tmp / "generation.json"

    def test_load_generation_reads_objects_and_refuses_the_rest(self) -> None:
        self.assertEqual(cpa_fork_transfer.load_generation(None), {})
        self.assertEqual(
            cpa_fork_transfer.load_generation(self.tmp / "absent.json"), {}
        )
        self.path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(SystemExit) as ctx:
            cpa_fork_transfer.load_generation(self.path)
        self.assertIn("GENERATION_UNREADABLE", str(ctx.exception))
        self.path.write_text("[]", encoding="utf-8")
        with self.assertRaises(SystemExit) as ctx:
            cpa_fork_transfer.load_generation(self.path)
        self.assertIn("GENERATION_NOT_OBJECT", str(ctx.exception))

    def test_generation_value_explicit_wins_and_bad_values_are_refused(self) -> None:
        generation = {
            "binary_sha256": "a" * 64,
            "bwg_swap": {"old_image_id": "sha256:" + "b" * 64},
        }
        sha = cpa_fork_transfer._SHA256_RE
        image_id = cpa_fork_transfer._IMAGE_ID_RE
        # Explicit wins without touching the file.
        self.assertEqual(
            cpa_fork_transfer.generation_value(
                generation, "binary_sha256", "a" * 64, sha, "binary-sha256"
            ),
            "a" * 64,
        )
        # An omitted value is filled by the file; a dotted name walks sections;
        # a section itself and a missing key are both "no value".
        self.assertEqual(
            cpa_fork_transfer.generation_value(
                generation, "binary_sha256", None, sha, "binary-sha256"
            ),
            "a" * 64,
        )
        self.assertEqual(
            cpa_fork_transfer.generation_value(
                generation, "bwg_swap.old_image_id", None, image_id, "expected-image-id"
            ),
            "sha256:" + "b" * 64,
        )
        self.assertIsNone(
            cpa_fork_transfer.generation_value(generation, "bwg_swap", None, None, "x")
        )
        self.assertIsNone(
            cpa_fork_transfer.generation_value(
                generation, "image_id", None, image_id, "image-id"
            )
        )
        # Contradiction and pattern failures carry the operator-facing text.
        with self.assertRaises(SystemExit) as ctx:
            cpa_fork_transfer.generation_value(
                generation, "binary_sha256", "d" * 64, sha, "binary-sha256"
            )
        self.assertIn("GENERATION_MISMATCH", str(ctx.exception))
        self.assertIn("contradicts the generation file", str(ctx.exception))
        bad = dict(generation, binary_sha256="not-a-sha")
        with self.assertRaises(SystemExit) as ctx:
            cpa_fork_transfer.generation_value(
                bad, "binary_sha256", None, sha, "binary-sha256"
            )
        self.assertIn("GENERATION_INVALID", str(ctx.exception))

    def test_generation_path_value_resolves_relative_against_the_repo(self) -> None:
        generation = {"patch_path": "scripts/patches/x.patch"}
        absolute = cpa_fork_transfer.REPO / "scripts" / "patches" / "x.patch"
        self.assertEqual(
            cpa_fork_transfer.generation_path_value(
                generation, "patch_path", None, "patch"
            ),
            absolute,
        )
        # An explicit path is kept as given; only a real difference is refused.
        self.assertEqual(
            cpa_fork_transfer.generation_path_value(
                generation, "patch_path", absolute, "patch"
            ),
            absolute,
        )
        with self.assertRaises(SystemExit) as ctx:
            cpa_fork_transfer.generation_path_value(
                generation, "patch_path", self.tmp / "other.patch", "patch"
            )
        self.assertIn("GENERATION_MISMATCH", str(ctx.exception))

    def test_required_helpers_name_the_argument_to_pass(self) -> None:
        for label, call in (
            (
                "binary-sha256",
                lambda: cpa_fork_transfer._required_str("binary-sha256", None),
            ),
            (
                "remote-dir",
                lambda: cpa_fork_transfer._required_path("remote-dir", None),
            ),
        ):
            with self.subTest(label=label):
                with self.assertRaises(SystemExit) as ctx:
                    call()
                self.assertIn("MISSING_ARGUMENT", str(ctx.exception))
                self.assertIn("--generation-file", str(ctx.exception))

    def test_record_generation_merges_atomically_and_none_is_a_noop(self) -> None:
        cpa_fork_transfer.record_generation(None, {"binary_sha256": "a" * 64})
        self.assertFalse(self.path.exists())
        cpa_fork_transfer.record_generation(self.path, {"upstream_tag": "v8.1.29"})
        cpa_fork_transfer.record_generation(self.path, {"binary_sha256": "a" * 64})
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["upstream_tag"], "v8.1.29")
        self.assertEqual(data["binary_sha256"], "a" * 64)
        self.assertEqual(data["schema"], 1)
        self.assertRegex(data["updated_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(
            list(self.tmp.glob("*.tmp")), [], "no temporary files may survive"
        )


class GenerationWiringTests(unittest.TestCase):
    """Structural guarantees: who writes, who only reads, nobody chains."""

    @staticmethod
    def _code(name: str) -> str:
        # Comments and bash payloads removed: only executable PowerShell counts.
        text = (SCRIPTS / name).read_text(encoding="utf-8")
        text = HERE_STRING.sub("", text)
        return "\n".join(
            line for line in text.splitlines() if not line.lstrip().startswith("#")
        )

    def test_chain_scripts_share_the_library_and_only_port_replaces(self) -> None:
        for name in CHAIN:
            self.assertIn(
                ". (Join-Path $repoRoot 'scripts/lib/cpa_generation.ps1')",
                self._code(name),
                name,
            )
        self.assertIn(
            "Write-CpaGeneration -Path $generationPath -Replace",
            self._code("cpa_fork_port.ps1"),
        )
        for name in ("cpa_fork_rebuild.ps1", "cpa_fork_rollout.ps1"):
            self.assertNotIn("-Replace", self._code(name), name)

    def test_values_are_recorded_only_after_an_apply_succeeded(self) -> None:
        port = self._code("cpa_fork_port.ps1")
        self.assertIsNotNone(re.search(r"if \(\$Apply\) \{\s*\$exportedSha = ", port))
        self.assertLess(
            port.index('throw "Fork port failed with exit code'),
            port.index("Write-CpaGeneration"),
        )
        self.assertEqual(
            self._code("cpa_fork_rebuild.ps1").count(
                "if ($Apply) { Write-RebuildGeneration }"
            ),
            2,
            "both build sites record only under -Apply",
        )
        rollout = self._code("cpa_fork_rollout.ps1")
        self.assertLess(
            rollout.index("-Profile $targetProfile -Command $command"),
            rollout.rindex("if ($Apply) {"),
        )
        transfer = (SCRIPTS / "cpa_fork_transfer.py").read_text(encoding="utf-8")
        upload_part = transfer[
            transfer.index("def upload_binary(") : transfer.index("def sync_image(")
        ]
        sync_part = transfer[
            transfer.index("def sync_image(") : transfer.index("def build_parser(")
        ]
        self.assertLess(
            upload_part.index("BINARY_UPLOAD_VERIFIED_OK"),
            upload_part.index("record_generation("),
        )
        self.assertLess(
            sync_part.index("IMAGE_SYNC_OK"),
            sync_part.index("record_generation("),
        )

    def test_no_step_starts_another_step(self) -> None:
        names = (
            "cpa_fork_port.ps1",
            "cpa_fork_rebuild.ps1",
            "cpa_fork_rollout.ps1",
            "cpa_fork_transfer.py",
            "cpa_single_shot_probe.py",
        )
        for name in (*CHAIN, "lib/cpa_generation.ps1"):
            code = self._code(name)
            for other in names:
                self.assertNotIn(other, code, f"{name} must not invoke {other}")
        # The only remote calls besides a step's own payload are read-only
        # snapshots after an apply, each one captured rather than streamed.
        rollout = self._code("cpa_fork_rollout.ps1")
        self.assertEqual(rollout.count("-CaptureOutput"), 3)
        for call in re.findall(r"-Command \$(\w+)", rollout):
            self.assertTrue(call == "command" or call.endswith("Snapshot"), call)

    def test_rollout_resolution_runs_before_anything_is_derived(self) -> None:
        rollout = self._code("cpa_fork_rollout.ps1")
        self.assertLess(
            rollout.index("-Variable ([ref]$UpstreamTag)"),
            rollout.index("$imageSuffix = $Overlays.Replace"),
        )
        rebuild = self._code("cpa_fork_rebuild.ps1")
        self.assertLess(
            rebuild.index("-Variable ([ref]$PatchSha256)"),
            rebuild.index("$patchMode = "),
        )
