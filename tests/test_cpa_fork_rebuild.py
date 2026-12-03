import io
import os
import shlex
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path


def test_production_build_image_requires_a_digest_pin() -> None:
    source = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    assert "-Apply requires -BuildImage" in source
    assert r"^golang:[0-9]+\.[0-9]+\.[0-9]+-bookworm@sha256:[0-9a-f]{64}$" in source
    assert '"BUILD_IMAGE_ID=$BUILD_IMAGE_ID image=$BUILD_IMAGE"' in source
    assert '"BUILD_IMAGE_DIGEST_VERIFIED $EXPECTED_PLATFORM_DIGEST"' in source
    assert "BUILD_IMAGE_DIGEST_MISMATCH" in source
    assert 'BUILD_IMAGE_REPO_DIGEST" = "golang@$EXPECTED_PLATFORM_DIGEST"' in source


def test_builder_digest_selector_matches_the_exact_pinned_repo_digest() -> None:
    source = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    assert '"$BUILD_IMAGE_REPO_DIGEST" = "golang@$EXPECTED_PLATFORM_DIGEST"' in source
    assert 'done <<<"$BUILD_PLATFORM_DIGESTS"' in source


def test_builder_digest_check_rejects_missing_expected_digest() -> None:
    source = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    assert '[ "$BUILD_DIGEST_MATCHED" != 1 ]' in source
    assert "BUILD_IMAGE_DIGEST_MISMATCH" in source
    assert "BUILD_IMAGE_DIGEST_UNREADABLE" in source
    assert "BUILD_IMAGE_DIGEST_INVALID" in source
    assert "| sort -u" in source


def test_builder_digest_selector_checks_failure_by_one_or_zero_status() -> None:
    source = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    assert 'if [ "$BUILD_DIGEST_MATCHED" != 1 ]; then' in source
    assert '"$BUILD_DIGEST_MATCHED" -ne 1' not in source


def test_builder_memory_is_sized_from_host_availability() -> None:
    """The build container must never carry a fixed cap above host supply.

    A fixed --memory=1900m on the 2 GB bwg host let a compile phase trigger a
    kernel global OOM (2026-11-22) whose victim could have been any host
    process. The cap must come from MemAvailable minus a host headroom, be
    clamped to the historical maximum, and refuse a build below the floor.
    """

    source = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    assert "HOST_AVAIL_KB=$(awk '/^MemAvailable:/{print $2}' /proc/meminfo)" in source
    assert "BUILD_MEM_FLOOR_MB=1500" in source
    assert "BUILD_MEM_HEADROOM_MB=256" in source
    assert "BUILD_MEM_REFUSED" in source
    assert "BUILD_MEM_CAP_OK" in source
    assert source.count("--memory=${BUILD_MEM_CAP}m") == 2
    assert "--memory=1900m" not in source


def test_builder_memory_floor_refuses_oversubscribed_host_on_real_bash() -> None:
    """Replay the sizing arithmetic for the observed 2 GB host steady state."""

    bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if not bash.is_file():
        raise unittest.SkipTest("Git Bash is unavailable")
    template = (
        "HOST_AVAIL_MB={avail}\n"
        "BUILD_MEM_FLOOR_MB=1500\n"
        "BUILD_MEM_HEADROOM_MB=256\n"
        "BUILD_MEM_CAP=$((HOST_AVAIL_MB - BUILD_MEM_HEADROOM_MB))\n"
        'if [ "$BUILD_MEM_CAP" -gt 1900 ]; then BUILD_MEM_CAP=1900; fi\n'
        'if [ "$BUILD_MEM_CAP" -lt "$BUILD_MEM_FLOOR_MB" ]; then echo refuse; '
        'else echo "cap=$BUILD_MEM_CAP"; fi\n'
    )
    for avail, expected in (
        (1419, "refuse"),  # 2026-11-22 steady state: global OOM territory
        (1756, "cap=1500"),  # just enough: clamped from 1500 up to the floor
        (2156, "cap=1900"),  # headroom-rich host: clamped at historical max
    ):
        result = subprocess.run(
            [bash.as_posix(), "-c", template.format(avail=avail)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == expected


def test_builder_digest_selector_rejects_mismatch_on_real_bash() -> None:
    """Prove the exact selector does not pass merely because a command failed."""
    bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if not bash.is_file():
        raise unittest.SkipTest("Git Bash is unavailable")
    script = (
        'BUILD_PLATFORM_DIGESTS="golang@sha256:'
        + "b" * 64
        + '"\n'
        + "EXPECTED_PLATFORM_DIGEST=sha256:"
        + "a" * 64
        + "\n"
        + "MATCHED=0\n"
        + "while IFS= read -r REPO_DIGEST; do\n"
        + '  if [ "$REPO_DIGEST" = "golang@$EXPECTED_PLATFORM_DIGEST" ]; then MATCHED=1; break; fi\n'
        + 'done <<<"$BUILD_PLATFORM_DIGESTS"\n'
        + 'if [ "$MATCHED" -ne 1 ]; then printf reject; fi\n'
    )
    result = subprocess.run(
        [bash.as_posix(), "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "reject"


def _run_overlay_fixture(
    tmp_path: Path, mode: str, artifact: Path
) -> subprocess.CompletedProcess[str]:
    """Exercise the actual production apply block without SSH/Docker."""
    bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if not bash.is_file():
        raise unittest.SkipTest("Git Bash is unavailable")
    source = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    block = source[
        source.index('if [ "$ARTIFACT_MODE" = patch ]; then') : source.index(
            "BUILD_IMAGE_ID="
        )
    ]
    block = block.replace(
        "python3 - ", shlex.quote(sys.executable.replace("\\", "/")) + " - "
    )
    env = os.environ.copy()
    env.update(
        ARTIFACT_MODE=mode,
        ARTIFACT=artifact.as_posix(),
        SRC=tmp_path.as_posix(),
        TRANSLATOR="internal/translator/gemini/openai/responses/example.go",
        PRISTINE_TRANSLATOR_SHA="pristine",
    )
    return subprocess.run(
        [
            str(bash),
            "-c",
            "set -Eeuo pipefail\nlog() { printf '%s\\n' \"$*\"; }\n" + block,
        ],
        env=env,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )


def test_patch_mode_dry_run_applies_clean_patch_and_refuses_stale_patch(
    tmp_path: Path,
) -> None:
    target = tmp_path / "example.txt"
    target.write_text("old\n", encoding="utf-8")
    patch = tmp_path / "overlay.patch"
    patch.write_text(
        "diff --git a/example.txt b/example.txt\n--- a/example.txt\n+++ b/example.txt\n@@ -1 +1 @@\n-old\n+new\n",
        encoding="utf-8",
    )
    result = _run_overlay_fixture(tmp_path, "patch", patch)
    assert result.returncode == 0, result.stderr
    assert target.read_text(encoding="utf-8") == "new\n"
    stale = _run_overlay_fixture(tmp_path, "patch", patch)
    assert stale.returncode != 0
    assert target.read_text(encoding="utf-8") == "new\n"


def test_legacy_port_refuses_symlink_and_parent_escape_before_extraction(
    tmp_path: Path,
) -> None:
    for name, symlink in [
        ("../escape.txt", False),
        ("internal/translator/gemini/openai/responses/link", True),
    ]:
        artifact = tmp_path / "port.tar.gz"
        with tarfile.open(artifact, "w:gz") as archive:
            member = tarfile.TarInfo(name)
            if symlink:
                member.type = tarfile.SYMTYPE
                member.linkname = "/tmp"
                archive.addfile(member)
            else:
                member.size = 4
                archive.addfile(member, io.BytesIO(b"evil"))
        result = _run_overlay_fixture(tmp_path, "port", artifact)
        assert result.returncode != 0, result.stdout
        assert "PORT_UNSAFE_ENTRY" in result.stderr
    assert not (tmp_path / "internal").exists()


def test_legacy_port_accepts_translator_only_archive(tmp_path: Path) -> None:
    artifact = tmp_path / "port.tar.gz"
    relative = "internal/translator/gemini/openai/responses/example.go"
    with tarfile.open(artifact, "w:gz") as archive:
        member = tarfile.TarInfo(relative)
        member.size = 7
        archive.addfile(member, io.BytesIO(b"patched"))
    result = _run_overlay_fixture(tmp_path, "port", artifact)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / relative).read_bytes() == b"patched"


def test_rebuild_rejects_artifact_hash_before_remote_access(tmp_path: Path) -> None:
    artifact = tmp_path / "overlay.patch"
    artifact.write_text("untrusted", encoding="utf-8")
    script = Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1"
    result = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-File",
            str(script),
            "-UpstreamTag",
            "v8.1.13",
            "-UpstreamCommit",
            "a" * 40,
            "-PatchPath",
            str(artifact),
            "-PatchSha256",
            "b" * 64,
            "-Overlays",
            "daily-cap",
            "-StageDir",
            "/var/tmp/cpa-fixture",
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode != 0
    assert "Artifact SHA mismatch" in result.stderr
