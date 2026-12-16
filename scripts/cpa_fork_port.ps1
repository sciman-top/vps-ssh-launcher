#requires -Version 7
# Port the reviewed fork overlay to a new upstream tag and gate the result.
#
# This is the versioned form of the manual three-way merge that every fork
# generation previously re-assembled by hand in WSL (runbook:
# docs/runbooks/cpa-fork-image-derivation-rfc.md). It encodes the process
# lessons from 2026-12-13..16 so they stop costing minutes per generation:
#
#   - The merge base is derived from the pinned production patch, not from any
#     reusable branch: ours = pristine <from tag> + <patch>. The 2026-12-16
#     v8.1.28 first attempt merged from a stale `main` that predates an overlay
#     fix and carried a dead function name back into the port; a patch-derived
#     base cannot go stale by construction.
#   - Pristine trees are exported with `git -c core.autocrlf=false archive`
#     (the local autocrlf would otherwise CRLF the tree, 2026-11-26) and rsynced
#     into the merge repo with `--delete --exclude=/.git`, so upstream file
#     deletions propagate and the 2026-12-15 "rsync ate the .git it was
#     writing" failure class stays closed.
#   - The exported patch is replayed onto a fresh pristine <to tag> extraction
#     and must be byte-identical to the merge tree (REPRO_IDENTICAL, the
#     2026-12-14 self-repair discipline) before any test runs.
#   - Gates run the full suite on the merged tree FIRST; only failing packages
#     are re-run (serially, with -p 1) for comparison against the pristine tag
#     tree. Only merged-tree-unique failures block the port (the 2026-12-13
#     verdict rule), timing flakes that pass an isolated rerun are reported as
#     such, and -FullPristineGate adds the full pristine baseline run for tags
#     published less than ~24h ago.
#   - Failure summaries are keyed on package-level `^FAIL` rows, which also
#     catch `[build failed]` packages that a `--- FAIL` grep would miss
#     (2026-12-16 lesson).
#
# Nothing outside the stage dir and -OutPatch is written; production hosts are
# not touched. Dry-run validates every input (repo commits, tag mapping, patch
# hash, patch applicability, toolchain) without merging.
param(
  [Parameter(Mandatory = $true)]
  [ValidatePattern("^/[A-Za-z0-9._/-]+$")]
  [string]$UpstreamRepo,

  [Parameter(Mandatory = $true)]
  [ValidatePattern("^v[0-9]+\.[0-9]+\.[0-9]+$")]
  [string]$FromTag,

  [Parameter(Mandatory = $true)]
  [ValidatePattern("^[0-9a-f]{40}$")]
  [string]$FromCommit,

  [Parameter(Mandatory = $true)]
  [ValidatePattern("^v[0-9]+\.[0-9]+\.[0-9]+$")]
  [string]$ToTag,

  [Parameter(Mandatory = $true)]
  [ValidatePattern("^[0-9a-f]{40}$")]
  [string]$ToCommit,

  [Parameter(Mandatory = $true)]
  [ValidatePattern("^[0-9a-f]{64}$")]
  [string]$PatchSha256,

  [Parameter(Mandatory = $true)]
  [ValidatePattern("^[a-z0-9]+(?:[+-][a-z0-9]+)*$")]
  [string]$Overlays,

  [Parameter(Mandatory = $true)]
  [ValidatePattern("^/(?:root|var/tmp)/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*$")]
  [string]$StageDir,

  # Pin for the local WSL Go toolchain, by the version of the builder tag the
  # derived image will use (same contract as cpa_fork_rebuild.ps1 local site).
  [ValidatePattern("^golang:([0-9]+\.[0-9]+\.[0-9]+)-bookworm$")]
  [string]$BuildImage = 'golang:1.26.10-bookworm',

  # Destination for the exported overlay patch, inside this repo's
  # scripts/patches/ and committed with the pin in the same batch (runbook
  # discipline). Absolute or repo-relative.
  [Parameter(Mandatory = $true)]
  [string]$OutPatch,

  # Full pristine-tag baseline run in addition to the targeted comparison.
  # Tags published less than ~24h ago should pass this (2026-12-13 rule).
  [switch]$FullPristineGate,

  [switch]$Apply
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $repoRoot 'scripts/lib/project_environment.ps1')

$mode = if ($Apply) { 'apply' } else { 'dry-run' }
$goVersion = $BuildImage -replace '^golang:([0-9]+\.[0-9]+\.[0-9]+)-bookworm$', '$1'
if ($Overlays -eq 'gemini-raw') {
  throw 'REFUSE an explicit -Overlays identity is required; gemini-raw is the legacy port mode.'
}

# The patch is the current production overlay, pinned by hash: accept whichever
# patch file under scripts/patches matches, and verify it before anything else
# (same contract as cpa_fork_rebuild.ps1).
$patchFile = $null
$artifactB64 = ''
foreach ($candidate in Get-ChildItem -LiteralPath (Join-Path $repoRoot 'scripts/patches') -Filter '*.patch' | Sort-Object -Property LastWriteTime -Descending) {
  $bytes = [IO.File]::ReadAllBytes($candidate.FullName)
  $sha = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant()
  if ($sha -eq $PatchSha256) {
    $patchFile = $candidate
    $artifactB64 = [Convert]::ToBase64String($bytes)
    break
  }
}
if (-not $patchFile) {
  throw "No patch under scripts/patches matches -PatchSha256 $PatchSha256."
}
Write-Host "==> patch: $($patchFile.Name) sha256=$PatchSha256"

# The exported patch may only land in the repo's scripts/patches directory:
# it is committed with the pin, and a stray destination would defeat that.
$repoFull = [IO.Path]::GetFullPath($repoRoot)
$outFull = if ([IO.Path]::IsPathRooted($OutPatch)) {
  [IO.Path]::GetFullPath($OutPatch)
} else {
  [IO.Path]::GetFullPath((Join-Path $repoRoot $OutPatch))
}
if (-not $outFull.StartsWith($repoFull, [StringComparison]::OrdinalIgnoreCase)) {
  throw 'REFUSE -OutPatch must stay inside the repository.'
}
$patchesDir = [IO.Path]::GetFullPath((Join-Path $repoFull 'scripts/patches'))
if (-not [IO.Path]::GetDirectoryName($outFull).Equals($patchesDir, [StringComparison]::OrdinalIgnoreCase)) {
  throw 'REFUSE -OutPatch must point into scripts/patches (it is committed with the pin).'
}
$outWsl = (& wsl.exe -- wslpath -a ($outFull -replace '\\', '/')).Trim()
if ($LASTEXITCODE -ne 0 -or $outWsl -notmatch '^/') {
  throw "WSL path conversion failed for $outFull (is a WSL distro installed?)."
}

$command = @'
set -Eeuo pipefail
umask 077
MODE='__MODE__'
REPO='__REPO__'
FROM_TAG='__FROMTAG__'
FROM_COMMIT='__FROMCOMMIT__'
TO_TAG='__TOTAG__'
TO_COMMIT='__TOCOMMIT__'
ARTIFACT_SHA='__ARTIFACTSHA__'
OVERLAYS='__OVERLAYS__'
GO_VERSION='__GOVERSION__'
STAGE='__STAGE__'
FULL_PRISTINE_GATE='__FULLPRISTINE__'
OUT='__OUTPATCH__'

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
sha_of() { sha256sum "$1" | cut -d' ' -f1; }

mkdir -m 700 -p "$STAGE"
[ "$(realpath -e "$STAGE")" = "$STAGE" ] || { log STAGE_SYMLINK_REFUSED; exit 20; }
case "$REPO" in "$STAGE"|"$STAGE"/*) log "REPO_INSIDE_STAGE_REFUSED repo=$REPO"; exit 20 ;; esac
case "$OUT" in "$STAGE"|"$STAGE"/*) log "OUT_INSIDE_STAGE_REFUSED out=$OUT"; exit 20 ;; esac

# The patch travels inside this LF script file: the Win32 argument budget
# cannot carry it, and the file is deleted with the stage.
PATCH="$STAGE/overlay-input"
printf '%s' '__ARTIFACT_B64__' | base64 -d > "$PATCH"
GOT_SHA=$(sha_of "$PATCH")
[ "$GOT_SHA" = "$ARTIFACT_SHA" ] || { log "PATCH_SHA_MISMATCH got=$GOT_SHA want=$ARTIFACT_SHA"; exit 20; }
log "PATCH_OK sha=$GOT_SHA"

# ==PORT_INPUT_CHECKS==
[ -d "$REPO/.git" ] || { log "UPSTREAM_REPO_NOT_GIT repo=$REPO"; exit 20; }
GOT_FROM=$(git -C "$REPO" rev-parse --verify "${FROM_COMMIT}^{commit}") || { log FROM_COMMIT_MISSING; exit 20; }
[ "$GOT_FROM" = "$FROM_COMMIT" ] || { log "FROM_COMMIT_UNEXPECTED got=$GOT_FROM"; exit 20; }
GOT_TO=$(git -C "$REPO" rev-parse --verify "${TO_COMMIT}^{commit}") || { log TO_COMMIT_MISSING; exit 20; }
[ "$GOT_TO" = "$TO_COMMIT" ] || { log "TO_COMMIT_UNEXPECTED got=$GOT_TO"; exit 20; }
TAG_FROM=$(git -C "$REPO" rev-parse --verify "${FROM_TAG}^{commit}") || { log "FROM_TAG_MISSING tag=$FROM_TAG"; exit 20; }
[ "$TAG_FROM" = "$FROM_COMMIT" ] || { log "FROM_TAG_MISMATCH tag=$FROM_TAG got=$TAG_FROM want=$FROM_COMMIT"; exit 20; }
TAG_TO=$(git -C "$REPO" rev-parse --verify "${TO_TAG}^{commit}") || { log "TO_TAG_MISSING tag=$TO_TAG"; exit 20; }
[ "$TAG_TO" = "$TO_COMMIT" ] || { log "TO_TAG_MISMATCH tag=$TO_TAG got=$TAG_TO want=$TO_COMMIT"; exit 20; }
log "TAG_COMMIT_OK $FROM_TAG=$FROM_COMMIT $TO_TAG=$TO_COMMIT"

command -v go >/dev/null 2>&1 || { PATH="/usr/local/go/bin:$PATH"; export PATH; }
WANT_GO="go version go${GO_VERSION} linux/amd64"
GOT_GO=$(GOTOOLCHAIN=local go version 2>/dev/null || true)
[ "$GOT_GO" = "$WANT_GO" ] || { log "LOCAL_TOOLCHAIN_MISMATCH got='${GOT_GO:-none}' want='$WANT_GO'"; exit 20; }
log "LOCAL_TOOLCHAIN_OK $GOT_GO"

FROM_TREE="$STAGE/from"
mkdir -m 700 -p "$FROM_TREE"
git -C "$REPO" -c core.autocrlf=false archive "$FROM_COMMIT" | tar -x -C "$FROM_TREE"
git -C "$FROM_TREE" apply --check "$PATCH" || { log 'PATCH_NOT_APPLICABLE_TO_FROM'; exit 20; }
log 'PATCH_APPLY_CHECK_OK'

if [ "$MODE" = dry-run ]; then
  rm -rf -- "$STAGE"
  log "DRY_RUN_OK from=$FROM_TAG@$FROM_COMMIT to=$TO_TAG@$TO_COMMIT patch=$GOT_SHA full_pristine_gate=$FULL_PRISTINE_GATE"
  exit 0
fi

# ==PORT_MERGE==
TO_TREE="$STAGE/to"
mkdir -m 700 -p "$TO_TREE"
git -C "$REPO" -c core.autocrlf=false archive "$TO_COMMIT" | tar -x -C "$TO_TREE"

MERGE="$STAGE/merge"
mkdir -m 700 -p "$MERGE"
git init -q "$MERGE"
MERGE_BRANCH=$(git -C "$MERGE" symbolic-ref --short HEAD)
git -C "$MERGE" config user.email 'vps-ssh-launcher@localhost'
git -C "$MERGE" config user.name 'vps-ssh-launcher port'
# --delete propagates upstream file deletions; --exclude=/.git keeps the
# 2026-12-15 failure (rsync deleting the repo it was writing) closed.
rsync -a --delete --exclude=/.git "$FROM_TREE/" "$MERGE/"
git -C "$MERGE" add -A
git -C "$MERGE" commit -q -m "pristine $FROM_TAG"
git -C "$MERGE" checkout -q -b overlay
git -C "$MERGE" apply --whitespace=nowarn "$PATCH"
git -C "$MERGE" add -A
git -C "$MERGE" commit -q -m "overlay $OVERLAYS ($GOT_SHA)"
git -C "$MERGE" checkout -q "$MERGE_BRANCH"
rsync -a --delete --exclude=/.git "$TO_TREE/" "$MERGE/"
git -C "$MERGE" add -A
git -C "$MERGE" commit -q -m "pristine $TO_TAG"
git -C "$MERGE" checkout -q overlay
if ! git -C "$MERGE" merge --no-edit "$MERGE_BRANCH" > "$STAGE/merge-output.txt" 2>&1; then
  git -C "$MERGE" diff --name-only --diff-filter=U | sed 's/^/CONFLICT /'
  log 'MERGE_CONFLICTS resolve by hand per the runbook before re-running'
  exit 30
fi
log "MERGE_CLEAN ours=overlay theirs=$MERGE_BRANCH"

# ==PORT_VERIFY==
NEW_PATCH="$STAGE/new-overlay.patch"
git -C "$MERGE" diff "$MERGE_BRANCH" overlay > "$NEW_PATCH"
[ -s "$NEW_PATCH" ] || { log EMPTY_PATCH_REFUSED; exit 20; }
VERIFY="$STAGE/verify"
mkdir -m 700 -p "$VERIFY"
git -C "$REPO" -c core.autocrlf=false archive "$TO_COMMIT" | tar -x -C "$VERIFY"
git -C "$VERIFY" apply --check "$NEW_PATCH" || { log 'EXPORTED_PATCH_NOT_APPLICABLE'; exit 30; }
git -C "$VERIFY" apply --whitespace=nowarn "$NEW_PATCH"
if diff -rq --exclude=.git "$MERGE" "$VERIFY" > /dev/null 2>&1; then
  log 'REPRO_IDENTICAL'
else
  log 'REPRO_MISMATCH exported patch does not reproduce the merge tree'
  exit 30
fi

# ==PORT_GATES==
# Persistent local Go caches: same base as cpa_fork_rebuild.ps1 local site,
# so the port gates and the build share a warm cache across generations.
CACHE_BASE="${HOME:-/root}/.cache/vps-ssh-launcher/cpa-fork-go"
mkdir -m 700 -p "$CACHE_BASE/gomodcache" "$CACHE_BASE/gocache"
export GOMODCACHE="$CACHE_BASE/gomodcache" GOCACHE="$CACHE_BASE/gocache"
export GOTOOLCHAIN=local GOFLAGS=-mod=readonly

fail_packages() {
  # Package-level FAIL rows only: they cover both test failures and the
  # "[build failed]" packages a --- FAIL grep would miss (2026-12-16 lesson).
  awk 'NF >= 2 && $1 == "FAIL" { print $2 }' "$1" 2>/dev/null | sort -u || true
}

# ==COMPARE_FAIL_SETS==
compare_fail_sets() {
  # Merged-tree-unique failures are our regressions (2026-12-13 verdict rule);
  # failures that also fail on the pristine tag ride upstream and do not block.
  local merged="$1" pristine="$2" out="$3"
  comm -23 <(sort -u "$merged") <(sort -u "$pristine") > "$out"
}

# ==MERGED_VET==
# Vet follows the same verdict discipline as the test gates: findings whose
# files are also flagged on the pristine to-tag tree ride upstream and do not
# block (v8.1.29 ships a native copylocks finding in
# internal/pluginhost/host_test.go); merged-tree-unique findings are ours.
# Residual: a merged-only finding inside a file the pristine tree is already
# flagged on is classified contained, like the package-level test comparison.
vet_files() {
  sed -n 's/^\([^:]\{1,\}\):[0-9]\{1,\}\(:[0-9]\{1,\}\)\{0,1\}: .*/\1/p' "$1" | sort -u || true
}
set +e
(cd "$MERGE" && go vet ./...) > "$STAGE/merged-vet.log" 2>&1
MERGED_VET_RC=$?
set -e
if [ "$MERGED_VET_RC" -eq 0 ]; then
  log 'MERGED_VET_OK'
else
  set +e
  (cd "$TO_TREE" && go vet ./...) > "$STAGE/pristine-vet.log" 2>&1
  set -e
  vet_files "$STAGE/merged-vet.log" > "$STAGE/merged-vet-files.txt"
  vet_files "$STAGE/pristine-vet.log" > "$STAGE/pristine-vet-files.txt"
  compare_fail_sets "$STAGE/merged-vet-files.txt" "$STAGE/pristine-vet-files.txt" "$STAGE/merged-vet-unique.txt"
  if [ -s "$STAGE/merged-vet-unique.txt" ]; then
    sed 's/^/MERGED_UNIQUE_VET /' "$STAGE/merged-vet-unique.txt"
    log 'MERGED_UNIQUE_VET_FAILURES port blocked'
    exit 30
  fi
  log 'PRISTINE_VET_CONTAINED merged vet findings also exist on the pristine tag'
  cat "$STAGE/merged-vet.log"
fi

set +e
(cd "$MERGE" && go test ./internal/... ./sdk/... ./cmd/...) > "$STAGE/merged-test.log" 2>&1
MERGED_RC=$?
set -e
fail_packages "$STAGE/merged-test.log" > "$STAGE/merged-fails.txt"
if [ "$MERGED_RC" -eq 0 ] && [ ! -s "$STAGE/merged-fails.txt" ]; then
  log 'MERGED_GATE_OK'
else
  PKGS=$(tr '\n' ' ' < "$STAGE/merged-fails.txt")
  PKGS=${PKGS% }
  if [ -z "$PKGS" ]; then
    log 'MERGED_GATE_FAILED_WITHOUT_PACKAGE_ROWS'
    tail -40 "$STAGE/merged-test.log"
    exit 30
  fi
  log "MERGED_GATE_FAILED rc=$MERGED_RC isolating_serially pkgs=$PKGS"
  set +e
  (cd "$MERGE" && go test -p 1 -count=1 $PKGS) > "$STAGE/merged-serial.log" 2>&1
  set -e
  fail_packages "$STAGE/merged-serial.log" > "$STAGE/merged-serial-fails.txt"
  if [ ! -s "$STAGE/merged-serial-fails.txt" ]; then
    log 'FLAKY_ISOLATED_OK serial rerun green'
  else
    set +e
    (cd "$TO_TREE" && go test -p 1 -count=1 $PKGS) > "$STAGE/pristine-compare.log" 2>&1
    set -e
    fail_packages "$STAGE/pristine-compare.log" > "$STAGE/pristine-fails.txt"
    compare_fail_sets "$STAGE/merged-serial-fails.txt" "$STAGE/pristine-fails.txt" "$STAGE/merged-unique.txt"
    if [ -s "$STAGE/merged-unique.txt" ]; then
      sed 's/^/MERGED_UNIQUE /' "$STAGE/merged-unique.txt"
      log 'MERGED_UNIQUE_FAILURES port blocked'
      exit 30
    fi
    log 'PRISTINE_CONTAINED failures ride upstream, port continues'
  fi
fi

if [ "$FULL_PRISTINE_GATE" = '1' ]; then
  log 'FULL_PRISTINE_GATE running (fresh-tag discipline, 2026-12-13)'
  set +e
  (cd "$TO_TREE" && go test ./internal/... ./sdk/... ./cmd/...) > "$STAGE/pristine-full.log" 2>&1
  PRISTINE_RC=$?
  set -e
  fail_packages "$STAGE/pristine-full.log" > "$STAGE/pristine-fails-full.txt"
  log "PRISTINE_GATE_DONE rc=$PRISTINE_RC fails=$(wc -l < "$STAGE/pristine-fails-full.txt") baseline_only=true"
fi

# ==PORT_EXPORT==
mkdir -p "$(dirname "$OUT")"
cp "$NEW_PATCH" "$OUT"
log "PATCH_WRITTEN path=$OUT sha=$(sha_of "$OUT")"

rm -rf -- "$STAGE"
log 'PORT_STAGE_CLEANED'
echo PORT_OK
'@

$command = $command.
  Replace('__MODE__', $mode).
  Replace('__REPO__', $UpstreamRepo).
  Replace('__FROMTAG__', $FromTag).
  Replace('__FROMCOMMIT__', $FromCommit).
  Replace('__TOTAG__', $ToTag).
  Replace('__TOCOMMIT__', $ToCommit).
  Replace('__ARTIFACTSHA__', $PatchSha256).
  Replace('__OVERLAYS__', $Overlays).
  Replace('__GOVERSION__', $goVersion).
  Replace('__STAGE__', $StageDir).
  Replace('__FULLPRISTINE__', $(if ($FullPristineGate) { '1' } else { '0' })).
  Replace('__OUTPATCH__', $outWsl).
  Replace('__ARTIFACT_B64__', $artifactB64)
# The guard includes digits so numeric placeholders (e.g. __ARTIFACT_B64__)
# cannot slip through unfilled.
if ($command -match '__[A-Z0-9_]{3,}__') {
  throw 'Unfilled template placeholder in port payload.'
}

# The payload carries the base64 patch and outgrows the Win32 argument budget,
# so it travels as an LF script file into a WSL login shell (same mechanics as
# cpa_fork_rebuild.ps1 -BuildSite local; the login shell also provides the
# proxy environment the Go module fetch may need for new upstream deps).
$normalizedCommand = $command.Replace("`r`n", "`n").Replace("`r", "`n")
$scriptFile = Join-Path ([IO.Path]::GetTempPath()) ("cpa-fork-port-" + [guid]::NewGuid().ToString("N") + ".sh")
try {
  [IO.File]::WriteAllText($scriptFile, $normalizedCommand, [Text.UTF8Encoding]::new($false))
  $global:LASTEXITCODE = 0
  $wslScriptPath = (& wsl.exe -- wslpath -a ($scriptFile -replace '\\', '/')).Trim()
  if ($LASTEXITCODE -ne 0 -or $wslScriptPath -notmatch '^/') {
    throw "WSL path conversion failed for $scriptFile (is a WSL distro installed?)."
  }
  $global:LASTEXITCODE = 0
  # Merge stderr inside WSL: the two streams leave wsl.exe with independent
  # file offsets, so a caller redirecting both into one file gets the log
  # overwritten by the toolchain's stderr (2026-12-05).
  & wsl.exe -- bash -c "exec bash -l '$wslScriptPath' 2>&1"
  if ($LASTEXITCODE -ne 0) { throw "Fork port failed with exit code $LASTEXITCODE." }
} finally {
  Remove-Item -LiteralPath $scriptFile -Force -ErrorAction SilentlyContinue
}
