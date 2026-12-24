#requires -Version 7
# Rebuild the bwg CPA runtime binary from a pinned upstream tag with the local
# reviewed patch applied (or the legacy Gemini translator port).
#
# Why this exists: production runs a derived image whose single difference from
# the official one is this binary (docs/runbooks/cpa-fork-image-derivation-rfc.md).
# Every upstream release therefore needs the binary rebuilt before the image tag
# may move -- otherwise the fork keeps serving old code under a new version
# string. This script takes the target tag as a parameter and proves every input
# by hash before any compiler runs:
#   - the commit is what the public tag says it is (GitHub ref API);
#   - the tarball is the archive of that exact commit;
#   - the source root is the expected v8 module;
#   - the patch still applies to a pristine checkout of the new tag -- a moved
#     function or a renamed field fails here, not inside a production switch.
# Nothing in production is touched: only files under the build stage.
#
# Build sites:
#   bwg    (default) isolated docker build on the host, builder image pinned by
#          digest, memory gate enforced by the container's own memcg.
#   local  the same payload in the local WSL distro, toolchain pinned by the Go
#          version of the -BuildImage tag. The 2 GB host cannot hold the
#          executor test-package compile in its service steady state: on
#          2026-12-05 a single compile at ~1.07 GB RSS pinned the builder memcg
#          at both cap sizes the host allows and thrashed the host, so a local
#          build is the sanctioned path there. The binary then carries the
#          distro's glibc baseline, which the bwg image step checks (GLIBC <=
#          2.36 plus a bookworm smoke run) before anything is switched.
param(
  # Both may come from the generation file instead of the command line.
  [ValidatePattern("^v[0-9]+\.[0-9]+\.[0-9]+$")]
  [string]$UpstreamTag = '',
  [ValidatePattern("^[0-9a-f]{40}$")]
  [string]$UpstreamCommit = '',
  [ValidatePattern("^[0-9a-f]{64}$")]
  [string]$PortSha256,
  [string]$PatchPath,
  [ValidatePattern("^[0-9a-f]{64}$")]
  [string]$PatchSha256,
  [ValidatePattern("^[a-z0-9]+(?:[+-][a-z0-9]+)*$")]
  [string]$Overlays = 'gemini-raw',
  [Parameter(Mandatory = $true)]
  # One path grammar for every chain script (2026-12-17): a segment may carry
  # dots inside a name such as v8.1.29, but may not be "." or ".." itself.
  [ValidatePattern("^/(?:root|var/tmp)/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*(?:/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)*$")]
  [string]$StageDir,
  # Local site only: persistent Go module/build cache base. Rebuilding every
  # generation from a cold cache re-downloads the module graph and recompiles
  # the world (~2-3 of the ~5 local build minutes, 2026-12-16); a persistent
  # cache under the WSL home keeps that warm across generations. bwg keeps its
  # caches on the disposable build root and rejects this switch.
  [ValidatePattern("^/(?:root|var/tmp|home)/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*(?:/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)*$")]
  [string]$CacheDir = '',
  # A tag alone may be repointed. A production apply on bwg must supply the
  # exact digest (tag@sha256:...); the dry-run may use this reviewed tag only
  # after reporting the local image ID so the operator can pin it.
  [string]$BuildImage = 'golang:1.26.10-bookworm',
  [ValidateSet('bwg', 'local')]
  [string]$BuildSite = 'bwg',
  # local only: an empty value targets the default WSL distro.
  [string]$WslDistro = '',
  # local only: Windows directory that receives the built binary and its
  # build-manifest.json, so the upload step reads them without a manual copy
  # out of WSL (2026-12-16). Must stay outside the repository: build products
  # belong to the private workdir, not the tree.
  [string]$OutDir = '',
  # Generation file read for omitted values and written after a successful
  # -Apply (default outputs/cpa-generation-<tag>.json, rules in
  # scripts/lib/cpa_generation.ps1).
  [string]$GenerationFile = '',
  # Local site only: optional WSL path to an existing upstream git checkout.
  # When given, the source archive is exported locally via `git archive` and
  # tag/commit verification runs against that repo instead of hitting GitHub.
  [ValidatePattern("^/[A-Za-z0-9._/-]+$")]
  [string]$UpstreamRepo = '',
  # Local site only: skip the repeated go vet/test pass when the generation
  # file proves cpa_fork_port.ps1 already passed full gates on the exact same
  # upstream_tag, upstream_commit, patch_sha256, and overlays.
  [switch]$SkipOverlayTests,
  [switch]$Apply
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $repoRoot 'scripts/lib/project_environment.ps1')
. (Join-Path $repoRoot 'scripts/lib/cpa_generation.ps1')

# Generation file: a value passed on the command line wins, one that
# contradicts the file is refused, a value taken from the file is held to the
# parameter's own pattern. "Passed" means bound by the caller, not "non-empty":
# -Overlays defaults to the gemini-raw sentinel, and reading that default as
# the operator's statement would refuse every omitted value. Resolved before
# anything is derived from the tag or the overlay identity.
$bound = $PSBoundParameters
$generation = $null
$generationPath = ''
$boundGenerationFile = Get-CpaBoundValue -Bound $bound -Name GenerationFile
if (-not [string]::IsNullOrWhiteSpace($boundGenerationFile) -or [regex]::IsMatch($UpstreamTag, '^v[0-9]+\.[0-9]+\.[0-9]+$')) {
  $generationPath = Get-CpaGenerationPath -RepoRoot $repoRoot -Explicit $boundGenerationFile -UpstreamTag $UpstreamTag
  $generation = Read-CpaGeneration -Path $generationPath
}
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$UpstreamTag) -ParamName UpstreamTag -Name 'upstream_tag' -Pattern '^v[0-9]+\.[0-9]+\.[0-9]+$'
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$UpstreamCommit) -ParamName UpstreamCommit -Name 'upstream_commit' -Pattern '^[0-9a-f]{40}$'
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$PatchSha256) -ParamName PatchSha256 -Name 'patch_sha256' -Pattern '^[0-9a-f]{64}$'
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$Overlays) -ParamName Overlays -Name 'overlays' -Pattern '^[a-z0-9]+(?:[+-][a-z0-9]+)*$'
$filePatch = Get-CpaGenerationField -Generation $generation -Name 'patch_path'
if ($null -ne $filePatch) {
  # port records a repo-relative path; compare resolved full paths so an
  # explicit absolute -PatchPath is not mistaken for a contradiction.
  $filePatchFull = [IO.Path]::GetFullPath($(if ([IO.Path]::IsPathRooted($filePatch)) { $filePatch } else { Join-Path $repoRoot $filePatch }))
  if ([string]::IsNullOrWhiteSpace($PatchPath)) {
    $PatchPath = $filePatchFull
  } elseif ([IO.Path]::GetFullPath($PatchPath) -ne $filePatchFull) {
    throw "REFUSE -PatchPath '$PatchPath' contradicts the generation file, which has patch_path='$filePatch'."
  }
}
if ([string]::IsNullOrWhiteSpace($UpstreamTag) -or [string]::IsNullOrWhiteSpace($UpstreamCommit)) {
  throw 'REFUSE -UpstreamTag and -UpstreamCommit are required, on the command line or in the generation file.'
}

# -OutDir: a Windows path the local site copies the product to. It is
# validated here so the dry-run refuses it too.
$outDirFull = ''
$outDirWsl = ''
$repoWsl = ''
if (-not [string]::IsNullOrWhiteSpace($OutDir)) {
  if ($BuildSite -ne 'local') {
    throw 'REFUSE -OutDir applies to the local build site; the bwg site keeps its product on the host.'
  }
  $outDirFull = [IO.Path]::GetFullPath($OutDir)
  $repoFull = [IO.Path]::GetFullPath($repoRoot)
  if ($outDirFull.Equals($repoFull, [StringComparison]::OrdinalIgnoreCase) -or $outDirFull.StartsWith($repoFull + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
    throw "REFUSE -OutDir must stay outside the repository: $outDirFull"
  }
  $global:LASTEXITCODE = 0
  $outDirWsl = (& wsl.exe -- wslpath -a ($outDirFull -replace '\\', '/')).Trim()
  if ($LASTEXITCODE -ne 0 -or $outDirWsl -notmatch '^/') {
    throw "WSL path conversion failed for $outDirFull (is a WSL distro installed?)."
  }
  $global:LASTEXITCODE = 0
  $repoWsl = (& wsl.exe -- wslpath -a ($repoFull -replace '\\', '/')).Trim()
  if ($LASTEXITCODE -ne 0 -or $repoWsl -notmatch '^/') {
    throw "WSL path conversion failed for the repository root $repoFull."
  }
}
if ($Apply -and $BuildSite -eq 'bwg' -and $BuildImage -notmatch '^golang:[0-9]+\.[0-9]+\.[0-9]+-bookworm@sha256:[0-9a-f]{64}$') {
  throw 'REFUSE -Apply requires -BuildImage golang:<version>-bookworm@sha256:<digest>.'
}
if ($BuildImage -notmatch '^golang:([0-9]+\.[0-9]+\.[0-9]+)-bookworm(?:@sha256:[0-9a-f]{64})?$') {
  throw 'REFUSE -BuildImage must be a versioned golang bookworm tag, optionally pinned by sha256 digest.'
}
# A digest names an image; the local site has no image, so its pin is the tag's
# Go version. Accepting a digest there would claim a pin that is never checked.
if ($BuildSite -eq 'local' -and $BuildImage -match '@sha256:') {
  throw 'REFUSE -BuildSite local pins the toolchain by the Go version of -BuildImage; pass golang:<version>-bookworm without a digest.'
}
if ($CacheDir -and $BuildSite -ne 'local') {
  throw 'REFUSE -CacheDir applies to the local build site; bwg keeps its caches on the disposable build root.'
}
if ($UpstreamRepo -and $BuildSite -ne 'local') {
  throw 'REFUSE -UpstreamRepo applies to the local build site only.'
}
if ($SkipOverlayTests) {
  if ($BuildSite -ne 'local') {
    throw 'REFUSE -SkipOverlayTests applies to the local build site only.'
  }
  $portTime = Get-CpaGenerationField -Generation $generation -Name 'port.ported_at'
  $genTag = Get-CpaGenerationField -Generation $generation -Name 'upstream_tag'
  $genCommit = Get-CpaGenerationField -Generation $generation -Name 'upstream_commit'
  $genPatchSha = Get-CpaGenerationField -Generation $generation -Name 'patch_sha256'
  $genOverlays = Get-CpaGenerationField -Generation $generation -Name 'overlays'
  if (
    [string]::IsNullOrWhiteSpace($portTime) -or
    $genTag -cne $UpstreamTag -or
    $genCommit -cne $UpstreamCommit -or
    $genPatchSha -cne $PatchSha256 -or
    $genOverlays -cne $Overlays
  ) {
    throw 'REFUSE -SkipOverlayTests requires a matching port receipt in the generation file (same upstream_tag, upstream_commit, patch_sha256, and overlays).'
  }
}
$goVersion = $Matches[1]
# Validate the local artifact before any remote access. Exact input identity is
# shared by dry-run and apply; no patch is inferred from a directory name.
$patchMode = -not [string]::IsNullOrWhiteSpace($PatchPath)
if ($patchMode) {
  if ([string]::IsNullOrWhiteSpace($PatchSha256) -or $PortSha256) {
    throw 'Patch mode requires -PatchSha256 and forbids -PortSha256.'
  }
  if ($Overlays -eq 'gemini-raw') { throw 'Patch mode requires an explicit -Overlays identity.' }
  $artifactPath = (Resolve-Path -LiteralPath $PatchPath).Path
  $artifactSha = $PatchSha256
  $artifactMode = 'patch'
} else {
  if (-not $PortSha256 -or $PatchSha256 -or $Overlays -ne 'gemini-raw') {
    throw 'Legacy port mode requires -PortSha256 and the gemini-raw overlay.'
  }
  $artifactPath = Join-Path $repoRoot ("outputs/cpa-gemini-raw-" + $UpstreamTag + ".tar.gz")
  $artifactSha = $PortSha256
  $artifactMode = 'port'
}
if (-not (Test-Path -LiteralPath $artifactPath -PathType Leaf)) { throw "Missing artifact: $artifactPath" }
$artifactBytes = [IO.File]::ReadAllBytes($artifactPath)
$actualSha = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($artifactBytes)).ToLowerInvariant()
if ($actualSha -cne $artifactSha) { throw "Artifact SHA mismatch: got=$actualSha want=$artifactSha" }
$artifactB64 = [Convert]::ToBase64String($artifactBytes)
$python = Resolve-ProjectPython -ProjectRoot $repoRoot
$config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot
$mode = if ($Apply) { 'apply' } else { 'dry-run' }
$command = @'
set -Eeuo pipefail
umask 077
MODE='__MODE__'
SITE='__SITE__'
VERSION_TAG='__TAG__'
UPSTREAM_COMMIT='__COMMIT__'
ARTIFACT_SHA='__ARTIFACTSHA__'
ARTIFACT_MODE='__ARTIFACTMODE__'
OVERLAYS='__OVERLAYS__'
BUILD_IMAGE='__BUILDIMAGE__'
GO_VERSION='__GOVERSION__'
STAGE='__STAGE__'
# Build on local disk, not on /root: this host runs overlayfs and a bind
# mount of a directory under / just made a full compile fail with
# "open internal/...: no such file or directory" while the same command in
# the same directory succeeded run by run (2026-11-16). A build directory
# that must disappear on success is also the right place for /tmp.
BUILD_ROOT=/var/tmp/cpa-fork-build-${VERSION_TAG}
BUILD_TAG=${VERSION_TAG#v}-${OVERLAYS//+/-}
SRC="$BUILD_ROOT/src"
TARBALL="$BUILD_ROOT/CLIProxyAPI-$VERSION_TAG.tar.gz"
TRANSLATOR=internal/translator/gemini/openai/responses/gemini_openai-responses_response.go
OUT="$STAGE/CLIProxyAPI-$BUILD_TAG"
OUTDIR='__OUTDIR__'
REPO_WSL='__REPO_WSL__'
UPSTREAM_REPO='__UPSTREAM_REPO__'
SKIP_OVERLAY_TESTS='__SKIP_TESTS__'

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
if [ "$SITE" = bwg ]; then
  exec 9>/run/vps-ssh-launcher-maintenance.lock
  flock -w 60 -x 9 || { echo 'LOCK_BUSY'; exit 75; }
fi

# Refuse symlinked/overlapping workspaces before resetting a disposable tree.
mkdir -m 700 -p "$STAGE"
[ "$(realpath -e "$STAGE")" = "$STAGE" ] || { log STAGE_SYMLINK_REFUSED; exit 20; }
if [[ "$STAGE/" == "$BUILD_ROOT/"* || "$BUILD_ROOT/" == "$STAGE/"* ]]; then
  log STAGE_OVERLAP_REFUSED; exit 20
fi
mkdir -m 700 -p "$BUILD_ROOT"
[ "$(realpath -e "$BUILD_ROOT")" = "$BUILD_ROOT" ] || { log BUILD_ROOT_SYMLINK_REFUSED; exit 20; }
# -OutDir is validated in the dry-run too: outside the repository, and not
# the stage itself (the product would be copied onto its own file).
if [ -n "$OUTDIR" ]; then
  [ "$SITE" = local ] || { log OUTDIR_LOCAL_SITE_ONLY; exit 20; }
  case "$OUTDIR" in "$REPO_WSL"|"$REPO_WSL"/*) log OUTDIR_INSIDE_REPO_REFUSED; exit 20 ;; esac
  case "$OUTDIR" in "$STAGE"|"$STAGE"/*) log OUTDIR_INSIDE_STAGE_REFUSED; exit 20 ;; esac
  log "OUTDIR_OK $OUTDIR"
fi
ARTIFACT="$STAGE/overlay-input"
printf '%s' '__ARTIFACT_B64__' | base64 -d >"$ARTIFACT"
GOT_ARTIFACT=$(sha256sum "$ARTIFACT" | cut -d' ' -f1)
[ "$GOT_ARTIFACT" = "$ARTIFACT_SHA" ] || { log "ARTIFACT_SHA_MISMATCH got=$GOT_ARTIFACT"; exit 20; }
log "ARTIFACT_OK mode=$ARTIFACT_MODE sha=$GOT_ARTIFACT"

# A tag is a claim; the archive name carries the commit and is what gets hashed.
TREE="CLIProxyAPI-$UPSTREAM_COMMIT"
if [ -n "$UPSTREAM_REPO" ]; then
  [ -d "$UPSTREAM_REPO/.git" ] || { log "UPSTREAM_REPO_NOT_GIT repo=$UPSTREAM_REPO"; exit 20; }
  TAG_COMMIT=$(git -C "$UPSTREAM_REPO" rev-parse --verify "${VERSION_TAG}^{commit}" 2>/dev/null || true)
  [ "$TAG_COMMIT" = "$UPSTREAM_COMMIT" ] || {
    log "TAG_COMMIT_MISMATCH tag=$VERSION_TAG got=$TAG_COMMIT want=$UPSTREAM_COMMIT"; exit 20;
  }
  log "TAG_COMMIT_OK $VERSION_TAG $UPSTREAM_COMMIT source=local_repo"
  if [ ! -s "$TARBALL" ]; then
    git -C "$UPSTREAM_REPO" -c core.autocrlf=false archive --format=tar.gz --prefix="$TREE/" "$UPSTREAM_COMMIT" > "$TARBALL.tmp" || {
      rm -f "$TARBALL.tmp"; log "LOCAL_ARCHIVE_FAILED"; exit 20;
    }
    mv "$TARBALL.tmp" "$TARBALL"
    log "SOURCE_TARBALL_LOCAL_ARCHIVE repo=$UPSTREAM_REPO"
  fi
else
  TAG_COMMIT=$(curl --fail --silent --show-error --location --max-time 30 \
    "https://api.github.com/repos/router-for-me/CLIProxyAPI/git/ref/tags/$VERSION_TAG" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["object"]["sha"])')
  [ "$TAG_COMMIT" = "$UPSTREAM_COMMIT" ] || {
    log "TAG_COMMIT_MISMATCH tag=$VERSION_TAG got=$TAG_COMMIT want=$UPSTREAM_COMMIT"; exit 20;
  }
  log "TAG_COMMIT_OK $VERSION_TAG $UPSTREAM_COMMIT"

  if [ ! -s "$TARBALL" ]; then
    curl --fail --silent --show-error --location --max-time 240 \
      --output "$TARBALL.tmp" \
      "https://github.com/router-for-me/CLIProxyAPI/archive/$UPSTREAM_COMMIT.tar.gz" || {
        rm -f "$TARBALL.tmp"; log "SOURCE_DOWNLOAD_FAILED"; exit 20;
    }
    mv "$TARBALL.tmp" "$TARBALL"
  fi
fi
TARBALL_SHA=$(sha256sum "$TARBALL" | cut -d' ' -f1)
log "SOURCE_TARBALL_SHA=$TARBALL_SHA tree=$TREE"

# The archive must be the upstream CLIProxyAPI v8 tree, not some other repo.
MODULE=$(tar -xzf "$TARBALL" -O "$TREE/go.mod" | head -1 | tr -d '\r'; true)
[ "$MODULE" = 'module github.com/router-for-me/CLIProxyAPI/v8' ] || {
  log "SOURCEROOT_NOT_CLIPROXY_V8 module=$MODULE"; exit 20;
}
[ ! -L "$SRC" ] || { log SOURCE_SYMLINK_REFUSED; exit 20; }
rm -rf -- "$SRC"
mkdir -m 700 "$SRC"
tar -xzf "$TARBALL" -C "$SRC" --strip-components=1

PRISTINE_TRANSLATOR_SHA=$(sha256sum "$SRC/$TRANSLATOR" | cut -d' ' -f1)
GOMOD_SHA=$(sha256sum "$SRC/go.mod" | cut -d' ' -f1)
log "PRISTINE_TRANSLATOR_SHA=$PRISTINE_TRANSLATOR_SHA"
log "GOMOD_SHA=$GOMOD_SHA"

# Both modes apply onto the disposable pristine source during dry-run too.
# git apply refuses path traversal by default; do not use --unsafe-paths.
if [ "$ARTIFACT_MODE" = patch ]; then
  git -C "$SRC" apply --check "$ARTIFACT"
  git -C "$SRC" apply "$ARTIFACT"
  log PATCH_APPLIED_OK
else
  # Check archive paths and entry types BEFORE extraction. A symlink in a port
  # must never redirect extraction out of the source tree.
  python3 - "$ARTIFACT" "$SRC" <<'PYPORT'
import pathlib, sys, tarfile
prefix = "internal/translator/gemini/openai/responses"
with tarfile.open(sys.argv[1], "r:gz") as archive:
    members = archive.getmembers()
    files = 0
    for member in members:
        path = pathlib.PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts or not (member.isdir() or member.isfile()):
            raise SystemExit("PORT_UNSAFE_ENTRY")
        name = str(path)
        if member.isfile():
            if not name.startswith(prefix + "/"):
                raise SystemExit("PORT_PATH_ESCAPE")
            files += 1
        elif name != "." and name != prefix and not prefix.startswith(name + "/") and not name.startswith(prefix + "/"):
            raise SystemExit("PORT_PATH_ESCAPE")
    if not files:
        raise SystemExit("PORT_EMPTY")
    archive.extractall(sys.argv[2], members=members, filter="data")
PYPORT
  PATCHED_TRANSLATOR_SHA=$(sha256sum "$SRC/$TRANSLATOR" | cut -d' ' -f1)
  [ "$PATCHED_TRANSLATOR_SHA" != "$PRISTINE_TRANSLATOR_SHA" ] || { log "PORT_NO_EFFECT"; exit 20; }
  log "PATCHED_TRANSLATOR_SHA=$PATCHED_TRANSLATOR_SHA"
fi

if [ "$SITE" = local ]; then
  # No image to pin here: the pin is the tag's Go version, read from the local
  # toolchain with GOTOOLCHAIN=local so no toolchain download can satisfy it.
  command -v go >/dev/null 2>&1 || { PATH="/usr/local/go/bin:$PATH"; export PATH; }
  WANT_GO="go version go${GO_VERSION} linux/amd64"
  GOT_GO=$(GOTOOLCHAIN=local go version 2>/dev/null || true)
  [ "$GOT_GO" = "$WANT_GO" ] || { log "LOCAL_TOOLCHAIN_MISMATCH got='${GOT_GO:-none}' want='$WANT_GO'"; exit 20; }
  BUILD_IMAGE_ID="local-toolchain:go${GO_VERSION}"
  BUILDER_REFERENCE="local-wsl go${GO_VERSION} linux/amd64"
  BUILDER_GLIBC=$(ldd --version 2>/dev/null | head -1 || true)
  log "LOCAL_TOOLCHAIN_OK $GOT_GO glibc='$BUILDER_GLIBC'"
else
  BUILD_IMAGE_ID=$(docker image inspect --format '{{.Id}}' "$BUILD_IMAGE" 2>/dev/null) || {
    log "BUILD_IMAGE_MISSING $BUILD_IMAGE"; exit 20;
  }
  log "BUILD_IMAGE_ID=$BUILD_IMAGE_ID image=$BUILD_IMAGE"
  if [[ "$BUILD_IMAGE" == *'@sha256:'* ]]; then
    EXPECTED_PLATFORM_DIGEST=${BUILD_IMAGE##*@}
    BUILD_PLATFORM_DIGESTS=$(docker image inspect \
      --format '{{range .RepoDigests}}{{println .}}{{end}}' \
      "$BUILD_IMAGE_ID" 2>/dev/null | sort -u) || {
      log "BUILD_IMAGE_DIGEST_UNREADABLE image=$BUILD_IMAGE";
      exit 20;
    }
    if [[ ! "$EXPECTED_PLATFORM_DIGEST" =~ ^sha256:[0-9a-f]{64}$ ]]; then
      log "BUILD_IMAGE_DIGEST_INVALID image=$BUILD_IMAGE";
      exit 20;
    fi
    # Docker may publish both an exact platform digest and a manifest digest.
    # Match one complete RepoDigest line literally; do not let a mirror or a
    # different platform digest be treated as the requested builder.
    BUILD_DIGEST_MATCHED=0
    while IFS= read -r BUILD_IMAGE_REPO_DIGEST; do
      if [ "$BUILD_IMAGE_REPO_DIGEST" = "golang@$EXPECTED_PLATFORM_DIGEST" ]; then
        BUILD_DIGEST_MATCHED=1
        break
      fi
    done <<<"$BUILD_PLATFORM_DIGESTS"
    if [ "$BUILD_DIGEST_MATCHED" != 1 ]; then
      BUILD_DIGEST_OBSERVED=$(printf '%s\n' "$BUILD_PLATFORM_DIGESTS" | sed '/^$/d' | tr '\n' ',' | sed 's/,$//')
      log "BUILD_IMAGE_DIGEST_MISMATCH expected=golang@$EXPECTED_PLATFORM_DIGEST observed=${BUILD_DIGEST_OBSERVED:-none}";
      exit 20;
    fi
    log "BUILD_IMAGE_DIGEST_VERIFIED $EXPECTED_PLATFORM_DIGEST"
  fi
  BUILDER_REFERENCE="$BUILD_IMAGE"
  BUILDER_GLIBC=$(docker run --rm --entrypoint ldd "$BUILD_IMAGE" --version 2>/dev/null | head -1 || true)
fi

# Persistent local Go caches (validated in dry-run too). An empty __CACHEDIR__
# falls back to the WSL home so a plain rebuild stays warm across generations;
# bwg never reaches this branch and keeps its caches on the disposable build
# root instead. The base must not overlap the disposable stage/build roots in
# either direction: overlap would make the cleanup at the end delete the
# caches (or the cache base swallow a later build root).
CACHE_ROOT=""
if [ "$SITE" = local ]; then
  CACHE_ROOT='__CACHEDIR__'
  [ -n "$CACHE_ROOT" ] || CACHE_ROOT="${HOME:-/root}/.cache/vps-ssh-launcher/cpa-fork-go"
  case "$CACHE_ROOT" in
    "$BUILD_ROOT"|"$BUILD_ROOT"/*|"$STAGE"|"$STAGE"/*)
      log "CACHE_DIR_OVERLAP_REFUSED base=$CACHE_ROOT inside_disposable_root"; exit 20 ;;
  esac
  case "$BUILD_ROOT" in "$CACHE_ROOT"/*)
      log "CACHE_DIR_OVERLAP_REFUSED base=$CACHE_ROOT wraps_build_root"; exit 20 ;;
  esac
  case "$STAGE" in "$CACHE_ROOT"/*)
      log "CACHE_DIR_OVERLAP_REFUSED base=$CACHE_ROOT wraps_stage"; exit 20 ;;
  esac
  mkdir -m 700 -p "$CACHE_ROOT/gomodcache" "$CACHE_ROOT/gocache"
  log "LOCAL_CACHE_ROOT_OK base=$CACHE_ROOT"
fi

# The builder once ran with a fixed 1900 MB memory cap. On this 2 GB host that
# cap exceeds what the host can supply alongside its resident services, so a
# deep compile phase escaped the container's own memcg and the KERNEL global OOM
# killed the build's compile process (945 MB RSS, 2026-11-22) with nginx and
# CPA live -- the next global-OOM victim could have been either of those.
# Size the container from MemAvailable instead (it already counts reclaimable
# page cache), keep a host headroom, and refuse a build the host cannot hold:
# an undersized cap would only move the kill inside the builder's memcg, and
# the executor test-package compile alone needs more than the host keeps free
# in its service steady state (2026-12-05). The dry run only reports the
# verdict; the local site has no memcg and is not gated.
HOST_AVAIL_KB=$(awk '/^MemAvailable:/{print $2}' /proc/meminfo)
HOST_AVAIL_MB=$((HOST_AVAIL_KB / 1024))
BUILD_MEM_FLOOR_MB=1500
BUILD_MEM_HEADROOM_MB=256
BUILD_MEM_CAP=$((HOST_AVAIL_MB - BUILD_MEM_HEADROOM_MB))
if [ "$BUILD_MEM_CAP" -gt 1900 ]; then BUILD_MEM_CAP=1900; fi
MEM_HOLDS=yes
if [ "$BUILD_MEM_CAP" -lt "$BUILD_MEM_FLOOR_MB" ]; then MEM_HOLDS=no; fi

if [ "$MODE" = dry-run ]; then
  log "DRY_RUN_OK site=$SITE tag=$VERSION_TAG commit=$UPSTREAM_COMMIT overlay=$OVERLAYS artifact=$ARTIFACT_SHA tarball=$TARBALL_SHA"
  log "DRY_RUN_MEM site=$SITE avail_mb=$HOST_AVAIL_MB cap_mb=$BUILD_MEM_CAP floor_mb=$BUILD_MEM_FLOOR_MB would_hold=$MEM_HOLDS advisory_only=true"
  exit 0
fi

if [ "$SITE" = bwg ]; then
  if [ "$MEM_HOLDS" != yes ]; then
    log "BUILD_MEM_REFUSED avail_mb=$HOST_AVAIL_MB cap_mb=$BUILD_MEM_CAP floor_mb=$BUILD_MEM_FLOOR_MB hint='free host memory first or build locally with -BuildSite local'"
    exit 20
  fi
  log "BUILD_MEM_CAP_OK cap_mb=$BUILD_MEM_CAP avail_mb=$HOST_AVAIL_MB floor_mb=$BUILD_MEM_FLOOR_MB"
fi

# One module cache and one build cache serve both builder runs, so the
# compile reuses what the tests already downloaded and built. On bwg they sit
# on the disposable build root (a multi-GB cache copy must not outlive a 40
# GB-disk host); the local site points them at the persistent CACHE_ROOT
# resolved above, so the next generation skips the module re-download and the
# full recompile.
if [ "$SITE" = bwg ]; then
  mkdir -m 700 -p "$BUILD_ROOT/gomodcache" "$BUILD_ROOT/gocache"
  CACHE_MOUNTS=(-v "$BUILD_ROOT/gomodcache":/gomodcache -v "$BUILD_ROOT/gocache":/gocache)
  GO_SETTINGS=(CGO_ENABLED=1 GOTOOLCHAIN=local GOFLAGS=-mod=readonly GOMODCACHE=/gomodcache GOCACHE=/gocache "ARTIFACT_MODE=$ARTIFACT_MODE")
  GO_ENV=()
  for setting in "${GO_SETTINGS[@]}"; do GO_ENV+=(-e "$setting"); done
  go_in_builder() {
    docker run --rm --cpus=2 --memory=${BUILD_MEM_CAP}m "${CACHE_MOUNTS[@]}" -v "$SRC":/src -w /src \
      "${GO_ENV[@]}" "$BUILD_IMAGE" bash -c "$1"
  }
else
  GO_SETTINGS=(CGO_ENABLED=1 GOTOOLCHAIN=local GOFLAGS=-mod=readonly "GOMODCACHE=$CACHE_ROOT/gomodcache" "GOCACHE=$CACHE_ROOT/gocache" "ARTIFACT_MODE=$ARTIFACT_MODE")
  go_in_builder() {
    ( cd "$SRC" && env "${GO_SETTINGS[@]}" bash -c "$1" )
  }
fi

if [ "$SKIP_OVERLAY_TESTS" = '1' ]; then
  log 'OVERLAY_TESTS_SKIPPED verified_by_matching_port_generation=true'
else
  go_in_builder '
set -Eeuo pipefail
go version
if [ "$ARTIFACT_MODE" = patch ]; then
  go vet ./internal/config ./internal/thinking ./internal/runtime/executor/helps
  go test -count=1 ./internal/config ./internal/thinking ./internal/runtime/executor/helps ./internal/cache ./internal/pluginhost
  go test -count=1 ./internal/runtime/executor -run "TestAntigravityDailyCap|TestAntigravityFailoverScrub|TestAntigravitySignature|TestCodexOverloadRetry|TestCodexHandshakeSniffingBody"
else
  go vet ./internal/translator/gemini/openai/responses/
  go test -count=1 ./internal/translator/gemini/openai/responses/
fi
' 2>&1 | tail -20
  log 'OVERLAY_TESTS_OK'
fi

go_in_builder '
set -Eeuo pipefail
go build -buildvcs=false -trimpath \
  -ldflags="-s -w -X main.Version='"$VERSION_TAG"' -X main.Commit='"$UPSTREAM_COMMIT+$OVERLAYS"' -X main.BuildDate='"$(date -u +%FT%TZ)"' -X internal/buildinfo.Version='"$VERSION_TAG"' -X internal/buildinfo.Commit='"$UPSTREAM_COMMIT+$OVERLAYS"' -X internal/buildinfo.BuildDate='"$(date -u +%FT%TZ)"'" \
  -o ./CLIProxyAPI.out ./cmd/server/
'
install -m 755 "$SRC/CLIProxyAPI.out" "$OUT"
NEW_SHA=$(sha256sum "$OUT" | cut -d' ' -f1)
log "BUILT_SHA=$NEW_SHA"
python3 - "$STAGE/build-manifest.json" "$VERSION_TAG" "$UPSTREAM_COMMIT" "$OVERLAYS" "$ARTIFACT_SHA" "$TARBALL_SHA" "$BUILDER_REFERENCE" "$BUILD_IMAGE_ID" "$NEW_SHA" "$SITE" "$BUILDER_GLIBC" <<'PYMANIFEST'
import json, sys
from pathlib import Path
keys = ("upstream_tag", "upstream_commit", "overlays", "artifact_sha256", "source_archive_sha256", "builder_reference", "builder_image_id", "binary_sha256", "build_site", "builder_glibc")
Path(sys.argv[1]).write_text(json.dumps(dict(zip(keys, sys.argv[2:])), indent=2) + "\n", encoding="utf-8")
PYMANIFEST
# The build root is disposable once its one product is installed. On bwg this
# also removes its module/build caches; on the local site the persistent
# CACHE_ROOT sits outside it (the overlap guard above proves that), so the
# caches survive for the next generation.
rm -rf "$BUILD_ROOT"
log "BUILD_ROOT_CLEANED $BUILD_ROOT"
# The product leaves WSL here when -OutDir is given; the copy is re-hashed so
# a truncated drvfs write cannot become the uploaded binary.
if [ -n "$OUTDIR" ]; then
  mkdir -p "$OUTDIR"
  cp "$OUT" "$OUTDIR/"
  cp "$STAGE/build-manifest.json" "$OUTDIR/"
  [ "$(sha256sum "$OUTDIR/$(basename "$OUT")" | cut -d' ' -f1)" = "$NEW_SHA" ] || { log OUTDIR_COPY_SHA_MISMATCH; exit 20; }
  log "PRODUCT_DIR=$OUTDIR binary=$(basename "$OUT") sha=$NEW_SHA"
fi
log "BUILT_PATH=$OUT"
# The stage every later step expects: upload-binary --remote-dir and
# ArchiveProvenance -RemoteStageDir take the same /var/tmp path (the
# /root/cpa-<tag>-fork-provenance directory only exists after archiving).
log "STAGE_HINT upload_binary_remote_dir=/var/tmp/cpa-${VERSION_TAG}-fork-provenance"
'@
$command = $command.Replace('__MODE__', $mode)
$command = $command.Replace('__SITE__', $BuildSite)
$command = $command.Replace('__TAG__', $UpstreamTag)
$command = $command.Replace('__COMMIT__', $UpstreamCommit)
$command = $command.Replace('__ARTIFACTSHA__', $artifactSha)
$command = $command.Replace('__ARTIFACTMODE__', $artifactMode)
$command = $command.Replace('__OVERLAYS__', $Overlays)
$command = $command.Replace('__BUILDIMAGE__', $BuildImage)
$command = $command.Replace('__GOVERSION__', $goVersion)
  $command = $command.Replace('__STAGE__', $StageDir.TrimEnd('/'))
  $command = $command.Replace('__CACHEDIR__', $CacheDir)
  $command = $command.Replace('__OUTDIR__', $outDirWsl)
  $command = $command.Replace('__REPO_WSL__', $repoWsl)
  $command = $command.Replace('__UPSTREAM_REPO__', $UpstreamRepo)
  $command = $command.Replace('__SKIP_TESTS__', $(if ($SkipOverlayTests) { '1' } else { '0' }))
  $command = $command.Replace('__ARTIFACT_B64__', $artifactB64)
if ($command -match '__[A-Z_]{3,}__') {
  throw 'Unfilled template placeholder.'
}

function Write-RebuildGeneration {
  # Called only after the build site reported success. With -OutDir the copied
  # product is re-hashed on the Windows side and cross-checked against the
  # build manifest the payload wrote, so the file never records a value that
  # was not just verified.
  if (-not $generationPath) { return }
  $fields = @{
    rebuild = @{
      site = $BuildSite
      stage_dir = $StageDir
      out_dir = $outDirFull
      built_at = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
    }
  }
  if ($outDirFull) {
    $built = [IO.File]::ReadAllText((Join-Path $outDirFull 'build-manifest.json')) | ConvertFrom-Json -AsHashtable
    foreach ($pair in @(@('upstream_tag', $UpstreamTag), @('upstream_commit', $UpstreamCommit), @('overlays', $Overlays), @('artifact_sha256', $artifactSha))) {
      if ([string]$built[$pair[0]] -cne [string]$pair[1]) {
        throw "REFUSE the build manifest disagrees with the resolved inputs ($($pair[0]))."
      }
    }
    $binaryPath = Join-Path $outDirFull "CLIProxyAPI-$($UpstreamTag.TrimStart('v'))-$($Overlays.Replace('+', '-'))"
    $windowsSha = (Get-FileHash -LiteralPath $binaryPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($windowsSha -cne [string]$built['binary_sha256']) {
      throw "REFUSE the copied binary hashes to $windowsSha on Windows, but its build manifest says '$($built['binary_sha256'])'."
    }
    $fields['binary_sha256'] = $windowsSha
    $fields['binary_path'] = $binaryPath
    # The stage every later step expects (same value as STAGE_HINT).
    $fields['remote_dir'] = "/var/tmp/cpa-$UpstreamTag-fork-provenance"
  }
  Write-CpaGeneration -Path $generationPath -Fields $fields
  Write-Host "==> generation recorded: $generationPath"
}

if ($BuildSite -eq 'bwg') {
  Invoke-LauncherRemoteCommand -Python $python -ProjectRoot $repoRoot -Config $config -Profile bwg -Command $command -IdleTimeoutSeconds 900 -HardTimeoutSeconds 3600
  if ($Apply) { Write-RebuildGeneration }
  return
}
# The local site runs the same payload inside WSL. It travels as an LF-only
# script file rather than an argument: the payload carries the base64 artifact
# and outgrows the Win32 argument budget. A login shell gives the distro its
# usual environment, including whatever proxy the GitHub checks need.
$normalizedCommand = $command.Replace("`r`n", "`n").Replace("`r", "`n")
$scriptFile = Join-Path ([IO.Path]::GetTempPath()) ("cpa-fork-rebuild-" + [guid]::NewGuid().ToString("N") + ".sh")
try {
  [IO.File]::WriteAllText($scriptFile, $normalizedCommand, [Text.UTF8Encoding]::new($false))
  $wslArgs = @()
  if (-not [string]::IsNullOrWhiteSpace($WslDistro)) { $wslArgs += @('-d', $WslDistro) }
  $global:LASTEXITCODE = 0
  $wslScriptPath = (& wsl.exe @wslArgs -- wslpath -a ($scriptFile -replace '\\', '/')).Trim()
  if ($LASTEXITCODE -ne 0 -or $wslScriptPath -notmatch '^/') {
    throw "WSL path conversion failed for $scriptFile (is a WSL distro installed?)."
  }
  $global:LASTEXITCODE = 0
  # Merge the payload's stderr inside WSL: the two streams leave wsl.exe with
  # independent file offsets, so a caller that redirects both into one file
  # gets the log overwritten by the toolchain's stderr (2026-12-05).
  & wsl.exe @wslArgs -- bash -c "exec bash -l '$wslScriptPath' 2>&1"
  if ($LASTEXITCODE -ne 0) { throw "Local build failed with exit code $LASTEXITCODE." }
  if ($Apply) { Write-RebuildGeneration }
} finally {
  Remove-Item -LiteralPath $scriptFile -Force -ErrorAction SilentlyContinue
}
