#requires -Version 7
# User-authorized admission generation swap (2026-12-04): line-anchored second Codex identity
# line clause rule scoped to the Antigravity lane (review fix). Swaps
# cpa-admission.py, cpa_request_guard.py (embedded SOURCE_SHA256), and
# /etc/vps-ssh-launcher/cpa-admission.sha256 under exclusive requests.lock drain,
# then a follow-up cpa_bwg_guardrails.ps1 -Profile bwg -Apply projects cpa_policy.py
# and config.yaml (ordered RE2 rule for the same clause).
param(
  [switch]$DryRun,
  [ValidatePattern("^[0-9a-f]{64}$")]
  [string]$ExpectedLivePin = "5bb278caa2ead8c3440b25fd5a021608537fbffd6993e2dc8fb6a91871f8267b"
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $repoRoot "scripts/lib/project_environment.ps1")
$python = Resolve-ProjectPython -ProjectRoot $repoRoot
$config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot

$reviewedAdmissionSha = "f9988abee01ac4cb69b5d212959756e46c6178850b96aff55f862385cfc69c29"

foreach ($relative in @(
  "scripts/remote/cpa-admission.py",
  "scripts/remote/cpa_request_guard.py",
  "scripts/remote/cpa-admission-integrity-pin.txt"
)) {
  $status = @(git -C $repoRoot status --porcelain=v1 -- $relative 2>&1)
  if ($LASTEXITCODE -ne 0) { throw "git status failed for $relative." }
  if ($status.Count -gt 0) { throw "Source is dirty; reviewed deploy requires a clean tree: $relative" }
}

function Read-LfNormalizedBytes([string]$Relative) {
  $path = Join-Path $repoRoot ($Relative -replace "/", "\")
  $text = [Text.Encoding]::UTF8.GetString([IO.File]::ReadAllBytes($path)).
    Replace("`r`n", "`n").Replace("`r", "`n")
  return [Text.Encoding]::UTF8.GetBytes($text)
}

$admissionBytes = Read-LfNormalizedBytes "scripts/remote/cpa-admission.py"
$newPin = [Convert]::ToHexString(
  [Security.Cryptography.SHA256]::HashData($admissionBytes)).ToLowerInvariant()
if ($newPin -ne $reviewedAdmissionSha) {
  throw "Admission candidate sha drifted from reviewed generation: $newPin"
}
$pinFileValue = (Get-Content -LiteralPath (Join-Path $repoRoot "scripts/remote/cpa-admission-integrity-pin.txt") -Raw).Trim()
if ($pinFileValue -ne $newPin) {
  throw "Repo integrity pin does not match candidate admission source."
}
$guardTemplateText = [Text.UTF8Encoding]::new($false, $true).GetString(
  (Read-LfNormalizedBytes "scripts/remote/cpa_request_guard.py"))
if (-not $guardTemplateText.Contains("__SOURCE_SHA256__")) {
  throw "Request guard template is missing __SOURCE_SHA256__."
}
$guardDeployedText = $guardTemplateText.Replace("__SOURCE_SHA256__", $newPin)
$guardBytes = [Text.Encoding]::UTF8.GetBytes($guardDeployedText)
$guardSha = [Convert]::ToHexString(
  [Security.Cryptography.SHA256]::HashData($guardBytes)).ToLowerInvariant()

$payload = [Convert]::ToBase64String($admissionBytes)
$guardPayload = [Convert]::ToBase64String($guardBytes)
$mode = if ($DryRun) { "dry-run" } else { "apply" }

$remote = @'
#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
DIR=/opt/cliproxyapi
LIVE=$DIR/cpa-admission.py
GUARD=/usr/local/libexec/cpa_request_guard.py
PIN=/etc/vps-ssh-launcher/cpa-admission.sha256
STAGED_LIVE=$DIR/.cpa-admission.py.new-codexreview-20261204.$$
STAGED_GUARD=/usr/local/libexec/.cpa_request_guard.py.new-codexreview-20261204.$$
OLD_PIN=__OLD_PIN__
NEW_PIN=__NEW_PIN__
NEW_GUARD_SHA=__NEW_GUARD_SHA__
MODE=__MODE__
BACKUP_PARENT=/opt/cliproxyapi/backups
BK=$BACKUP_PARENT/$(date -u +%Y%m%dT%H%M%S.%NZ)-admission-codexreview-20261204
TRAFFIC=/run/cpa-admission/requests.lock
MUTATED=0

cleanup_stage() {
  rm -f -- "$STAGED_LIVE" "$STAGED_GUARD" 2>/dev/null || true
}
trap cleanup_stage EXIT

printf '%s' '__PAYLOAD__' | base64 -d > "$STAGED_LIVE"
printf '%s' '__GUARD_PAYLOAD__' | base64 -d > "$STAGED_GUARD"
chmod --reference="$LIVE" "$STAGED_LIVE"
chown --reference="$LIVE" "$STAGED_LIVE"
chmod --reference="$GUARD" "$STAGED_GUARD"
chown --reference="$GUARD" "$STAGED_GUARD"

[ "$(sha256sum "$STAGED_LIVE" | awk '{print $1}')" = "$NEW_PIN" ] || {
  echo 'REFUSE staged_admission_sha_mismatch'; exit 20; }
[ "$(sha256sum "$STAGED_GUARD" | awk '{print $1}')" = "$NEW_GUARD_SHA" ] || {
  echo 'REFUSE staged_guard_sha_mismatch'; exit 20; }
grep -q "SOURCE_SHA256 = \"$NEW_PIN\"" "$STAGED_GUARD" || {
  echo 'REFUSE staged_guard_generation_mismatch'; exit 20; }

exec 9>/run/vps-ssh-launcher-maintenance.lock
flock -n 9 || { echo 'UPDATE_ALREADY_RUNNING'; exit 75; }

check_idle() {
  python3 - <<'PY'
import json, urllib.request
with urllib.request.urlopen('http://127.0.0.1:8318/healthz', timeout=5) as response:
    health = json.load(response)
assert health.get('status') == 'ok', 'REFUSE healthz_not_ok'
for name, lane in (health.get('lanes') or {}).items():
    state = lane.get('state') if isinstance(lane, dict) else {}
    inflight = state.get('inflight', 0)
    pending = state.get('pending', 0)
    if inflight != 0 or pending != 0:
        raise SystemExit(f'REFUSE active_requests_not_drained lane={name} inflight={inflight} pending={pending}')
print('ADMISSION_IDLE_OK')
PY
}

current_live_pin="$(sha256sum "$LIVE" | awk '{print $1}')"
current_installed_pin="$(tr -d '\r\n' < "$PIN")"
if [ "$current_live_pin" = "$NEW_PIN" ] && [ "$current_installed_pin" = "$NEW_PIN" ] && grep -q "SOURCE_SHA256 = \"$NEW_PIN\"" "$GUARD"; then
  runuser -u nobody -- /usr/local/libexec/cpa-admission-integrity-check
  check_idle >/dev/null
  echo "ALREADY_APPLIED mode=$MODE pin=$NEW_PIN no_swap=true"
  exit 0
fi

[ "$current_live_pin" = "$OLD_PIN" ] || {
  echo "REFUSE live_admission_baseline_drift live=$current_live_pin want=$OLD_PIN"; exit 20; }
[ "$current_installed_pin" = "$OLD_PIN" ] || {
  echo "REFUSE pin_baseline_drift installed=$current_installed_pin want=$OLD_PIN"; exit 20; }
grep -q "SOURCE_SHA256 = \"$OLD_PIN\"" "$GUARD" || {
  echo 'REFUSE live_guard_generation_drift'; exit 20; }

python3 - "$STAGED_LIVE" <<'PY'
import pathlib, sys
compile(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'), sys.argv[1], 'exec')
PY
runuser -u nobody -- python3 - "$STAGED_LIVE" <<'PY'
import pathlib, sys
compile(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'), sys.argv[1], 'exec')
PY

if [ "$MODE" = 'dry-run' ]; then
  exec 8<"$TRAFFIC"
  flock -n -x 8 || { echo 'DRY_RUN_BUSY live_traffic_active=true'; exec 8<&-; exit 0; }
  check_idle
  runuser -u nobody -- /usr/local/libexec/cpa-admission-integrity-check
  exec 8<&-
  echo "DRY_RUN_OK baseline=$OLD_PIN candidate=$NEW_PIN no_swap=true"
  exit 0
fi

exec 8<"$TRAFFIC"
acquired=0
for attempt in $(seq 1 120); do
  if flock -x -w 1 8; then
    acquired=1
    break
  fi
done
[ "$acquired" = 1 ] || { echo 'REFUSE live_traffic_active lock_not_acquired'; exit 75; }
check_idle

mkdir -p "$BACKUP_PARENT"
mkdir -m 700 "$BK"
cp -a "$LIVE" "$GUARD" "$PIN" "$BK/"
echo "BACKUP_READY path=$BK"

rollback() {
  local rc=${1:-$?} failed=0
  trap - EXIT HUP INT TERM
  if [ "$MUTATED" = 1 ]; then
    cp -a "$BK/cpa-admission.py" "$LIVE" || failed=1
    cp -a "$BK/cpa_request_guard.py" "$GUARD" || failed=1
    cp -a "$BK/cpa-admission.sha256" "$PIN" || failed=1
    systemctl restart cpa-admission || failed=1
    sleep 2
    runuser -u nobody -- /usr/local/libexec/cpa-admission-integrity-check || failed=1
    echo "ROLLBACK_DONE failed=$failed backup=$BK"
  fi
  exec 8<&- 2>/dev/null || true
  [ "$rc" != 0 ] || rc=1
  exit "$rc"
}
trap rollback EXIT HUP INT TERM

MUTATED=1
mv -f "$STAGED_LIVE" "$LIVE"
mv -f "$STAGED_GUARD" "$GUARD"
printf '%s\n' "$NEW_PIN" > "$PIN.new.$$"
chmod --reference="$PIN" "$PIN.new.$$"
chown --reference="$PIN" "$PIN.new.$$"
mv -f "$PIN.new.$$" "$PIN"

runuser -u nobody -- /usr/local/libexec/cpa-admission-integrity-check
systemctl restart cpa-admission
exec 8<&-
sleep 2

for i in $(seq 1 20); do
  if python3 - <<'PY' >/dev/null 2>&1; then
import json, urllib.request
with urllib.request.urlopen('http://127.0.0.1:8318/healthz', timeout=3) as r:
    assert json.load(r).get('status') == 'ok'
PY
    break
  fi
  sleep 0.5
done

runuser -u nobody -- /usr/local/libexec/cpa-admission-integrity-check
check_idle
trap - EXIT HUP INT TERM
cleanup_stage
echo "ADMISSION_SWAP_OK pin=$NEW_PIN backup=$BK"
'@

$remote = $remote.
  Replace("__OLD_PIN__", $ExpectedLivePin).
  Replace("__NEW_PIN__", $newPin).
  Replace("__NEW_GUARD_SHA__", $guardSha).
  Replace("__MODE__", $mode).
  Replace("__PAYLOAD__", $payload).
  Replace("__GUARD_PAYLOAD__", $guardPayload)

Invoke-LauncherRemoteCommand `
  -Python $python `
  -ProjectRoot $repoRoot `
  -Profile "bwg" `
  -Config $config `
  -Command $remote `
  -IdleTimeoutSeconds 180 `
  -StreamStdin

