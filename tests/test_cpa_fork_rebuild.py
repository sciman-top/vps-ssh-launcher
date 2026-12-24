import io
import os
import shlex
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path


def test_rebuild_payload_passes_git_bash_syntax_check() -> None:
    bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if not bash.is_file():
        raise unittest.SkipTest("Git Bash is unavailable")
    import re

    text = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    payloads = re.findall(r"@'\r?\n(.*?)\r?\n'@", text, flags=re.DOTALL)
    assert len(payloads) == 1, (
        f"expected exactly 1 rebuild bash payload, got {len(payloads)}"
    )
    normalized = payloads[0].replace("\r\n", "\n")
    result = subprocess.run(
        [str(bash), "-l", "-n"],
        input=normalized,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, f"bash -n failed: {result.stderr}"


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
    # One builder wrapper carries the cap; both the test and the compile run go
    # through it, so neither can run with a cap of its own.
    assert source.count("--memory=${BUILD_MEM_CAP}m") == 1
    assert source.count("go_in_builder '") == 2
    assert "--memory=1900m" not in source
    assert "GOMEMLIMIT" not in source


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


def test_dry_run_reports_memory_verdict_without_refusing() -> None:
    """The dry run tells the operator what the apply-time gate would say.

    The 2 GB bwg exposes ~1.3-1.4 GB MemAvailable with its services resident,
    so the 1500 MB floor refuses nearly every rebuild there. Lowering the floor
    was tried on 2026-12-05 and withdrawn: the executor test-package compile
    alone needs more than the host keeps free, and a build squeezed under a
    smaller cap pinned its memcg and thrashed the host. The refusal therefore
    stays and points at the local build site; the dry run only reports.
    """

    source = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    assert "DRY_RUN_MEM site=$SITE" in source
    assert "advisory_only=true" in source
    assert "build locally with -BuildSite local" in source
    assert "LowMemory" not in source
    # One module cache and one build cache on the build root serve both runs.
    mounts = '-v "$BUILD_ROOT/gomodcache":/gomodcache -v "$BUILD_ROOT/gocache":/gocache'
    assert source.count(mounts) == 1
    assert source.count('"${CACHE_MOUNTS[@]}"') == 1


def test_local_build_site_pins_toolchain_by_tag_version() -> None:
    """The local site has no image digest to verify, so it pins the Go version.

    Its pin comes from the -BuildImage tag and is checked against the local
    toolchain with GOTOOLCHAIN=local, so no toolchain download can satisfy it.
    A local build touches no fleet state: it takes no maintenance lock and the
    memcg gate, which only a container can enforce, does not apply to it.
    """

    source = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    assert "[ValidateSet('bwg', 'local')]" in source
    assert "REFUSE -BuildSite local pins the toolchain" in source
    assert "if ($Apply -and $BuildSite -eq 'bwg' -and $BuildImage -notmatch" in source
    assert "$goVersion = $Matches[1]" in source
    assert 'WANT_GO="go version go${GO_VERSION} linux/amd64"' in source
    assert "LOCAL_TOOLCHAIN_MISMATCH" in source
    # The lock and the memcg gate belong to the bwg site alone.
    lock = 'if [ "$SITE" = bwg ]; then\n  exec 9>/run/vps-ssh-launcher-maintenance.lock'
    assert lock in source
    gate = 'if [ "$SITE" = bwg ]; then\n  if [ "$MEM_HOLDS" != yes ]; then'
    assert gate in source
    # The payload's stderr is merged inside WSL: leaving wsl.exe with two
    # streams gives them independent file offsets and a corrupted log.
    assert "exec bash -l '$wslScriptPath' 2>&1" in source
    assert "[IO.File]::WriteAllText($scriptFile, $normalizedCommand" in source


def test_local_toolchain_check_fails_closed_on_real_bash() -> None:
    """Run the actual local toolchain check against canned `go version` output."""

    bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if not bash.is_file():
        raise unittest.SkipTest("Git Bash is unavailable")
    source = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    start = source.index('if [ "$SITE" = local ]; then\n  # No image to pin here')
    block = source[
        start : source.index("else\n  BUILD_IMAGE_ID=$(docker image inspect")
    ]
    prelude = (
        "set -Eeuo pipefail\n"
        "log() { printf '%s\\n' \"$*\"; }\n"
        "SITE=local\nGO_VERSION=1.26.10\n"
        "ldd() { echo 'ldd (fixture GLIBC 2.39) 2.39'; }\n"
    )
    for reported, expected_code, marker in (
        ("go version go1.26.10 linux/amd64", 0, "LOCAL_TOOLCHAIN_OK"),
        ("go version go1.26.9 linux/amd64", 20, "LOCAL_TOOLCHAIN_MISMATCH"),
        ("go version go1.26.10 windows/amd64", 20, "LOCAL_TOOLCHAIN_MISMATCH"),
    ):
        # The block is the then-branch of the site switch; close it before use.
        script = (
            prelude + "go() { printf '%s\\n' '" + reported + "'; }\n" + block + "fi\n"
        )
        result = subprocess.run(
            [bash.as_posix(), "-c", script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert result.returncode == expected_code, (
            reported,
            result.stdout,
            result.stderr,
        )
        assert marker in result.stdout, (reported, result.stdout)


def test_local_site_refuses_digest_pinned_builder_before_any_access(
    tmp_path: Path,
) -> None:
    """A digest names an image; on the local site it would be an unchecked pin."""

    script = Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1"
    result = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-File",
            str(script),
            "-UpstreamTag",
            "v8.1.15",
            "-UpstreamCommit",
            "a" * 40,
            "-PatchPath",
            str(tmp_path / "absent.patch"),
            "-PatchSha256",
            "b" * 64,
            "-Overlays",
            "daily-cap",
            "-StageDir",
            "/var/tmp/cpa-fixture",
            "-BuildSite",
            "local",
            "-BuildImage",
            "golang:1.26.10-bookworm@sha256:" + "c" * 64,
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        check=False,
    )
    assert result.returncode != 0
    assert "REFUSE -BuildSite local pins the toolchain" in result.stderr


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
    # The overlay if/else ends where the build-site switch begins.
    block = source[
        source.index('if [ "$ARTIFACT_MODE" = patch ]; then') : source.index(
            'if [ "$SITE" = local ]; then'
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
        # pwsh renders its own errors in the console code page, which is not
        # UTF-8 on a zh-CN host; an undecodable byte must not lose the stderr.
        encoding="utf-8",
        errors="replace",
        timeout=15,
        check=False,
    )
    assert result.returncode != 0
    assert "Artifact SHA mismatch" in result.stderr


def test_local_site_persists_go_caches_outside_the_disposable_build_root() -> None:
    """Cold-cache rebuilds cost ~2-3 extra minutes per generation (2026-12-16).

    The local build site therefore keeps its Go module/build caches in a
    persistent base (default under the WSL home, override via -CacheDir) while
    bwg keeps its caches on the disposable build root it already cleans.
    """

    source = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    assert "[string]$CacheDir = ''" in source
    assert "REFUSE -CacheDir applies to the local build site" in source
    # The local builder reads the caches from the resolved CACHE_ROOT, and the
    # disposable bwg paths are gone from the local branch.
    assert '"GOMODCACHE=$CACHE_ROOT/gomodcache" "GOCACHE=$CACHE_ROOT/gocache"' in source
    assert '"GOMODCACHE=$BUILD_ROOT/gomodcache"' not in source
    # The resolution block runs before the dry-run exit, so a dry run also
    # validates the override, and overlap with the disposable roots is refused
    # in both directions (cleanup would otherwise delete the caches).
    assert "CACHE_DIR_OVERLAP_REFUSED" in source
    assert 'CACHE_ROOT="${HOME:-/root}/.cache/vps-ssh-launcher/cpa-fork-go"' in source
    # bwg keeps the historical disposable-cache layout untouched.
    mounts = '-v "$BUILD_ROOT/gomodcache":/gomodcache -v "$BUILD_ROOT/gocache":/gocache'
    assert source.count(mounts) == 1


def test_local_cache_root_resolution_replays_on_real_bash(tmp_path: Path) -> None:
    """Replay the cache-base resolution: default, override, and overlap refusals."""
    bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if not bash.is_file():
        raise unittest.SkipTest("Git Bash is unavailable")
    source = (Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1").read_text(
        encoding="utf-8"
    )
    block = source[source.index('CACHE_ROOT=""') : source.index("HOST_AVAIL_KB=$(awk")]
    prelude = (
        "set -Eeuo pipefail\n"
        "log() { printf '%s\\n' \"$*\"; }\n"
        # Git Bash cannot apply -m 700 to NTFS paths; the WSL payload keeps the
        # real mode, this replay only exercises path resolution and refusals.
        "mkdir() { local args=(); while [ $# -gt 0 ]; do "
        'case "$1" in -m) shift 2;; *) args+=("$1"); shift;; esac; done; '
        'command mkdir -p "${args[@]}"; }\n'
        "SITE=local\n"
        f"HOME={tmp_path.as_posix()}\n"
        "BUILD_ROOT=/var/tmp/cpa-fork-build-vX\n"
        "STAGE=/var/tmp/cpa-stage-vX\n"
    )

    # Default: falls back to the home cache base and creates private dirs.
    script = prelude + block.replace("'__CACHEDIR__'", "''")
    result = subprocess.run(
        [bash.as_posix(), "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "LOCAL_CACHE_ROOT_OK" in result.stdout
    base = tmp_path / ".cache/vps-ssh-launcher/cpa-fork-go"
    assert (base / "gomodcache").is_dir()
    assert (base / "gocache").is_dir()

    # Override: an explicit home-relative path is honored.
    script = prelude + block.replace(
        "'__CACHEDIR__'", f"'{tmp_path.as_posix()}/go-cache-override'"
    )
    result = subprocess.run(
        [bash.as_posix(), "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert (tmp_path / "go-cache-override/gomodcache").is_dir()

    # Refusals: the cache base must not overlap the disposable roots in
    # either direction.
    for override, build_root, stage, marker in (
        (
            "/var/tmp/cpa-fork-build-vX/cache",
            "/var/tmp/cpa-fork-build-vX",
            "/var/tmp/cpa-stage-vX",
            "inside_disposable_root",
        ),
        (
            "/var/tmp/cpa-fork-build-vX",
            "/var/tmp/cpa-fork-build-vX",
            "/var/tmp/cpa-stage-vX",
            "inside_disposable_root",
        ),
        (
            "/var/tmp",
            "/var/tmp/cpa-fork-build-vX",
            "/var/tmp/cpa-stage-vX",
            "wraps_build_root",
        ),
        (
            "/var/tmp/prefix-x",
            "/var/tmp/cpa-fork-build-vX",
            "/var/tmp/prefix-x/stage",
            "wraps_stage",
        ),
    ):
        script = prelude.replace("/var/tmp/cpa-fork-build-vX", build_root)
        script = script.replace("/var/tmp/cpa-stage-vX", stage)
        script += block.replace("'__CACHEDIR__'", f"'{override}'")
        result = subprocess.run(
            [bash.as_posix(), "-c", script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert result.returncode == 20, (override, result.stdout, result.stderr)
        assert marker in result.stdout, (override, result.stdout)


def test_local_fast_path_switches_are_guarded_and_fail_closed(tmp_path: Path) -> None:
    """-UpstreamRepo and -SkipOverlayTests apply only to local builds and
    -SkipOverlayTests refuses unless the generation file proves a matching port.
    """
    script = Path(__file__).parents[1] / "scripts/cpa_fork_rebuild.ps1"
    source = script.read_text(encoding="utf-8")
    assert "SOURCE_TARBALL_LOCAL_ARCHIVE" in source
    assert "OVERLAY_TESTS_SKIPPED verified_by_matching_port_generation=true" in source

    # 1. -UpstreamRepo on bwg site must refuse.
    res_repo = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-File",
            str(script),
            "-UpstreamTag",
            "v9.9.9",
            "-UpstreamCommit",
            "a" * 40,
            "-PatchPath",
            str(tmp_path / "absent.patch"),
            "-PatchSha256",
            "b" * 64,
            "-Overlays",
            "daily-cap",
            "-StageDir",
            "/var/tmp/cpa-fixture",
            "-BuildSite",
            "bwg",
            "-GenerationFile",
            str(tmp_path / "missing-gen.json"),
            "-UpstreamRepo",
            "/var/tmp/upstream-repo",
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        check=False,
    )
    assert res_repo.returncode != 0
    assert (
        "REFUSE -UpstreamRepo applies to the local build site only." in res_repo.stderr
    )

    # 2. -SkipOverlayTests without a matching port generation file must refuse.
    res_skip = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-File",
            str(script),
            "-UpstreamTag",
            "v9.9.9",
            "-UpstreamCommit",
            "a" * 40,
            "-PatchPath",
            str(tmp_path / "absent.patch"),
            "-PatchSha256",
            "b" * 64,
            "-Overlays",
            "daily-cap",
            "-StageDir",
            "/var/tmp/cpa-fixture",
            "-BuildSite",
            "local",
            "-GenerationFile",
            str(tmp_path / "missing-gen.json"),
            "-SkipOverlayTests",
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        check=False,
    )
    assert res_skip.returncode != 0
    assert (
        "REFUSE -SkipOverlayTests requires a matching port receipt" in res_skip.stderr
    )
