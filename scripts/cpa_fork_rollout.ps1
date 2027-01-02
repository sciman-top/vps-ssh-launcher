#requires -Version 7
# Parameterized CPA fork rollout transactions for BWG and Aliyun.
#
# Consolidates the four post-build remote steps that previously lived as
# per-generation copies under outputs/:
#   - BuildImage        : derive cli-proxy-api-fork:<tag>-<suffix> on BWG with
#                         base digest check, GLIBC <= 2.36 gate, bookworm smoke,
#                         overlay identity check, and built binary readback.
#   - SwapBwg           : drain-locked, backup-first, rollback-armed container
#                         swap on BWG (updates /opt/cliproxyapi/fork-binary.sha256).
#   - SwapAliyun        : independent drain-locked, backup-first, rollback-armed
#                         container swap on Aliyun (never parallel with BWG).
#   - ArchiveProvenance : archive patch + build-manifest.json + SHA256SUMS under
#                         /root/cpa-<compact_tag>-fork-provenance and clean stage.
#
# Default is dry-run (read-only); pass -Apply to mutate the target host.
param(
  [Parameter(Mandatory = $true)]
  [ValidateSet('BuildImage', 'SwapBwg', 'SwapAliyun', 'ArchiveProvenance')]
  [string]$Action,

  [Parameter(Mandatory = $true)]
  [ValidatePattern('^v[0-9]+\.[0-9]+\.[0-9]+$')]
  [string]$UpstreamTag,

  [ValidatePattern('^[0-9a-f]{40}$')]
  [string]$UpstreamCommit = '',

  [ValidatePattern('^[a-z0-9]+(?:[+-][a-z0-9]+)*$')]
  [string]$Overlays = 'daily-cap+overload-retry+hold-bound',

  [ValidatePattern('^[0-9a-f]{64}$')]
  [string]$BinarySha256 = '',

  [ValidatePattern('^[0-9a-f]{64}$')]
  [string]$PatchSha256 = '',

  # One path grammar for every chain script (2026-12-17): a segment may carry
  # dots inside a name such as v8.1.29, but may not be "." or ".." itself.
  # ArchiveProvenance ends with rm -rf on -RemoteStageDir, so a traversal
  # segment must stop here rather than at the file checks on the host.
  [ValidatePattern('^/var/tmp/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*(?:/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)*$')]
  [string]$RemoteBinaryPath = '',

  [ValidatePattern('^/var/tmp/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*(?:/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)*$')]
  [string]$RemoteStageDir = '',

  [ValidatePattern('^[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9._-]+$')]
  [string]$OldImageRef = '',

  [ValidatePattern('^sha256:[0-9a-f]{64}$')]
  [string]$OldImageId = '',

  [ValidatePattern('^[0-9a-f]{64}$')]
  [string]$OldBinarySha = '',

  [ValidatePattern('^[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9._-]+$')]
  [string]$NewImageRef = '',

  [ValidatePattern('^sha256:[0-9a-f]{64}$')]
  [string]$NewImageId = '',

  [ValidatePattern('^[0-9a-f]{64}$')]
  [string]$NewBinarySha = '',

  [ValidatePattern('^sha256:[0-9a-f]{64}$')]
  [string]$ExpectedBaseDigest = '',

  [ValidatePattern('^sha256:[0-9a-f]{64}$')]
  [string]$ImageId = '',

  # BuildImage only: target host profile. Default bwg; pass aliyun to derive
  # the identical fork image directly on Aliyun from an uploaded gzip binary
  # instead of relaying a ~108 MB docker-save tarball via the local machine.
  [ValidateSet('bwg', 'aliyun')]
  [string]$TargetProfile = 'bwg',

  # BuildImage only: require the base digest to equal the currently running
  # target container's base digest (use when adding/changing overlays on the
  # same tag).
  [switch]$SameTagRebuild,

  # Generation file read for omitted values and written after a successful
  # -Apply (default outputs/cpa-generation-<tag>.json, rules in
  # scripts/lib/cpa_generation.ps1). This script never starts another step.
  [string]$GenerationFile = '',

  # SwapAliyun only: active model floor for readiness and regex for plugin version line.
  [ValidateRange(1, 200)]
  [int]$MinModels = 5,

  [ValidatePattern('^[A-Za-z0-9_.:=+\\* -]+$')]
  [string]$ExpectedPluginPattern = 'plugin registered plugin_id=workbuddy-provider .*version=1\.2\.2-hardened\.1',

  [switch]$Apply
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $repoRoot 'scripts/lib/project_environment.ps1')
. (Join-Path $repoRoot 'scripts/lib/cpa_generation.ps1')

# Generation file: a value passed on the command line wins, one that
# contradicts the file is refused, a value taken from the file is held to the
# parameter's own pattern. "Passed" means bound by the caller, not "non-empty":
# -Overlays defaults to the production overlay identity, and reading that
# default as the operator's statement would refuse every omitted value.
# Resolved before anything is derived from the tag or the overlay identity.
$bound = $PSBoundParameters
if ($Action -ne 'BuildImage' -and $bound.ContainsKey('TargetProfile')) {
  throw 'REFUSE -TargetProfile applies only to -Action BuildImage.'
}
$generationPath = Get-CpaGenerationPath -RepoRoot $repoRoot -Explicit (Get-CpaBoundValue -Bound $bound -Name GenerationFile) -UpstreamTag $UpstreamTag
$generation = Read-CpaGeneration -Path $generationPath
$remotePathPattern = '^/var/tmp/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*(?:/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)*$'
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$UpstreamTag) -ParamName UpstreamTag -Name 'upstream_tag' -Pattern '^v[0-9]+\.[0-9]+\.[0-9]+$'
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$UpstreamCommit) -ParamName UpstreamCommit -Name 'upstream_commit' -Pattern '^[0-9a-f]{40}$'
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$Overlays) -ParamName Overlays -Name 'overlays' -Pattern '^[a-z0-9]+(?:[+-][a-z0-9]+)*$'
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$BinarySha256) -ParamName BinarySha256 -Name 'binary_sha256' -Pattern '^[0-9a-f]{64}$'
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$NewBinarySha) -ParamName NewBinarySha -Name 'binary_sha256' -Pattern '^[0-9a-f]{64}$'
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$PatchSha256) -ParamName PatchSha256 -Name 'patch_sha256' -Pattern '^[0-9a-f]{64}$'
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$RemoteBinaryPath) -ParamName RemoteBinaryPath -Name 'remote_binary_path' -Pattern $remotePathPattern
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$RemoteStageDir) -ParamName RemoteStageDir -Name 'remote_dir' -Pattern $remotePathPattern
$aliyunBuiltImageId = if ($Action -eq 'SwapAliyun') { Get-CpaGenerationField -Generation $generation -Name 'aliyun_build.image_id' } else { $null }
if ($aliyunBuiltImageId) {
  Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$NewImageId) -ParamName NewImageId -Name 'aliyun_build.image_id' -Pattern '^sha256:[0-9a-f]{64}$'
} else {
  Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$NewImageId) -ParamName NewImageId -Name 'image_id' -Pattern '^sha256:[0-9a-f]{64}$'
}
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$ImageId) -ParamName ImageId -Name 'image_id' -Pattern '^sha256:[0-9a-f]{64}$'
Update-CpaGenerationValue -Generation $generation -Bound $bound -Variable ([ref]$ExpectedBaseDigest) -ParamName ExpectedBaseDigest -Name 'base_digest' -Pattern '^sha256:[0-9a-f]{64}$'
# The old values describe production, not the generation: an explicit one is
# the operator's statement, and the payload verifies it against the live host.
# The file only supplies a default, from the snapshot BuildImage took of the
# target host (aliyun_running when SwapAliyun followed a direct Aliyun build,
# otherwise bwg_running). Assign only an existing field: writing to a parameter
# variable re-runs its ValidatePattern in PowerShell 7, and $null would fail it.
$runningSection = if ($Action -eq 'SwapAliyun' -and (Get-CpaGenerationField -Generation $generation -Name 'aliyun_running.image_ref')) {
  'aliyun_running'
} else {
  'bwg_running'
}
$fileOldRef = Get-CpaGenerationField -Generation $generation -Name "$runningSection.image_ref"
if ($fileOldRef -and [string]::IsNullOrWhiteSpace($OldImageRef)) { $OldImageRef = $fileOldRef }
$fileOldId = Get-CpaGenerationField -Generation $generation -Name "$runningSection.image_id"
if ($fileOldId -and [string]::IsNullOrWhiteSpace($OldImageId)) { $OldImageId = $fileOldId }
$fileOldSha = Get-CpaGenerationField -Generation $generation -Name "$runningSection.binary_sha256"
if ($fileOldSha -and [string]::IsNullOrWhiteSpace($OldBinarySha)) { $OldBinarySha = $fileOldSha }

$mode = if ($Apply) { 'apply' } else { 'dry-run' }
$imageSuffix = $Overlays.Replace('+', '-')
$derivedImageRef = if ([string]::IsNullOrWhiteSpace($NewImageRef)) {
  "cli-proxy-api-fork:${UpstreamTag}-${imageSuffix}"
} else {
  $NewImageRef
}
$compactTag = $UpstreamTag.Replace('.', '')
# The image tag is derived from the tag and the overlay identity; a file that
# records another ref for this pair is not about this generation. An explicitly
# bound -NewImageRef stays the operator's choice, as before.
$fileImageRef = Get-CpaGenerationField -Generation $generation -Name 'image_ref'
if ($null -ne $fileImageRef -and -not $bound.ContainsKey('NewImageRef') -and $derivedImageRef -cne $fileImageRef) {
  throw "REFUSE the generation file records image_ref='$fileImageRef', but this tag and overlay derive '$derivedImageRef'."
}

function Require-Param {
  param([string]$Name, [string]$Value)
  if ([string]::IsNullOrWhiteSpace($Value)) {
    throw "REFUSE -Action $Action requires -$Name."
  }
}

$targetProfile = 'bwg'
$command = ''

switch ($Action) {
  'BuildImage' {
    Require-Param 'BinarySha256' $BinarySha256
    Require-Param 'RemoteBinaryPath' $RemoteBinaryPath
    $sameTagFlag = if ($SameTagRebuild) { '1' } else { '0' }
    $targetProfile = $TargetProfile
    $buildRunningContainer = if ($TargetProfile -eq 'aliyun') { 'cli-proxy-api-cn' } else { 'cli-proxy-api' }
    $command = @'
set -Eeuo pipefail
umask 077
MODE='__MODE__'
UPSTREAM_TAG='__TAG__'
BINARY_SHA='__BINARY__'
FORK_BINARY_SRC='__REMOTE_BIN__'
IMAGE_SUFFIX='__SUFFIX__'
OVERLAYS='__OVERLAYS__'
SAME_TAG_REBUILD='__SAME_TAG__'
RUNNING_CONTAINER='__CONTAINER__'
STAGE="/var/tmp/cpa-${UPSTREAM_TAG}-image-build"
CONTEXT="$STAGE/image-context"
IMAGE='__IMAGE__'
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }

BASE_REF="eceasy/cli-proxy-api:${UPSTREAM_TAG}"
if ! docker image inspect "$BASE_REF" >/dev/null 2>&1; then
  log "PULL_BASE $BASE_REF"
  docker pull "$BASE_REF"
fi
BASE_DIGEST=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$BASE_REF" | sed -n 's/.*@\(sha256:[0-9a-f]*\)$/\1/p' | head -1)
[ -n "$BASE_DIGEST" ] || { log "BASE_DIGEST_UNRESOLVED"; exit 20; }
if [ "$SAME_TAG_REBUILD" = '1' ]; then
  RUNNING_BASE_DIGEST=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.base.digest"}}' "$(docker inspect --format '{{.Image}}' "$RUNNING_CONTAINER")" 2>/dev/null || true)
  if [ -n "$RUNNING_BASE_DIGEST" ] && [ "$RUNNING_BASE_DIGEST" != "$BASE_DIGEST" ]; then
    log "BASE_DIGEST_DRIFT running=$RUNNING_BASE_DIGEST local=$BASE_DIGEST"; exit 20
  fi
  log "BASE_DIGEST_OK $BASE_DIGEST base_matches_running=$([ -n "$RUNNING_BASE_DIGEST" ] && echo yes || echo unknown)"
else
  HUB_DIGEST=$(curl --fail --silent --max-time 30 "https://hub.docker.com/v2/repositories/eceasy/cli-proxy-api/tags/${UPSTREAM_TAG}" | python3 -c 'import json,sys; d=json.load(sys.stdin); r=d["digest"]; print(r if r.startswith("sha256:") else "sha256:"+r)' 2>/dev/null || true)
  if [ -n "$HUB_DIGEST" ] && [ "$HUB_DIGEST" != "$BASE_DIGEST" ]; then
    log "BASE_DIGEST_MISMATCH local=$BASE_DIGEST hub=$HUB_DIGEST"; exit 20
  fi
  log "BASE_DIGEST_OK $BASE_DIGEST"
fi

mkdir -m 700 -p "$CONTEXT"
[ -s "$FORK_BINARY_SRC" ] || { log "FORK_BINARY_MISSING src=$FORK_BINARY_SRC"; exit 20; }
GOT_SHA=$(sha256sum "$FORK_BINARY_SRC" | cut -d' ' -f1)
[ "$GOT_SHA" = "$BINARY_SHA" ] || { log "FORK_BINARY_SHA_MISMATCH got=$GOT_SHA want=$BINARY_SHA"; exit 20; }
log "FORK_BINARY_SHA_OK $GOT_SHA"

install -m 755 "$FORK_BINARY_SRC" "$CONTEXT/CLIProxyAPI-fork"
CANDIDATE="$CONTEXT/CLIProxyAPI-fork"

# Single throwaway container runs all three binary gates (GLIBC <= 2.36,
# bookworm help smoke, overlay version identity) to avoid 3x container startup.
PROBE_OUT=$(docker run --rm --entrypoint /bin/sh -v "$CANDIDATE":/x:ro "$BASE_REF" -c '
  g=$(ldd /x 2>/dev/null | grep -oE "GLIBC_2\.(3[7-9]|[4-9][0-9])[0-9.]*" | sort -u | tr "\n" " ")
  printf "GLIBC=%s\n" "$g"
  if /x -h >/dev/null 2>&1 || /x --help >/dev/null 2>&1; then
    printf "SMOKE=ok\n"
  else
    printf "SMOKE=fail\n"
  fi
  v=$( (/x --version 2>&1 || /x -v 2>&1 || true) | tr "\r\n" "  " )
  printf "VERSION=%s\n" "$v"
')
GLIBC_VIOLATIONS=$(printf '%s\n' "$PROBE_OUT" | sed -n 's/^GLIBC=//p' | sed 's/[[:space:]]*$//')
[ -z "$GLIBC_VIOLATIONS" ] || { log "GLIBC_SYMBOL_ABOVE_2_36 $GLIBC_VIOLATIONS"; exit 20; }
SMOKE_STATE=$(printf '%s\n' "$PROBE_OUT" | sed -n 's/^SMOKE=//p' | head -1)
[ "$SMOKE_STATE" = 'ok' ] || { log 'BOOKWORM_SMOKE_FAILED'; exit 20; }
log 'BOOKWORM_SMOKE_OK'

COMMIT_LINE=$(printf '%s\n' "$PROBE_OUT" | sed -n 's/^VERSION=//p')
case "$COMMIT_LINE" in
  *"$OVERLAYS"*) log "OVERLAY_IDENTITY_OK" ;;
  *) log "OVERLAY_IDENTITY_MISSING want=$OVERLAYS got=$(printf '%s' "$COMMIT_LINE" | head -c 300)"; exit 20 ;;
esac

cat >"$CONTEXT/Dockerfile" <<'DOCKER'
FROM @BASE_REF@@@BASE_DIGEST@
LABEL org.opencontainers.image.base.name="eceasy/cli-proxy-api" \
      org.opencontainers.image.base.digest="@BASE_DIGEST@" \
      org.opencontainers.image.derived-by="vps-ssh-launcher/scripts/cpa_fork_rollout.ps1" \
      org.opencontainers.image.fork-binary.sha256="@BINARY_SHA@" \
      org.opencontainers.image.upstream.tag="@UPSTREAM_TAG@" \
      org.opencontainers.image.fork.overlays="@OVERLAYS@" \
      org.opencontainers.image.build.site="local-wsl"
COPY --chmod=0755 CLIProxyAPI-fork /CLIProxyAPI/CLIProxyAPI
DOCKER
sed -i "s|@BASE_REF@|$BASE_REF|g; s|@BASE_DIGEST@|$BASE_DIGEST|g; s|@BINARY_SHA@|$BINARY_SHA|g; s|@UPSTREAM_TAG@|$UPSTREAM_TAG|g; s|@OVERLAYS@|$OVERLAYS|g" "$CONTEXT/Dockerfile"
log "CONTEXT_READY image=$IMAGE"

if [ "$MODE" = dry-run ]; then
  log "DRY_RUN_OK would_build=$IMAGE base=$BASE_REF@$BASE_DIGEST binary=$BINARY_SHA"
  rm -rf --one-file-system "$STAGE"
  exit 0
fi

log "BUILD_BEGIN $IMAGE"
docker build --pull=false --no-cache --label "org.opencontainers.image.created=$(date -u +%FT%TZ)" -t "$IMAGE" "$CONTEXT"

V=$(mktemp -d /root/fork-image-stage-XXXXXXXX)
trap 'rm -rf --one-file-system -- "$V"' EXIT
cid2=$(docker create "$IMAGE")
docker cp "$cid2:/CLIProxyAPI/CLIProxyAPI" "$V/from-built"
docker rm "$cid2" >/dev/null
BUILT_SHA=$(sha256sum "$V/from-built" | cut -d' ' -f1)
[ "$BUILT_SHA" = "$BINARY_SHA" ] || { log "BUILT_BINARY_SHA_MISMATCH got=$BUILT_SHA"; exit 20; }
log "BUILT_BINARY_SHA_OK $BUILT_SHA"

IMAGE_ID=$(docker image inspect --format '{{.Id}}' "$IMAGE")
FORK_LABEL=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.fork-binary.sha256"}}' "$IMAGE")
OVERLAY_LABEL=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.fork.overlays"}}' "$IMAGE")
TAG_LABEL=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.upstream.tag"}}' "$IMAGE")
log "BUILD_OK image=$IMAGE image_id=$IMAGE_ID fork_label=$FORK_LABEL overlays=$OVERLAY_LABEL tag=$TAG_LABEL base=$BASE_DIGEST"
rm -rf --one-file-system "$STAGE"
'@
    $command = $command.
      Replace('__MODE__', $mode).
      Replace('__TAG__', $UpstreamTag).
      Replace('__BINARY__', $BinarySha256).
      Replace('__REMOTE_BIN__', $RemoteBinaryPath).
      Replace('__SUFFIX__', $imageSuffix).
      Replace('__OVERLAYS__', $Overlays).
      Replace('__SAME_TAG__', $sameTagFlag).
      Replace('__CONTAINER__', $buildRunningContainer).
      Replace('__IMAGE__', $derivedImageRef)
  }

  'SwapBwg' {
    Require-Param 'OldImageRef' $OldImageRef
    Require-Param 'OldImageId' $OldImageId
    Require-Param 'OldBinarySha' $OldBinarySha
    Require-Param 'NewImageId' $NewImageId
    Require-Param 'NewBinarySha' $NewBinarySha
    Require-Param 'ExpectedBaseDigest' $ExpectedBaseDigest
    Require-Param 'RemoteBinaryPath' $RemoteBinaryPath
    $targetProfile = 'bwg'
    $command = @'
set -Eeuo pipefail
umask 077
MODE='__MODE__'
DIR=/opt/cliproxyapi
CONTAINER=cli-proxy-api
CPA_BAN_LEDGER_DIR="${CPA_BAN_LEDGER_DIR:-/var/lib/vps-ssh-launcher/credential-ban-ledger}"
CPA_BAN_SIGNAL_PATTERN='invalid_grant|invalidated oauth token|TOS_VIOLATION|PERMISSION_DENIED|11140|account[ _](has[ _]been[ _])?(suspended|disabled|deactivated|restricted)|insufficient_quota|6008'
CPA_WB_PROBE_401_PATTERN='\[workbuddy\].*failover probe failed.*HTTP 401'
# A container recreate discards docker's log for the old container, and with
# it every per-credential ban signal the doctor's ==credential-ban-signals==
# section reads. Copy the signal lines out first: one file per container id,
# overwritten by a repeated harvest, so each container is counted exactly
# once. This block is pinned byte-identical across every recreate path.
harvest_credential_ban_signals() {
  local container="$1" id file
  id="$(docker inspect --format '{{.Id}}' "$container" 2>/dev/null)" || return 0
  [[ "$id" =~ ^[0-9a-f]{64}$ ]] || return 0
  mkdir -p "$CPA_BAN_LEDGER_DIR" 2>/dev/null || return 0
  chmod 700 "$CPA_BAN_LEDGER_DIR" 2>/dev/null || true
  file="$CPA_BAN_LEDGER_DIR/${id:0:12}.log"
  {
    docker logs -t "$container" 2>&1 | grep -E 'auth_file=' | grep -iE "$CPA_BAN_SIGNAL_PATTERN" || true
    docker logs -t "$container" 2>&1 | grep -iE "$CPA_WB_PROBE_401_PATTERN" || true
  } > "$file"
  [[ -s "$file" ]] || rm -f "$file"
  find "$CPA_BAN_LEDGER_DIR" -maxdepth 1 -name '*.log' -mtime +8 -delete 2>/dev/null || true
}
UPSTREAM_TAG='__TAG__'
OLD_IMAGE='__OLD_IMAGE__'
NEW_IMAGE='__NEW_IMAGE__'
OLD_ID='__OLD_ID__'
NEW_ID='__NEW_ID__'
OLD_BINARY_SHA='__OLD_SHA__'
NEW_BINARY_SHA='__NEW_SHA__'
EXPECTED_BASE_DIGEST='__BASE_DIGEST__'
NEW_BINARY='__REMOTE_BIN__'
OVERLAYS='__OVERLAYS__'
COMPOSE="$DIR/compose.yml"
CONTAINER_BIN=/CLIProxyAPI/CLIProxyAPI
TS=$(date -u +%Y%m%dT%H%M%S.%NZ)
BK="$DIR/backups/$TS-swap-to-${UPSTREAM_TAG}"

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
sha_of() { sha256sum "$1" | cut -d' ' -f1; }

wait_readiness() {
  local deadline=$((SECONDS + 120))
  while :; do
    if python3 "$DIR/cpa-health.py" readiness; then
      return 0
    fi
    [ "$SECONDS" -ge "$deadline" ] && return 1
    sleep 2
  done
}

compose_ref() {
  python3 - "$COMPOSE" <<'PY'
import re, sys
from pathlib import Path
text = Path(sys.argv[1]).read_text(encoding="utf-8")
matches = re.findall(r"(?m)^[ \t]*image:[ \t]*(\S+)[ \t]*$", text)
if len(matches) != 1:
    raise SystemExit("COMPOSE_IMAGE_DECLARATION_AMBIGUOUS")
print(matches[0])
PY
}

assert_lane_health() {
  local require_idle="$1"
  python3 - "$require_idle" <<'PY'
import json, sys, urllib.request
require_idle = sys.argv[1] == "1"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open("http://127.0.0.1:8318/healthz", timeout=5) as response:
    health = json.load(response)
if health.get("traffic_guard") != "/run/cpa-admission/requests.lock":
    raise SystemExit("TRAFFIC_GUARD_UNEXPECTED")
allowed_holds = {"antigravity-oauth": "account_restricted"}
for name, lane in health.get("lanes", {}).items():
    state = lane.get("state", {})
    hold = state.get("hold_reason")
    if hold is not None and allowed_holds.get(name) != hold:
        raise SystemExit("HOLD_PRESENT %s=%s" % (name, hold))
    if state.get("cooldown_active"):
        raise SystemExit("COOLDOWN_PRESENT %s=%s" % (name, state))
    if require_idle and (state.get("inflight", 0) or state.get("pending", 0)):
        raise SystemExit("QUEUE_NOT_IDLE %s=inflight:%s,pending:%s" % (name, state.get("inflight"), state.get("pending")))
print("LANE_HEALTH_OK idle_checked=%s" % require_idle)
PY
}

dump_auth_disabled_map() {
  python3 - "$DIR/auth" "$1" <<'PY'
import json, sys
from pathlib import Path
auth_dir = Path(sys.argv[1])
out_path = Path(sys.argv[2])
records = {}
for item in sorted(auth_dir.glob("*.json")):
    data = json.loads(item.read_text(encoding="utf-8"))
    records[item.name] = bool(data.get("disabled", False)) if isinstance(data, dict) else False
out_path.write_text(json.dumps(records, sort_keys=True), encoding="utf-8")
PY
}

exec 9>/run/vps-ssh-launcher-maintenance.lock
flock -w 60 -x 9 || { echo 'LOCK_BUSY'; exit 75; }

CONFIG_SHA=$(sha_of "$DIR/config.yaml")
CUR_REF=$(compose_ref)
[ "$CUR_REF" = "$OLD_IMAGE" ] || { log "COMPOSE_REF_UNEXPECTED got=$CUR_REF want=$OLD_IMAGE"; exit 10; }
CUR_ID=$(docker inspect --format '{{.Image}}' "$CONTAINER")
[ "$CUR_ID" = "$OLD_ID" ] || { log "CURRENT_IMAGE_UNEXPECTED got=$CUR_ID want=$OLD_ID"; exit 10; }
TAG_ID=$(docker image inspect --format '{{.Id}}' "$NEW_IMAGE")
[ "$TAG_ID" = "$NEW_ID" ] || { log "TARGET_TAG_UNEXPECTED got=$TAG_ID want=$NEW_ID"; exit 10; }
docker image inspect "$OLD_ID" >/dev/null || { log 'OLD_IMAGE_MISSING'; exit 10; }
docker image inspect "$NEW_ID" >/dev/null || { log 'NEW_IMAGE_MISSING'; exit 10; }

NEW_BASE_DIGEST=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.base.digest"}}' "$NEW_ID")
FORK_LABEL=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.fork-binary.sha256"}}' "$NEW_ID")
OVERLAY_LABEL=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.fork.overlays"}}' "$NEW_ID")
TAG_LABEL=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.upstream.tag"}}' "$NEW_ID")
[ "$NEW_BASE_DIGEST" = "$EXPECTED_BASE_DIGEST" ] || { log "BASE_DIGEST_UNPINNED got=${NEW_BASE_DIGEST:-none} want=$EXPECTED_BASE_DIGEST"; exit 10; }
[ "$FORK_LABEL" = "$NEW_BINARY_SHA" ] || { log "FORK_LABEL_MISMATCH got=${FORK_LABEL:-none}"; exit 10; }
[ "$OVERLAY_LABEL" = "$OVERLAYS" ] || { log "OVERLAY_LABEL_MISMATCH got=${OVERLAY_LABEL:-none}"; exit 10; }
[ "$TAG_LABEL" = "$UPSTREAM_TAG" ] || { log "UPSTREAM_TAG_LABEL_MISMATCH got=${TAG_LABEL:-none}"; exit 10; }
[ -s "$NEW_BINARY" ] && [ "$(sha_of "$NEW_BINARY")" = "$NEW_BINARY_SHA" ] || { log 'CANDIDATE_BINARY_MISSING_OR_MISMATCHED'; exit 10; }
[ "$(docker exec "$CONTAINER" sha256sum "$CONTAINER_BIN" | cut -d' ' -f1)" = "$OLD_BINARY_SHA" ] || { log 'LIVE_BINARY_BASELINE_MISMATCH'; exit 10; }
free_kib=$(df -Pk "$DIR" | awk 'NR==2{print $4}')
[ "$free_kib" -ge 2097152 ] || { log "DISK_LOW free_kib=$free_kib"; exit 10; }
assert_lane_health 0
wait_readiness || { log 'PREFLIGHT_READINESS_FAILED'; exit 10; }
log "PREFLIGHT_OK mode=$MODE current=$CUR_REF current_id=$CUR_ID target=$NEW_IMAGE target_id=$NEW_ID binary=${OLD_BINARY_SHA:0:8}->${NEW_BINARY_SHA:0:8} base=${NEW_BASE_DIGEST:0:19}"

if [ "$MODE" = 'dry-run' ]; then
  log 'DRY_RUN_OK no_files_or_containers_changed'
  exit 0
fi

mkdir -m 700 "$BK"
cp -a "$COMPOSE" "$DIR/config.yaml" "$BK/"
printf '%s\n' "$OLD_ID" >"$BK/image-id"
printf '%s\n' "$OLD_IMAGE" >"$BK/image-ref"
printf '%s\n' "$NEW_ID" >"$BK/target-image-id"
printf '%s\n' "$OLD_BINARY_SHA" >"$BK/old-binary-sha"
sha256sum "$DIR"/auth/*.json >"$BK/credentials.sha256" 2>/dev/null || true
dump_auth_disabled_map "$BK/auth-disabled-pre.json"
chmod 600 "$BK"/*
cmp -s "$BK/compose.yml" "$COMPOSE" || { log 'BACKUP_COMPOSE_DIFFERS'; exit 10; }
cmp -s "$BK/config.yaml" "$DIR/config.yaml" || { log 'BACKUP_CONFIG_DIFFERS'; exit 10; }
log "BACKUP_READY dir=$BK"

MUTATED=0
SUCCESS=0
ROLLED_BACK=0
rollback() {
  local rc=$?
  trap '' EXIT ERR HUP INT TERM
  [ "$SUCCESS" = 1 ] && exit 0
  if [ "$MUTATED" = 1 ] && [ "$ROLLED_BACK" = 0 ]; then
    ROLLED_BACK=1
    log "ROLLBACK_BEGIN rc=$rc"
    cp -a "$BK/compose.yml" "$COMPOSE.rollback"
    mv -f "$COMPOSE.rollback" "$COMPOSE"
    harvest_credential_ban_signals "$CONTAINER"
    (cd "$DIR" && docker compose up -d --force-recreate --pull never) || log 'ROLLBACK_RECREATE_FAILED'
    if [ "$(docker inspect --format '{{.Image}}' "$CONTAINER" 2>/dev/null || true)" = "$OLD_ID" ]; then
      log 'ROLLBACK_IMAGE_ID_OK'
    else
      log 'ROLLBACK_IMAGE_ID_FAILED'
    fi
    wait_readiness && log 'ROLLBACK_READINESS_OK' || log 'ROLLBACK_READINESS_FAILED'
    log "ROLLBACK_DONE backup=$BK"
  fi
  [ "$rc" = 0 ] && rc=1
  exit "$rc"
}
trap rollback EXIT
trap 'exit $?' ERR
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

exec 8</run/cpa-admission/requests.lock
flock -w 120 -x 8 || { log 'DRAIN_TIMEOUT'; exit 30; }
log 'DRAIN_OK'
assert_lane_health 1

MUTATED=1
python3 - "$COMPOSE" "$OLD_IMAGE" "$NEW_IMAGE" <<'PY'
import os, re, sys
from pathlib import Path
path = Path(sys.argv[1])
old = sys.argv[2]
new = sys.argv[3]
text = path.read_text(encoding="utf-8")
pattern = r"(?m)^([ \t]*image:[ \t]*)" + re.escape(old) + r"([ \t]*)$"
text, count = re.subn(pattern, r"\g<1>" + new + r"\g<2>", text)
if count != 1:
    raise SystemExit("COMPOSE_REPLACEMENT_COUNT=%d" % count)
temporary = path.with_suffix(".yml.new")
temporary.write_text(text, encoding="utf-8")
os.chmod(temporary, path.stat().st_mode & 0o777)
os.replace(temporary, path)
PY
(cd "$DIR" && docker compose config --quiet)
harvest_credential_ban_signals "$CONTAINER"
PRE_RESTART_TS=$(date -u -d '2 seconds ago' +%FT%TZ)
(cd "$DIR" && docker compose up -d --force-recreate --pull never)

RUNNING_ID=$(docker inspect --format '{{.Image}}' "$CONTAINER")
[ "$RUNNING_ID" = "$NEW_ID" ] || { log "IMAGE_ID_MISMATCH got=$RUNNING_ID"; exit 10; }
log "IMAGE_ID_READBACK_OK $RUNNING_ID"

START_LOG=''
VERSION_OK=0
for _ in $(seq 1 30); do
  START_LOG=$(docker logs --since "$PRE_RESTART_TS" "$CONTAINER" 2>&1 || true)
  printf '%s\n' "$START_LOG" | grep -q "CLIProxyAPI Version: ${UPSTREAM_TAG}" && VERSION_OK=1 || true
  [ "$VERSION_OK" = 1 ] && break
  sleep 1
done
[ "$VERSION_OK" = 1 ] || { log 'VERSION_LINE_MISSING'; printf '%s\n' "$START_LOG" | tail -20; exit 10; }
if printf '%s\n' "$START_LOG" | grep -q "$OVERLAYS"; then
  log 'OVERLAY_STAMP_SEEN'
else
  log 'OVERLAY_STAMP_NOT_IN_START_LOG (binary hash remains the authority)'
fi
if printf '%s\n' "$START_LOG" | grep -q "plugin registered plugin_id=workbuddy-ai-provider"; then
  log 'UNEXPECTED_INTL_PLUGIN_REGISTERED'
  exit 10
fi
if grep -Eiq 'panic:|fatal error:|failed to load|exec format error|CONFIG_LOAD_FAILED' <<< "$START_LOG"; then
  log 'START_LOG_FAULT_PATTERN'
  exit 10
fi
log "START_LOG_CLEAN version=${UPSTREAM_TAG} overlays=${OVERLAYS} workbuddy=delegated_disabled intl=closed_dark"

[ "$(docker exec "$CONTAINER" sha256sum "$CONTAINER_BIN" | cut -d' ' -f1)" = "$NEW_BINARY_SHA" ] || {
  log 'CONTAINER_BINARY_SHA_MISMATCH'
  exit 10
}
log "RUNTIME_BINARY_OK sha=$NEW_BINARY_SHA"
wait_readiness || { log 'READINESS_FAILED'; exit 10; }
log 'READINESS_OK'

[ "$(sha_of "$DIR/config.yaml")" = "$CONFIG_SHA" ] || { log 'CONFIG_SHA_DRIFT'; exit 10; }
dump_auth_disabled_map "$BK/auth-disabled-post.json"
cmp -s "$BK/auth-disabled-pre.json" "$BK/auth-disabled-post.json" || { log 'AUTH_DISABLED_SET_CHANGED'; exit 10; }
sha256sum "$DIR"/auth/*.json >"$BK/credentials-post.sha256" 2>/dev/null || true
if cmp -s "$BK/credentials.sha256" "$BK/credentials-post.sha256"; then
  log 'AUTH_BYTES_UNCHANGED'
else
  log 'AUTH_TOKEN_REFRESHED_SAFE disabled_set_unchanged=true'
fi
printf '%s\n' "$NEW_BINARY_SHA" >"$DIR/fork-binary.sha256"
chmod 600 "$DIR/fork-binary.sha256"
LANE_OK=0
for _ in $(seq 1 15); do
  if assert_lane_health 1 >/dev/null 2>&1; then LANE_OK=1; break; fi
  sleep 2
done
[ "$LANE_OK" = 1 ] || { log 'LANE_HEALTH_TIMEOUT'; exit 10; }
log 'LANE_STATE_DELTA=none'

flock -u 8
SUCCESS=1
log "SWAP_OK old=$OLD_IMAGE old_id=$OLD_ID new=$NEW_IMAGE new_id=$NEW_ID binary=$NEW_BINARY_SHA base=$NEW_BASE_DIGEST backup=$BK"
'@
    $command = $command.
      Replace('__MODE__', $mode).
      Replace('__TAG__', $UpstreamTag).
      Replace('__OLD_IMAGE__', $OldImageRef).
      Replace('__NEW_IMAGE__', $derivedImageRef).
      Replace('__OLD_ID__', $OldImageId).
      Replace('__NEW_ID__', $NewImageId).
      Replace('__OLD_SHA__', $OldBinarySha).
      Replace('__NEW_SHA__', $NewBinarySha).
      Replace('__BASE_DIGEST__', $ExpectedBaseDigest).
      Replace('__REMOTE_BIN__', $RemoteBinaryPath).
      Replace('__OVERLAYS__', $Overlays)
  }

  'SwapAliyun' {
    Require-Param 'OldImageRef' $OldImageRef
    Require-Param 'OldImageId' $OldImageId
    Require-Param 'OldBinarySha' $OldBinarySha
    Require-Param 'NewImageId' $NewImageId
    Require-Param 'NewBinarySha' $NewBinarySha
    $targetProfile = 'aliyun'
    $command = @'
set -Eeuo pipefail
umask 077
MODE='__MODE__'
DIR=/opt/cliproxyapi-cn
CONTAINER=cli-proxy-api-cn
CPA_BAN_LEDGER_DIR="${CPA_BAN_LEDGER_DIR:-/var/lib/vps-ssh-launcher/credential-ban-ledger}"
CPA_BAN_SIGNAL_PATTERN='invalid_grant|invalidated oauth token|TOS_VIOLATION|PERMISSION_DENIED|11140|account[ _](has[ _]been[ _])?(suspended|disabled|deactivated|restricted)|insufficient_quota|6008'
CPA_WB_PROBE_401_PATTERN='\[workbuddy\].*failover probe failed.*HTTP 401'
# A container recreate discards docker's log for the old container, and with
# it every per-credential ban signal the doctor's ==credential-ban-signals==
# section reads. Copy the signal lines out first: one file per container id,
# overwritten by a repeated harvest, so each container is counted exactly
# once. This block is pinned byte-identical across every recreate path.
harvest_credential_ban_signals() {
  local container="$1" id file
  id="$(docker inspect --format '{{.Id}}' "$container" 2>/dev/null)" || return 0
  [[ "$id" =~ ^[0-9a-f]{64}$ ]] || return 0
  mkdir -p "$CPA_BAN_LEDGER_DIR" 2>/dev/null || return 0
  chmod 700 "$CPA_BAN_LEDGER_DIR" 2>/dev/null || true
  file="$CPA_BAN_LEDGER_DIR/${id:0:12}.log"
  {
    docker logs -t "$container" 2>&1 | grep -E 'auth_file=' | grep -iE "$CPA_BAN_SIGNAL_PATTERN" || true
    docker logs -t "$container" 2>&1 | grep -iE "$CPA_WB_PROBE_401_PATTERN" || true
  } > "$file"
  [[ -s "$file" ]] || rm -f "$file"
  find "$CPA_BAN_LEDGER_DIR" -maxdepth 1 -name '*.log' -mtime +8 -delete 2>/dev/null || true
}
UPSTREAM_TAG='__TAG__'
OLD_IMAGE='__OLD_IMAGE__'
NEW_IMAGE='__NEW_IMAGE__'
OLD_ID='__OLD_ID__'
NEW_ID='__NEW_ID__'
OLD_BINARY_SHA='__OLD_SHA__'
NEW_BINARY_SHA='__NEW_SHA__'
MIN_MODELS='__MIN_MODELS__'
PLUGIN_PATTERN='__PLUGIN_PATTERN__'
COMPOSE="$DIR/compose.yml"
CONTAINER_BIN=/CLIProxyAPI/CLIProxyAPI
TS=$(date -u +%Y%m%dT%H%M%S.%NZ)
BK="$DIR/backups/$TS-swap-to-${UPSTREAM_TAG}"

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
sha_of() { sha256sum "$1" | cut -d' ' -f1; }

wait_readiness() {
  local deadline=$((SECONDS + 120))
  while :; do
    if python3 - "$MIN_MODELS" <<'PY'
import json, sys, urllib.request, yaml
from pathlib import Path
min_models = int(sys.argv[1])
cfg = yaml.safe_load(Path("/opt/cliproxyapi-cn/config.yaml").read_text(encoding="utf-8"))
api_key = cfg["access"]["api-keys"][0]
req = urllib.request.Request("http://127.0.0.1:8317/v1/models", headers={"Authorization": f"Bearer {api_key}"})
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open(req, timeout=5) as r:
    data = json.loads(r.read())
ids = [m["id"] for m in data.get("data", [])]
assert len(ids) >= min_models, f"models={len(ids)} want>={min_models}"
PY
    then
      return 0
    fi
    [ "$SECONDS" -ge "$deadline" ] && return 1
    sleep 2
  done
}

compose_ref() {
  python3 - "$COMPOSE" <<'PY'
import re, sys
from pathlib import Path
text = Path(sys.argv[1]).read_text(encoding="utf-8")
matches = re.findall(r"(?m)^[ \t]*image:[ \t]*(\S+)[ \t]*$", text)
if len(matches) != 1:
    raise SystemExit("COMPOSE_IMAGE_DECLARATION_AMBIGUOUS")
print(matches[0])
PY
}

get_traffic_guard() {
  python3 - <<'PY'
import json, urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open("http://127.0.0.1:8318/healthz", timeout=5) as r:
    print(json.load(r).get("traffic_guard", ""))
PY
}

assert_lane_health() {
  local require_idle="$1"
  python3 - "$require_idle" <<'PY'
import json, sys, urllib.request
require_idle = sys.argv[1] == "1"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open("http://127.0.0.1:8318/healthz", timeout=5) as response:
    health = json.load(response)
for name, lane in health.get("lanes", {}).items():
    state = lane.get("state", {})
    if state.get("hold_reason") is not None:
        raise SystemExit("HOLD_PRESENT %s=%s" % (name, state["hold_reason"]))
    if state.get("cooldown_active"):
        raise SystemExit("COOLDOWN_PRESENT %s=%s" % (name, state))
    if require_idle and (state.get("inflight", 0) or state.get("pending", 0)):
        raise SystemExit("QUEUE_NOT_IDLE %s=inflight:%s,pending:%s" % (name, state.get("inflight"), state.get("pending")))
print("LANE_HEALTH_OK idle_checked=%s" % require_idle)
PY
}

dump_auth_disabled_map() {
  python3 - "$DIR/auth" "$1" <<'PY'
import json, sys
from pathlib import Path
auth_dir = Path(sys.argv[1])
out_path = Path(sys.argv[2])
records = {}
for item in sorted(auth_dir.glob("*.json")):
    data = json.loads(item.read_text(encoding="utf-8"))
    records[item.name] = bool(data.get("disabled", False)) if isinstance(data, dict) else False
out_path.write_text(json.dumps(records, sort_keys=True), encoding="utf-8")
PY
}

exec 9>/run/vps-ssh-launcher-maintenance.lock
flock -w 60 -x 9 || { echo 'LOCK_BUSY'; exit 75; }

CONFIG_SHA=$(sha_of "$DIR/config.yaml")
CUR_REF=$(compose_ref)
[ "$CUR_REF" = "$OLD_IMAGE" ] || { log "COMPOSE_REF_UNEXPECTED got=$CUR_REF want=$OLD_IMAGE"; exit 10; }
CUR_ID=$(docker inspect --format '{{.Image}}' "$CONTAINER")
[ "$CUR_ID" = "$OLD_ID" ] || { log "CURRENT_IMAGE_UNEXPECTED got=$CUR_ID want=$OLD_ID"; exit 10; }
TAG_ID=$(docker image inspect --format '{{.Id}}' "$NEW_IMAGE")
[ "$TAG_ID" = "$NEW_ID" ] || { log "TARGET_TAG_UNEXPECTED got=$TAG_ID want=$NEW_ID"; exit 10; }
docker image inspect "$OLD_ID" >/dev/null || { log 'OLD_IMAGE_MISSING'; exit 10; }
docker image inspect "$NEW_ID" >/dev/null || { log 'NEW_IMAGE_MISSING'; exit 10; }
[ "$(docker exec "$CONTAINER" sha256sum "$CONTAINER_BIN" | cut -d' ' -f1)" = "$OLD_BINARY_SHA" ] || { log 'LIVE_BINARY_BASELINE_MISMATCH'; exit 10; }
TRAFFIC_GUARD=$(get_traffic_guard)
[ -n "$TRAFFIC_GUARD" ] && [ -e "$TRAFFIC_GUARD" ] || { log "TRAFFIC_GUARD_MISSING got=$TRAFFIC_GUARD"; exit 10; }
assert_lane_health 0
wait_readiness || { log 'PREFLIGHT_READINESS_FAILED'; exit 10; }
log "PREFLIGHT_OK mode=$MODE current=$CUR_REF current_id=$CUR_ID target=$NEW_IMAGE target_id=$NEW_ID binary=${OLD_BINARY_SHA:0:8}->${NEW_BINARY_SHA:0:8} min_models=$MIN_MODELS"

if [ "$MODE" = 'dry-run' ]; then
  log 'DRY_RUN_OK no_files_or_containers_changed'
  exit 0
fi

mkdir -m 700 -p "$BK"
cp -a "$COMPOSE" "$DIR/config.yaml" "$BK/"
printf '%s\n' "$OLD_ID" >"$BK/image-id"
printf '%s\n' "$OLD_IMAGE" >"$BK/image-ref"
printf '%s\n' "$NEW_ID" >"$BK/target-image-id"
printf '%s\n' "$OLD_BINARY_SHA" >"$BK/old-binary-sha"
sha256sum "$DIR"/auth/*.json >"$BK/credentials.sha256" 2>/dev/null || true
dump_auth_disabled_map "$BK/auth-disabled-pre.json"
chmod 600 "$BK"/*
log "BACKUP_READY dir=$BK"

MUTATED=0
SUCCESS=0
ROLLED_BACK=0
rollback() {
  local rc=$?
  trap '' EXIT ERR HUP INT TERM
  [ "$SUCCESS" = 1 ] && exit 0
  if [ "$MUTATED" = 1 ] && [ "$ROLLED_BACK" = 0 ]; then
    ROLLED_BACK=1
    log "ROLLBACK_BEGIN rc=$rc"
    cp -a "$BK/compose.yml" "$COMPOSE.rollback"
    mv -f "$COMPOSE.rollback" "$COMPOSE"
    harvest_credential_ban_signals "$CONTAINER"
    (cd "$DIR" && docker compose up -d --force-recreate --pull never) || log 'ROLLBACK_RECREATE_FAILED'
    wait_readiness && log 'ROLLBACK_READINESS_OK' || log 'ROLLBACK_READINESS_FAILED'
    log "ROLLBACK_DONE backup=$BK"
  fi
  [ "$rc" = 0 ] && rc=1
  exit "$rc"
}
trap rollback EXIT
trap 'exit $?' ERR
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

exec 8<"$TRAFFIC_GUARD"
flock -w 120 -x 8 || { log 'DRAIN_TIMEOUT'; exit 30; }
log 'DRAIN_OK'
assert_lane_health 1

MUTATED=1
python3 - "$COMPOSE" "$OLD_IMAGE" "$NEW_IMAGE" <<'PY'
import os, re, sys
from pathlib import Path
path = Path(sys.argv[1])
old = sys.argv[2]
new = sys.argv[3]
text = path.read_text(encoding="utf-8")
pattern = r"(?m)^([ \t]*image:[ \t]*)" + re.escape(old) + r"([ \t]*)$"
text, count = re.subn(pattern, r"\g<1>" + new + r"\g<2>", text)
if count != 1:
    raise SystemExit("COMPOSE_REPLACEMENT_COUNT=%d" % count)
temporary = path.with_suffix(".yml.new")
temporary.write_text(text, encoding="utf-8")
os.chmod(temporary, path.stat().st_mode & 0o777)
os.replace(temporary, path)
PY
(cd "$DIR" && docker compose config --quiet)
harvest_credential_ban_signals "$CONTAINER"
PRE_RESTART_TS=$(date -u -d '2 seconds ago' +%FT%TZ)
(cd "$DIR" && docker compose up -d --force-recreate --pull never)

RUNNING_ID=$(docker inspect --format '{{.Image}}' "$CONTAINER")
[ "$RUNNING_ID" = "$NEW_ID" ] || { log "IMAGE_ID_MISMATCH got=$RUNNING_ID"; exit 10; }
log "IMAGE_ID_READBACK_OK $RUNNING_ID"

START_LOG=''
VERSION_OK=0
PLUGIN_OK=0
for _ in $(seq 1 30); do
  START_LOG=$(docker logs --since "$PRE_RESTART_TS" "$CONTAINER" 2>&1 || true)
  grep -q "CLIProxyAPI Version: ${UPSTREAM_TAG}" <<< "$START_LOG" && VERSION_OK=1 || true
  grep -Eq "$PLUGIN_PATTERN" <<< "$START_LOG" && PLUGIN_OK=1 || true
  [ "$VERSION_OK" = 1 ] && [ "$PLUGIN_OK" = 1 ] && break
  sleep 1
done
[ "$VERSION_OK" = 1 ] || { log 'VERSION_LINE_MISSING'; printf '%s\n' "$START_LOG" | tail -20; exit 10; }
[ "$PLUGIN_OK" = 1 ] || { log 'PLUGIN_REGISTRATION_MISSING'; printf '%s\n' "$START_LOG" | tail -20; exit 10; }
if grep -Eiq 'panic:|fatal error:|failed to load|exec format error|CONFIG_LOAD_FAILED' <<< "$START_LOG"; then
  log 'START_LOG_FAULT_PATTERN'
  exit 10
fi
log "START_LOG_CLEAN version=${UPSTREAM_TAG} plugin_pattern_matched=true"

[ "$(docker exec "$CONTAINER" sha256sum "$CONTAINER_BIN" | cut -d' ' -f1)" = "$NEW_BINARY_SHA" ] || {
  log 'CONTAINER_BINARY_SHA_MISMATCH'
  exit 10
}
log "RUNTIME_BINARY_OK sha=$NEW_BINARY_SHA"
wait_readiness || { log 'READINESS_FAILED'; exit 10; }
log 'READINESS_OK'

[ "$(sha_of "$DIR/config.yaml")" = "$CONFIG_SHA" ] || { log 'CONFIG_SHA_DRIFT'; exit 10; }
dump_auth_disabled_map "$BK/auth-disabled-post.json"
cmp -s "$BK/auth-disabled-pre.json" "$BK/auth-disabled-post.json" || { log 'AUTH_DISABLED_SET_CHANGED'; exit 10; }
sha256sum "$DIR"/auth/*.json >"$BK/credentials-post.sha256" 2>/dev/null || true
if cmp -s "$BK/credentials.sha256" "$BK/credentials-post.sha256"; then
  log 'AUTH_BYTES_UNCHANGED'
else
  log 'AUTH_TOKEN_REFRESHED_SAFE disabled_set_unchanged=true'
fi
LANE_OK=0
for _ in $(seq 1 15); do
  if assert_lane_health 1 >/dev/null 2>&1; then LANE_OK=1; break; fi
  sleep 2
done
[ "$LANE_OK" = 1 ] || { log 'LANE_HEALTH_TIMEOUT'; exit 10; }
log 'LANE_STATE_DELTA=none'

flock -u 8
SUCCESS=1
log "SWAP_OK old=$OLD_IMAGE old_id=$OLD_ID new=$NEW_IMAGE new_id=$NEW_ID binary=$NEW_BINARY_SHA backup=$BK"
'@
    $command = $command.
      Replace('__MODE__', $mode).
      Replace('__TAG__', $UpstreamTag).
      Replace('__OLD_IMAGE__', $OldImageRef).
      Replace('__NEW_IMAGE__', $derivedImageRef).
      Replace('__OLD_ID__', $OldImageId).
      Replace('__NEW_ID__', $NewImageId).
      Replace('__OLD_SHA__', $OldBinarySha).
      Replace('__NEW_SHA__', $NewBinarySha).
      Replace('__MIN_MODELS__', [string]$MinModels).
      Replace('__PLUGIN_PATTERN__', $ExpectedPluginPattern)
  }

  'ArchiveProvenance' {
    Require-Param 'UpstreamCommit' $UpstreamCommit
    Require-Param 'ImageId' $ImageId
    Require-Param 'BinarySha256' $BinarySha256
    Require-Param 'PatchSha256' $PatchSha256
    Require-Param 'RemoteStageDir' $RemoteStageDir
    $targetProfile = 'bwg'
    $binName = "CLIProxyAPI-$($UpstreamTag.TrimStart('v'))-$imageSuffix"
    $patchName = "cpa-${UpstreamTag}-${imageSuffix}.patch"
    $command = @'
set -Eeuo pipefail
umask 077
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
MODE='__MODE__'
PROV='/root/cpa-__COMPACT_TAG__-fork-provenance'
STAGE='__STAGE__'
BIN_NAME='__BIN_NAME__'
PATCH_NAME='__PATCH_NAME__'
PATCH_SHA='__PATCH_SHA__'
UPSTREAM_TAG='__TAG__'
UPSTREAM_COMMIT='__COMMIT__'
WANT_IMAGE_ID='__IMAGE_ID__'
WANT_BIN='__BINARY__'

LIVE_ID=$(docker inspect --format '{{.Image}}' cli-proxy-api)
[ "$LIVE_ID" = "$WANT_IMAGE_ID" ] || { log "LIVE_IMAGE_ID_UNEXPECTED $LIVE_ID"; exit 20; }
[ ! -e "$PROV" ] || { log "PROVENANCE_DIR_EXISTS $PROV"; exit 20; }
[ -s "$STAGE/overlay-input" ] || { log PATCH_MISSING; exit 20; }
[ "$(sha256sum "$STAGE/overlay-input" | cut -d' ' -f1)" = "$PATCH_SHA" ] || { log PATCH_SHA_UNEXPECTED; exit 20; }
[ -s "$STAGE/$BIN_NAME" ] || { log BINARY_MISSING; exit 20; }
BIN_SHA=$(sha256sum "$STAGE/$BIN_NAME" | cut -d' ' -f1)
[ "$BIN_SHA" = "$WANT_BIN" ] || { log "BINARY_SHA_UNEXPECTED $BIN_SHA"; exit 20; }
[ -s "$STAGE/build-manifest.json" ] || { log MANIFEST_MISSING; exit 20; }
grep -q "\"binary_sha256\": \"$WANT_BIN\"" "$STAGE/build-manifest.json" || { log MANIFEST_BINARY_MISMATCH; exit 20; }
grep -q "\"upstream_commit\": \"$UPSTREAM_COMMIT\"" "$STAGE/build-manifest.json" || { log MANIFEST_COMMIT_MISMATCH; exit 20; }

if [ "$MODE" = 'dry-run' ]; then
  log "DRY_RUN_OK would_archive=$PROV from=$STAGE"
  exit 0
fi

mkdir -m 700 -p "$PROV"
cp "$STAGE/overlay-input" "$PROV/$PATCH_NAME"
cp "$STAGE/build-manifest.json" "$PROV/build-manifest.json"
chmod 600 "$PROV/$PATCH_NAME" "$PROV/build-manifest.json"
( cd "$PROV" && sha256sum "$PATCH_NAME" build-manifest.json >SHA256SUMS )
chmod 600 "$PROV/SHA256SUMS"
log "PROVENANCE_FILES $(ls -la "$PROV" | tail -n +2 | wc -l)"
sed 's/^/ARCHIVED_SHA /' "$PROV/SHA256SUMS"
cat "$PROV/build-manifest.json"

rm -rf --one-file-system "$STAGE"
log CLEANUP_DONE
df -h / | tail -1
docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep "$UPSTREAM_TAG" || true
echo PROVENANCE_OK
'@
    $command = $command.
      Replace('__MODE__', $mode).
      Replace('__COMPACT_TAG__', $compactTag).
      Replace('__STAGE__', $RemoteStageDir).
      Replace('__BIN_NAME__', $binName).
      Replace('__PATCH_NAME__', $patchName).
      Replace('__PATCH_SHA__', $PatchSha256).
      Replace('__TAG__', $UpstreamTag).
      Replace('__COMMIT__', $UpstreamCommit).
      Replace('__IMAGE_ID__', $ImageId).
      Replace('__BINARY__', $BinarySha256)
  }
}

if ($command -match '__[A-Z_]{3,}__') {
  throw 'REFUSE unfilled template placeholder in rollout payload.'
}

$python = Resolve-ProjectPython -ProjectRoot $repoRoot
$config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot
Invoke-LauncherRemoteCommand -Python $python -ProjectRoot $repoRoot -Config $config -Profile $targetProfile -Command $command -IdleTimeoutSeconds 300 -HardTimeoutSeconds 900

# The generation file only gains values after the host confirmed the step, and
# nothing here starts another step: the next one stays a separate invocation
# with its own dry-run. The snapshots are read-only docker/find queries.
$snapshotContainer = if ($TargetProfile -eq 'aliyun') { 'cli-proxy-api-cn' } else { 'cli-proxy-api' }
$imageSnapshot = (@(
  'set -Eeuo pipefail'
  ('docker image inspect --format ''{{.Id}}'' ' + $derivedImageRef)
  ('docker image inspect --format ''{{index .Config.Labels "org.opencontainers.image.base.digest"}}'' ' + $derivedImageRef)
  ('docker inspect --format ''{{.Config.Image}}'' ' + $snapshotContainer)
  ('docker inspect --format ''{{.Image}}'' ' + $snapshotContainer)
  ('docker exec ' + $snapshotContainer + ' sha256sum /CLIProxyAPI/CLIProxyAPI | cut -d'' '' -f1')
) -join "`n")
$bwgBackupSnapshot = 'find /opt/cliproxyapi/backups -maxdepth 1 -name ''*-swap-to-' + $UpstreamTag + ''' -printf ''%p\n'' | sort | tail -n 1'
$aliyunBackupSnapshot = 'find /opt/cliproxyapi-cn/backups -maxdepth 1 -name ''*-swap-to-' + $UpstreamTag + ''' -printf ''%p\n'' | sort | tail -n 1'
if ($Apply) {
  $now = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
  switch ($Action) {
    'BuildImage' {
      $snapshot = Invoke-LauncherRemoteCommand -Python $python -ProjectRoot $repoRoot -Config $config -Profile $TargetProfile -Command $imageSnapshot -IdleTimeoutSeconds 60 -HardTimeoutSeconds 180 -CaptureOutput
      $fields = $null
      if ($snapshot.ExitCode -eq 0) {
        try {
          $fields = ConvertTo-CpaBuildSnapshotFields -Lines $snapshot.Lines -ImageRef $derivedImageRef -Now $now -TargetProfile $TargetProfile
        } catch {
          Write-Warning "GENERATION_NOT_RECORDED: $($_.Exception.Message)"
        }
      } else {
        Write-Warning "GENERATION_NOT_RECORDED: the post-build snapshot on $TargetProfile exited $($snapshot.ExitCode)."
      }
      if ($fields) {
        Write-CpaGeneration -Path $generationPath -Fields $fields
        Write-Host "==> generation recorded: $generationPath"
      } else {
        Write-Warning 'Pass -NewImageId, -NewBinarySha, -ExpectedBaseDigest and the old values explicitly to the next step.'
      }
    }
    'SwapBwg' {
      $snapshot = Invoke-LauncherRemoteCommand -Python $python -ProjectRoot $repoRoot -Config $config -Profile bwg -Command $bwgBackupSnapshot -IdleTimeoutSeconds 60 -HardTimeoutSeconds 120 -CaptureOutput
      $backup = if ($snapshot.ExitCode -eq 0) { ConvertTo-CpaBackupDir -Lines $snapshot.Lines -BackupsDir '/opt/cliproxyapi/backups' -UpstreamTag $UpstreamTag } else { '' }
      Write-CpaGeneration -Path $generationPath -Fields @{
        bwg_swap = @{
          old_image_ref = $OldImageRef
          old_image_id = $OldImageId
          old_binary_sha = $OldBinarySha
          new_image_ref = $derivedImageRef
          new_image_id = $NewImageId
          new_binary_sha = $NewBinarySha
          base_digest = $ExpectedBaseDigest
          backup_dir = $backup
          swapped_at = $now
        }
      }
      Write-Host "==> generation recorded: $generationPath"
    }
    'SwapAliyun' {
      $snapshot = Invoke-LauncherRemoteCommand -Python $python -ProjectRoot $repoRoot -Config $config -Profile aliyun -Command $aliyunBackupSnapshot -IdleTimeoutSeconds 60 -HardTimeoutSeconds 120 -CaptureOutput
      $backup = if ($snapshot.ExitCode -eq 0) { ConvertTo-CpaBackupDir -Lines $snapshot.Lines -BackupsDir '/opt/cliproxyapi-cn/backups' -UpstreamTag $UpstreamTag } else { '' }
      Write-CpaGeneration -Path $generationPath -Fields @{
        aliyun_swap = @{
          old_image_ref = $OldImageRef
          old_image_id = $OldImageId
          old_binary_sha = $OldBinarySha
          new_image_ref = $derivedImageRef
          new_image_id = $NewImageId
          new_binary_sha = $NewBinarySha
          backup_dir = $backup
          swapped_at = $now
        }
      }
      Write-Host "==> generation recorded: $generationPath"
    }
    'ArchiveProvenance' {
      Write-CpaGeneration -Path $generationPath -Fields @{
        provenance = @{
          dir = "/root/cpa-$compactTag-fork-provenance"
          archived_at = $now
        }
      }
      Write-Host "==> generation recorded: $generationPath"
    }
  }
}
