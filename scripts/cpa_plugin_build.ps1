#requires -Version 7
# Build a hardened CPA plugin (.so) from a pinned source revision with the
# reviewed patches applied, deterministically.
#
# This is the versioned form of the manual WSL build behind WorkBuddy
# 1.2.0-hardened.2 and Trae 1.0.6-hardened.1 (recipe: scripts/patches/README.md,
# runbook: docs/runbooks/cpa-workbuddy-plugin.md). It encodes the 2026-12-14/15
# lessons:
#
#   - The build tree is exported with `git -c core.autocrlf=false archive`, so
#     the product bytes are the LF identity (`8bf89183…` for Trae), never the
#     CRLF-checkout identity (`25239f84…`) that forced a second swap on
#     2026-12-15. A CRLF checkout cannot drift the hash by construction.
#   - Patches are verified by SHA-256 and applied in order onto the pristine
#     LF tree with `git apply`.
#   - gofmt: upstream carries inherited format drift (13 dirty files in the
#     WorkBuddy tree), so the gate is not "tree is clean" but "no patch-touched
#     file is unformatted" — the actual 2026-12-14 gate, computed from
#     `git apply --numstat`.
#   - Gates: go vet ./... and go test -count=1 ./... must pass (the Trae `-race`
#     six pre-existing upstream failures are out of scope here; that baseline
#     comparison stays a documented manual step in the patch README).
#   - Version identity is injected with `-ldflags -X main.version=...` so the
#     host start log self-reports the hardened version the rollout asserts on.
#
# Nothing outside -StageDir and -OutPath is written; no host is touched.
param(
  [Parameter(Mandatory = $true)]
  [ValidatePattern("^/[A-Za-z0-9._/-]+$")]
  [string]$RepoDir,

  [Parameter(Mandatory = $true)]
  [string]$BaseRevision,

  # Patch files applied in order onto the LF tree, paired with -PatchSha256s.
  [Parameter(Mandatory = $true)]
  [string[]]$PatchPaths,

  [Parameter(Mandatory = $true)]
  [ValidatePattern("^[0-9a-f]{64}$")]
  [string[]]$PatchSha256s,

  # Version string the plugin self-reports (must match the rollout's expected
  # registration pattern later).
  [Parameter(Mandatory = $true)]
  [ValidatePattern("^[A-Za-z0-9._-]+$")]
  [string]$Version,

  # The package variable ldflags -X writes the version into.
  [ValidatePattern("^[A-Za-z0-9_.]+$")]
  [string]$VersionVariable = 'main.version',

  # Go toolchain pin, by the builder tag version (same convention as the fork
  # scripts; the local WSL toolchain must report exactly this version).
  [ValidatePattern("^golang:([0-9]+\.[0-9]+\.[0-9]+)-bookworm$")]
  [string]$BuildImage = 'golang:1.26.10-bookworm',

  # Optional module subdirectory inside the archived tree. The luode0320
  # multi-plugin repo keeps each plugin as its own Go module under
  # `traework/` / `workbuddy/`, so go vet/test/build must run there while the
  # archive, patch application and the gofmt gate stay at the tree root
  # (patch paths keep the `traework/` prefix). Empty = module at tree root.
  [ValidatePattern("^[A-Za-z0-9._/-]+$")]
  [string]$ModuleSubdir = '',

  [Parameter(Mandatory = $true)]
  [ValidatePattern("^/(?:root|var/tmp)/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*$")]
  [string]$StageDir,

  # Destination file for the built module (outside the repo; HG03-work by the
  # private-workdir rule). Absolute or repo-relative.
  [Parameter(Mandatory = $true)]
  [string]$OutPath,

  [switch]$Apply
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $repoRoot 'scripts/lib/project_environment.ps1')

$mode = if ($Apply) { 'apply' } else { 'dry-run' }
$goVersion = $BuildImage -replace '^golang:([0-9]+\.[0-9]+\.[0-9]+)-bookworm$', '$1'
if ($PatchSha256s.Count -ne $PatchPaths.Count) {
  throw 'REFUSE -PatchSha256s must pair one-to-one with -PatchPaths.'
}
if ($PatchPaths.Count -lt 1) {
  throw 'REFUSE at least one patch is required (a plain rebuild has its own recipe).'
}
# Verify every patch by hash and travel them inside the LF script file (the
# Win32 argument budget cannot carry them).
$patchB64 = @()
for ($i = 0; $i -lt $PatchPaths.Count; $i++) {
  $path = if ([IO.Path]::IsPathRooted($PatchPaths[$i])) { $PatchPaths[$i] } else { Join-Path $repoRoot $PatchPaths[$i] }
  $bytes = [IO.File]::ReadAllBytes($path)
  $sha = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant()
  if ($sha -ne $PatchSha256s[$i]) {
    throw "Patch SHA mismatch for $($PatchPaths[$i]): got=$sha want=$($PatchSha256s[$i])"
  }
  $patchB64 += [Convert]::ToBase64String($bytes)
  Write-Host "==> patch $($i + 1): $([IO.Path]::GetFileName($path)) sha256=$sha"
}
$outFull = if ([IO.Path]::IsPathRooted($OutPath)) {
  [IO.Path]::GetFullPath($OutPath)
} else {
  [IO.Path]::GetFullPath((Join-Path $repoRoot $OutPath))
}
if ($outFull.StartsWith(([IO.Path]::GetFullPath($repoRoot)), [StringComparison]::OrdinalIgnoreCase)) {
  throw 'REFUSE -OutPath must stay outside the repository (private-workdir rule).'
}
$outWsl = (& wsl.exe -- wslpath -a ($outFull -replace '\\', '/')).Trim()
if ($LASTEXITCODE -ne 0 -or $outWsl -notmatch '^/') {
  throw "WSL path conversion failed for $outFull (is a WSL distro installed?)."
}

# Per-patch bash block, generated here so each patch has its own literal b64
# and hash (a bash loop with placeholders would defeat the PS-side injection).
$patchLines = [System.Collections.Generic.List[string]]::new()
$patchLines.Add('PATCHED_FILES="$STAGE/patched-files.txt"')
$patchLines.Add(': > "$PATCHED_FILES"')
for ($i = 0; $i -lt $PatchPaths.Count; $i++) {
  $n = $i + 1
  $patchLines.Add("PATCH_$n=`"`$STAGE/patch-$n.patch`"")
  $patchLines.Add("printf '%s' '$($patchB64[$i])' | base64 -d > `"`$PATCH_$n`"")
  $patchLines.Add("[ `"`$(sha_of `"`$PATCH_$n`")`" = '$($PatchSha256s[$i])' ] || { log `"PATCH_${n}_SHA_MISMATCH`"; exit 20; }")
  $patchLines.Add("git -C `"`$TREE`" apply --check `"`$PATCH_$n`" || { log `"PATCH_${n}_NOT_APPLICABLE`"; exit 20; }")
  $patchLines.Add("git -C `"`$TREE`" apply --whitespace=nowarn `"`$PATCH_$n`"")
  $patchLines.Add("git -C `"`$TREE`" apply --numstat `"`$PATCH_$n`" | awk '{print `$3}' >> `"`$PATCHED_FILES`"")
  $patchLines.Add("log `"PATCH_OK index=$n sha=$($PatchSha256s[$i])`"")
}
$patchBlock = $patchLines -join "`n"

$command = @'
set -Eeuo pipefail
umask 077
MODE='__MODE__'
REPO='__REPO__'
BASE_REV='__BASEREV__'
VERSION='__VERSION__'
VERSION_VAR='__VERSIONVAR__'
GO_VERSION='__GOVERSION__'
STAGE='__STAGE__'
OUT='__OUTPATH__'
PATCH_COUNT='__PATCHCOUNT__'
MODULE_SUBDIR='__MODULESUBDIR__'

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
sha_of() { sha256sum "$1" | cut -d' ' -f1; }

mkdir -m 700 -p "$STAGE"
[ "$(realpath -e "$STAGE")" = "$STAGE" ] || { log STAGE_SYMLINK_REFUSED; exit 20; }
case "$REPO" in "$STAGE"|"$STAGE"/*) log "REPO_INSIDE_STAGE_REFUSED repo=$REPO"; exit 20 ;; esac
case "$OUT" in "$STAGE"|"$STAGE"/*) log "OUT_INSIDE_STAGE_REFUSED out=$OUT"; exit 20 ;; esac
case "$STAGE" in "$OUT"|"$OUT"/*) log "OUT_WRAPS_STAGE_REFUSED out=$OUT"; exit 20 ;; esac

[ -d "$REPO/.git" ] || { log "PLUGIN_REPO_NOT_GIT repo=$REPO"; exit 20; }
GOT_REV=$(git -C "$REPO" rev-parse --verify "${BASE_REV}^{commit}") || { log "BASE_REVISION_MISSING rev=$BASE_REV"; exit 20; }
log "BASE_REVISION_OK $BASE_REV=$GOT_REV"

# LF build tree by construction: the 2026-12-15 CRLF identity drift stays closed.
TREE="$STAGE/src"
mkdir -m 700 -p "$TREE"
git -C "$REPO" -c core.autocrlf=false archive "$GOT_REV" | tar -x -C "$TREE"

# Go module root: tree root, or the plugin's module subdirectory inside the
# multi-plugin repo (patches still apply from the tree root with their
# `traework/`-prefixed paths).
MODDIR="$TREE"
if [ -n "$MODULE_SUBDIR" ]; then
  MODDIR="$TREE/$MODULE_SUBDIR"
  [ -f "$MODDIR/go.mod" ] || { log "MODULE_SUBDIR_NO_GOMOD dir=$MODULE_SUBDIR"; exit 20; }
fi

__PATCHBLOCK__

# gofmt gate scoped to patch-touched files: upstream carries inherited drift,
# so only files this overlay changed must be clean (2026-12-14 discipline).
DIRTY=$(cd "$TREE" && gofmt -l . 2>/dev/null || true)
if [ -n "$DIRTY" ]; then
  printf '%s\n' "$DIRTY" | sed 's/^/GOFMT_DIRTY_UPSTREAM /'
  while IFS= read -r changed; do
    [ -z "$changed" ] && continue
    if printf '%s\n' "$DIRTY" | grep -Fxq "$changed"; then
      log "PATCHED_FILE_UNFORMATTED $changed"
      exit 20
    fi
  done < "$PATCHED_FILES"
fi
log 'GOFMT_PATCHED_FILES_CLEAN'

command -v go >/dev/null 2>&1 || { PATH="/usr/local/go/bin:$PATH"; export PATH; }
WANT_GO="go version go${GO_VERSION} linux/amd64"
GOT_GO=$(GOTOOLCHAIN=local go version 2>/dev/null || true)
[ "$GOT_GO" = "$WANT_GO" ] || { log "LOCAL_TOOLCHAIN_MISMATCH got='${GOT_GO:-none}' want='$WANT_GO'"; exit 20; }
log "LOCAL_TOOLCHAIN_OK $GOT_GO"

if [ "$MODE" = dry-run ]; then
  rm -rf -- "$STAGE"
  log "DRY_RUN_OK rev=$GOT_REV patches=$PATCH_COUNT version=$VERSION out=$OUT"
  exit 0
fi

# Persistent local Go caches: warm across plugin generations, same mechanics
# as the fork build site.
CACHE_BASE="${HOME:-/root}/.cache/vps-ssh-launcher/cpa-plugin-go"
mkdir -m 700 -p "$CACHE_BASE/gomodcache" "$CACHE_BASE/gocache"
export GOMODCACHE="$CACHE_BASE/gomodcache" GOCACHE="$CACHE_BASE/gocache"
export GOTOOLCHAIN=local GOFLAGS=-mod=readonly

(cd "$MODDIR" && go vet ./...) || { log 'PLUGIN_VET_FAILED'; exit 20; }
log 'PLUGIN_VET_OK'
(cd "$MODDIR" && go test -count=1 ./...) || { log 'PLUGIN_TEST_FAILED'; exit 20; }
log 'PLUGIN_TEST_OK'

(cd "$MODDIR" && CGO_ENABLED=1 go build -trimpath -buildmode=c-shared \
  -ldflags "-s -w -X ${VERSION_VAR}=${VERSION}" -o "$STAGE/out.so" .) \
  || { log 'PLUGIN_BUILD_FAILED'; exit 20; }
mkdir -p "$(dirname "$OUT")"
install -m 755 "$STAGE/out.so" "$OUT"
log "BUILD_OK path=$OUT sha=$(sha_of "$OUT") bytes=$(stat -c %s "$OUT") version=$VERSION"
rm -rf -- "$STAGE"
log 'PLUGIN_STAGE_CLEANED'
echo PLUGIN_BUILD_OK
'@

$command = $command.
  Replace('__MODE__', $mode).
  Replace('__REPO__', $RepoDir).
  Replace('__BASEREV__', $BaseRevision).
  Replace('__VERSION__', $Version).
  Replace('__VERSIONVAR__', $VersionVariable).
  Replace('__GOVERSION__', $goVersion).
  Replace('__STAGE__', $StageDir).
  Replace('__OUTPATH__', $outWsl).
  Replace('__PATCHCOUNT__', [string]$PatchPaths.Count).
  Replace('__MODULESUBDIR__', $ModuleSubdir).
  Replace('__PATCHBLOCK__', $patchBlock)
if ($command -match '__[A-Z0-9_]{3,}__') {
  throw 'Unfilled template placeholder in plugin build payload.'
}

# LF script file into a WSL login shell: same mechanics as cpa_fork_rebuild
# (Win32 argv budget; the login shell provides the Go module proxy env).
$normalizedCommand = $command.Replace("`r`n", "`n").Replace("`r", "`n")
$scriptFile = Join-Path ([IO.Path]::GetTempPath()) ("cpa-plugin-build-" + [guid]::NewGuid().ToString("N") + ".sh")
try {
  [IO.File]::WriteAllText($scriptFile, $normalizedCommand, [Text.UTF8Encoding]::new($false))
  $global:LASTEXITCODE = 0
  $wslScriptPath = (& wsl.exe -- wslpath -a ($scriptFile -replace '\\', '/')).Trim()
  if ($LASTEXITCODE -ne 0 -or $wslScriptPath -notmatch '^/') {
    throw "WSL path conversion failed for $scriptFile (is a WSL distro installed?)."
  }
  $global:LASTEXITCODE = 0
  & wsl.exe -- bash -c "exec bash -l '$wslScriptPath' 2>&1"
  if ($LASTEXITCODE -ne 0) { throw "Plugin build failed with exit code $LASTEXITCODE." }
} finally {
  Remove-Item -LiteralPath $scriptFile -Force -ErrorAction SilentlyContinue
}
