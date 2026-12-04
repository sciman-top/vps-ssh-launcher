#requires -Version 7
# BWG WorkBuddy CN plugin single-piece swap 0.21.41 -> 1.0.2 on the running
# v8.1.15 generation. Container recreation only (image/config unchanged).
# Drain-locked, rollback-armed. Template: plugin-041-swap-transaction.
param(
  [Parameter(Mandatory = $true)]
  [ValidatePattern('^sha256:[0-9a-f]{64}$')]
  [string]$ImageId,
  [Parameter(Mandatory = $true)]
  [ValidatePattern('^[0-9a-f]{64}$')]
  [string]$NewSoSha,
  [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. (Join-Path $repoRoot 'scripts/lib/project_environment.ps1')
$python = Resolve-ProjectPython -ProjectRoot $repoRoot
$config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot
$mode = if ($DryRun) { 'dry-run' } else { 'apply' }

$command = @'
set -Eeuo pipefail
umask 077
MODE='__MODE__'
DIR=/opt/cliproxyapi
CONTAINER=cli-proxy-api
IMAGE_REF='cli-proxy-api-fork:v8.1.15-daily-cap'
IMAGE_ID='__IMAGEID__'
OLD_SO_SHA='70b71b2341c4270ce907c6271352dddbbdaba8fc1bdf718fe1619c3e3a19a7c9'
NEW_SO_SHA='__NEWSOSHA__'
NEW_SO_SRC=/root/cpa-v8115-build/plugin/workbuddy-provider.so
WB_PLUGIN="$DIR/plugins/workbuddy-provider.so"
WB_INTL_PLUGIN="$DIR/plugins/workbuddy-ai-provider.so"
COMPOSE="$DIR/compose.yml"
TS=$(date -u +%Y%m%dT%H%M%S.%NZ)
BK="$DIR/backups/$TS-plugin-0.21.41-to-1.0.2"

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
sha_of() { sha256sum "$1" | cut -d' ' -f1; }

wait_readiness() {
  local deadline=$((SECONDS + 120))
  while :; do
    if python3 "$DIR/cpa-health.py" readiness; then return 0; fi
    [ "$SECONDS" -ge "$deadline" ] && return 1
    sleep 2
  done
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
        raise SystemExit("QUEUE_NOT_IDLE %s" % name)
print("LANE_HEALTH_OK idle_checked=%s" % require_idle)
PY
}

exec 9>/run/vps-ssh-launcher-maintenance.lock
flock -w 60 -x 9 || { echo 'LOCK_BUSY'; exit 75; }

CONFIG_SHA=$(sha_of "$DIR/config.yaml")
CUR_REF=$(docker inspect --format '{{.Config.Image}}' "$CONTAINER")
[ "$CUR_REF" = "$IMAGE_REF" ] || { log "IMAGE_REF_UNEXPECTED got=$CUR_REF"; exit 10; }
CUR_ID=$(docker inspect --format '{{.Image}}' "$CONTAINER")
[ "$CUR_ID" = "$IMAGE_ID" ] || { log "IMAGE_ID_UNEXPECTED got=$CUR_ID"; exit 10; }
[ -s "$NEW_SO_SRC" ] && [ "$(sha_of "$NEW_SO_SRC")" = "$NEW_SO_SHA" ] || { log 'CANDIDATE_SO_MISSING_OR_MISMATCHED'; exit 10; }
[ "$(sha_of "$WB_PLUGIN")" = "$OLD_SO_SHA" ] || { log 'WB_PLUGIN_BASELINE_MISMATCH'; exit 10; }
[ ! -e "$WB_INTL_PLUGIN" ] || { log 'WB_INTL_PLUGIN_PRESENT_UNEXPECTED'; exit 10; }
[ "$(sha_of "$DIR/config.yaml")" = "$CONFIG_SHA" ] || { log 'CONFIG_BASELINE_MISMATCH'; exit 10; }
assert_lane_health 0
wait_readiness || { log 'PREFLIGHT_READINESS_FAILED'; exit 10; }
MODELS_BEFORE=$(curl --silent --max-time 20 -H "Authorization: Bearer $(python3 -c 'import yaml,pathlib;print(yaml.safe_load(pathlib.Path("/opt/cliproxyapi/config.yaml").read_text())["access"]["api-keys"][0])')" http://127.0.0.1:8318/v1/models | python3 -c 'import json,sys; print(",".join(sorted(str(m.get("id")) for m in json.load(sys.stdin).get("data", []))))')
log "PREFLIGHT_OK mode=$MODE plugin=${OLD_SO_SHA:0:8}->${NEW_SO_SHA:0:8} models_before_count=$(printf '%s' "$MODELS_BEFORE" | tr ',' '\n' | grep -c .)"

if [ "$MODE" = 'dry-run' ]; then
  log 'DRY_RUN_OK no_files_or_containers_changed'
  exit 0
fi

mkdir -m 700 "$BK"
cp -a "$WB_PLUGIN" "$BK/"
printf '%s\n' "$OLD_SO_SHA" >"$BK/old-plugin-sha"
printf '%s\n' "$NEW_SO_SHA" >"$BK/new-plugin-sha"
printf '%s\n' "$MODELS_BEFORE" >"$BK/models-before.txt"
chmod 600 "$BK"/*
cmp -s "$BK/workbuddy-provider.so" "$WB_PLUGIN" || { log 'BACKUP_PLUGIN_DIFFERS'; exit 10; }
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
    cp -a "$BK/workbuddy-provider.so" "$DIR/plugins/.workbuddy-provider.so.rollback"
    mv -f "$DIR/plugins/.workbuddy-provider.so.rollback" "$WB_PLUGIN"
    (cd "$DIR" && docker compose up -d --force-recreate --pull never) || log 'ROLLBACK_RECREATE_FAILED'
    [ "$(sha_of "$WB_PLUGIN")" = "$OLD_SO_SHA" ] && log 'ROLLBACK_PLUGIN_SHA_OK' || log 'ROLLBACK_PLUGIN_SHA_FAILED'
    wait_readiness && log 'ROLLBACK_READINESS_OK' || log 'ROLLBACK_READINESS_FAILED'
    log "ROLLBACK_DONE backup=$BK"
  fi
  [ "$rc" = 0 ] && rc=1
  exit "$rc"
}
trap rollback EXIT
trap 'exit $?' ERR HUP INT TERM

exec 8</run/cpa-admission/requests.lock
flock -w 120 -x 8 || { log 'DRAIN_TIMEOUT'; exit 30; }
log 'DRAIN_OK'
assert_lane_health 1

MUTATED=1
install -m 755 "$NEW_SO_SRC" "$DIR/plugins/.workbuddy-provider.so.new"
mv -f "$DIR/plugins/.workbuddy-provider.so.new" "$WB_PLUGIN"
[ "$(sha_of "$WB_PLUGIN")" = "$NEW_SO_SHA" ] || { log 'PLUGIN_INSTALL_SHA_MISMATCH'; exit 10; }
log "PLUGIN_INSTALLED sha=$NEW_SO_SHA"
PRE_RESTART_TS=$(date -u -d '2 seconds ago' +%FT%TZ)
(cd "$DIR" && docker compose up -d --force-recreate --pull never)
RUNNING_ID=$(docker inspect --format '{{.Image}}' "$CONTAINER")
[ "$RUNNING_ID" = "$IMAGE_ID" ] || { log "IMAGE_ID_MISMATCH got=$RUNNING_ID"; exit 10; }

PLUGIN_OK=0
START_LOG=''
for _ in $(seq 1 30); do
  START_LOG=$(docker logs --since "$PRE_RESTART_TS" "$CONTAINER" 2>&1 || true)
  printf '%s\n' "$START_LOG" | grep -q "plugin registered plugin_id=workbuddy-provider .*version=1.0.2" && PLUGIN_OK=1 || true
  [ "$PLUGIN_OK" = 1 ] && break
  sleep 1
done
[ "$PLUGIN_OK" = 1 ] || { log 'PLUGIN_REGISTRATION_MISSING'; printf '%s\n' "$START_LOG" | tail -20; exit 10; }
if printf '%s\n' "$START_LOG" | grep -q "plugin registered plugin_id=workbuddy-ai-provider"; then
  log 'UNEXPECTED_INTL_PLUGIN_REGISTERED'; exit 10
fi
if printf '%s\n' "$START_LOG" | grep -Eiq 'panic:|fatal error:|failed to load|exec format error|CONFIG_LOAD_FAILED'; then
  log 'START_LOG_FAULT_PATTERN'; exit 10
fi
log 'START_LOG_CLEAN plugin=workbuddy-provider:1.0.2 intl=closed_dark'
wait_readiness || { log 'READINESS_FAILED'; exit 10; }
log 'READINESS_OK'

[ "$(sha_of "$DIR/config.yaml")" = "$CONFIG_SHA" ] || { log 'CONFIG_SHA_DRIFT'; exit 10; }
[ "$(sha_of "$WB_PLUGIN")" = "$NEW_SO_SHA" ] || { log 'WB_PLUGIN_SHA_DRIFT'; exit 10; }
[ ! -e "$WB_INTL_PLUGIN" ] || { log 'WB_INTL_PLUGIN_APPEARED'; exit 10; }
# The catalog is read only after the drain lock is released: admission answers
# maintenance_in_progress to /v1/models while the lock is held (2026-12-04).
flock -u 8
sleep 2
MODELS_AFTER=$(curl --silent --max-time 20 -H "Authorization: Bearer $(python3 -c 'import yaml,pathlib;print(yaml.safe_load(pathlib.Path("/opt/cliproxyapi/config.yaml").read_text())["access"]["api-keys"][0])')" http://127.0.0.1:8318/v1/models | python3 -c 'import json,sys; print(",".join(sorted(str(m.get("id")) for m in json.load(sys.stdin).get("data", []))))')
if [ "$MODELS_AFTER" = "$MODELS_BEFORE" ]; then
  log "MODEL_CATALOG_UNCHANGED count=$(printf '%s' "$MODELS_AFTER" | tr ',' '\n' | grep -c .)"
else
  log "MODEL_CATALOG_CHANGED before=$MODELS_BEFORE after=$MODELS_AFTER"
  exit 10
fi
LANE_OK=0
for _ in $(seq 1 15); do
  if assert_lane_health 1 >/dev/null 2>&1; then LANE_OK=1; break; fi
  sleep 2
done
[ "$LANE_OK" = 1 ] || { log 'LANE_HEALTH_TIMEOUT'; exit 10; }
log 'LANE_STATE_DELTA=none'

SUCCESS=1
log "PLUGIN_SWAP_OK old_sha=$OLD_SO_SHA new_sha=$NEW_SO_SHA version=1.0.2 backup=$BK"
'@
$command = $command.Replace('__MODE__', $mode).Replace('__IMAGEID__', $ImageId.Trim()).Replace('__NEWSOSHA__', $NewSoSha.Trim())
if ($command -match '__[A-Z_]{3,}__') { throw 'Unfilled placeholder.' }
Invoke-LauncherRemoteCommand -Python $python -ProjectRoot $repoRoot -Config $config -Profile bwg -Command $command -IdleTimeoutSeconds 300 -HardTimeoutSeconds 900
