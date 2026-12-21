#requires -Version 7
param(
  [string]$Config,
  [ValidateSet("bwg")]
  [string]$Profile = "bwg",
  [string]$Schedule = "20 2,10,18 * * *",
  [ValidateRange(1, 25)]
  [int]$LeadDays = 7,
  [ValidateRange(0, 720)]
  [int]$MaxAgeHours = 16,
  [ValidateRange(1, 50)]
  [int]$MaxPerRun = 5,
  [ValidateRange(0, 300)]
  [int]$DelaySeconds = 10,
  [ValidateRange(0, 300)]
  [int]$DelayJitterSeconds = 20,
  [ValidateRange(0, 3600)]
  [int]$JitterSeconds = 900,
  [switch]$Apply,
  [switch]$Remove
)

# Install, audit, or remove the low-frequency near-expiry WorkBuddy CN token
# keepalive cron job on BWG. Keeps plugin `token_keepalive=false` (avoiding
# 6x/day full pool refreshes) and refreshes only active CN accounts within
# LeadDays of accessToken expiry via the loopback management API, serialized on
# the shared fleet lock /run/vps-ssh-launcher-maintenance.lock.
# Default mode is read-only; -Apply installs and -Remove uninstalls, both with
# backup and rollback.

$ErrorActionPreference = "Stop"
if ($Apply -and $Remove) {
  throw "Cannot specify both -Apply and -Remove."
}
$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
. (Join-Path $PSScriptRoot "lib\project_environment.ps1")

Initialize-WindowsProcessEnvironment
if ($Schedule -notmatch '^[0-9*,/\-]+ [0-9*,/\-]+ [0-9*,/\-]+ [0-9*,/\-]+ [0-9*,/\-]+$') {
  throw "Schedule must be a five-field cron expression."
}

$script:Python = Resolve-ProjectPython -ProjectRoot $repoRoot -AllowPyLauncher
$Config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot -Config $Config
if (-not (Test-Path -LiteralPath $Config)) {
  throw "Config file not found: $Config"
}

$keepaliveSourcePath = Join-Path $PSScriptRoot "remote\cpa_workbuddy_keepalive.py"
if (-not (Test-Path -LiteralPath $keepaliveSourcePath -PathType Leaf)) {
  throw "WorkBuddy keepalive helper not found: $keepaliveSourcePath"
}
$keepaliveText = [IO.File]::ReadAllText(
  $keepaliveSourcePath,
  [Text.UTF8Encoding]::new($false, $true)
).Replace("`r`n", "`n").Replace("`r", "`n")
$keepaliveBytes = [Text.Encoding]::UTF8.GetBytes($keepaliveText)
$keepaliveBase64 = [Convert]::ToBase64String($keepaliveBytes)
$keepaliveSha256 = ([Convert]::ToHexString(
  [Security.Cryptography.SHA256]::HashData($keepaliveBytes)
)).ToLowerInvariant()

$applyValue = if ($Apply) { "1" } else { "0" }
$removeValue = if ($Remove) { "1" } else { "0" }

$remoteCommand = @'
set -Eeuo pipefail
umask 077
apply='__APPLY__'
remove='__REMOVE__'
schedule='__SCHEDULE__'
lead_days='__LEAD_DAYS__'
max_age_hours='__MAX_AGE_HOURS__'
max_per_run='__MAX_PER_RUN__'
delay_seconds='__DELAY_SECONDS__'
delay_jitter_seconds='__DELAY_JITTER_SECONDS__'
jitter_seconds='__JITTER_SECONDS__'
expected_sha='__SCRIPT_SHA256__'
script_b64='__SCRIPT_B64__'
install_path='/usr/local/sbin/cpa-workbuddy-keepalive.py'
cron_file='/etc/cron.d/vps-launcher-workbuddy-keepalive'
logrotate_file='/etc/logrotate.d/vps-launcher-workbuddy-keepalive'
log_file='/var/log/vps-launcher-workbuddy-keepalive.log'
mgmt_key_file='/root/.cpa-management-key'
lock_file="${VPS_WORKBUDDY_KEEPALIVE_LOCK_FILE:-/run/vps-ssh-launcher-maintenance.lock}"

echo '==workbuddy-keepalive-probe=='
if [ -f "$install_path" ]; then
  actual_sha=$(sha256sum "$install_path" | awk '{print $1}')
  if [ "$actual_sha" = "$expected_sha" ]; then
    echo "script=MATCH sha=$actual_sha"
  else
    echo "script=DRIFT actual=$actual_sha expected=$expected_sha"
  fi
else
  echo 'script=MISSING'
fi
if [ -f "$cron_file" ]; then
  echo "cron=PRESENT mode=$(stat -c '%a' "$cron_file")"
else
  echo 'cron=MISSING'
fi
if [ -f "$logrotate_file" ]; then
  echo "logrotate=PRESENT mode=$(stat -c '%a' "$logrotate_file")"
else
  echo 'logrotate=MISSING'
fi
if [ -f "$mgmt_key_file" ] && [ ! -L "$mgmt_key_file" ]; then
  echo "mgmt_key=PRESENT mode=$(stat -c '%a' "$mgmt_key_file")"
else
  echo 'mgmt_key=MISSING'
fi
if [ -f "$install_path" ]; then
  python3 -I "$install_path" --lead-days "$lead_days" --max-age-hours "$max_age_hours" --max-per-run "$max_per_run" || true
fi

if [ "$apply" != '1' ] && [ "$remove" != '1' ]; then
  echo 'MODE=OBSERVE_ONLY'
  exit 0
fi

if [ "$apply" = '1' ]; then
  [ -f "$mgmt_key_file" ] && [ ! -L "$mgmt_key_file" ] || { echo 'REFUSE mgmt_key_missing'; exit 10; }
  [ "$(stat -c '%a' "$mgmt_key_file")" = '600' ] || { echo 'REFUSE mgmt_key_not_600'; exit 10; }
fi

exec 9>"$lock_file"
flock -w 60 -x 9 || { echo 'LOCK_BUSY'; exit 75; }

if [ "$remove" = '1' ]; then
  backup_dir="/root/cpa-workbuddy-keepalive-remove-backup-$(date -u +%Y%m%dT%H%M%S.%NZ)"
else
  backup_dir="/root/cpa-workbuddy-keepalive-backup-$(date -u +%Y%m%dT%H%M%S.%NZ)"
fi
mkdir -m 700 -p "$backup_dir"

backup_file() {
  local path="$1" name="$2"
  if [ -e "$path" ]; then
    cp -a "$path" "$backup_dir/$name"
  else
    : > "$backup_dir/$name.missing"
  fi
}

restore_file() {
  local path="$1" name="$2"
  if [ -f "$backup_dir/$name.missing" ]; then
    rm -f "$path"
  else
    cp -a "$backup_dir/$name" "$path"
  fi
}

restore_apply_state() {
  set +e
  local failed=0
  restore_file "$install_path" keepalive-script || failed=1
  restore_file "$cron_file" cron-file || failed=1
  restore_file "$logrotate_file" logrotate-file || failed=1
  if [ "$failed" -eq 0 ]; then
    echo "ROLLBACK_VERIFIED backup=$backup_dir"
  else
    echo "ROLLBACK_FAILED backup=$backup_dir"
  fi
}

rollback_apply() {
  local rc="${1:-$?}"
  trap - ERR HUP INT TERM
  restore_apply_state
  exit "$rc"
}

backup_apply_state() {
  backup_file "$install_path" keepalive-script
  backup_file "$cron_file" cron-file
  backup_file "$logrotate_file" logrotate-file
}

backup_apply_state

trap 'rollback_apply $?' ERR
trap 'rollback_apply 129' HUP
trap 'rollback_apply 130' INT
trap 'rollback_apply 143' TERM

if [ "$remove" = '1' ]; then
  rm -f "$cron_file" "$logrotate_file" "$install_path"
  [ ! -e "$cron_file" ] && [ ! -e "$logrotate_file" ] && [ ! -e "$install_path" ] || { echo 'REMOVE_VERIFY_FAILED'; exit 21; }
  trap - ERR HUP INT TERM
  echo "BACKUP_DIR=$backup_dir"
  echo "WORKBUDDY_KEEPALIVE_CRON_REMOVED"
  exit 0
fi

tmp_script=$(mktemp /usr/local/sbin/.cpa-workbuddy-keepalive.XXXXXX)
printf '%s' "$script_b64" | base64 -d > "$tmp_script"
chmod 700 "$tmp_script"
chown root:root "$tmp_script"
mv -f "$tmp_script" "$install_path"

written_sha=$(sha256sum "$install_path" | awk '{print $1}')
[ "$written_sha" = "$expected_sha" ] || { echo "SHA_MISMATCH got=$written_sha"; exit 20; }
python3 -I -m py_compile "$install_path"

tmp_cron=$(mktemp /etc/cron.d/.vps-launcher-workbuddy-keepalive.XXXXXX)
cat > "$tmp_cron" <<EOF
# Managed by vps-ssh-launcher scripts/cpa_workbuddy_keepalive_cron.ps1
# Low-frequency near-expiry WorkBuddy CN OAuth token keepalive (keeps plugin token_keepalive=false).
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
$schedule root /usr/bin/python3 -I $install_path --apply --lead-days $lead_days --max-age-hours $max_age_hours --max-per-run $max_per_run --delay-seconds $delay_seconds --delay-jitter-seconds $delay_jitter_seconds --jitter-seconds $jitter_seconds >> $log_file 2>&1
EOF
chmod 644 "$tmp_cron"
chown root:root "$tmp_cron"
mv -f "$tmp_cron" "$cron_file"

tmp_lr=$(mktemp /etc/logrotate.d/.vps-launcher-workbuddy-keepalive.XXXXXX)
cat > "$tmp_lr" <<EOF
$log_file {
    weekly
    rotate 4
    compress
    missingok
    notifempty
    create 0600 root root
}
EOF
chmod 644 "$tmp_lr"
chown root:root "$tmp_lr"
mv -f "$tmp_lr" "$logrotate_file"

touch "$log_file"
chmod 600 "$log_file"
chown root:root "$log_file"

python3 -I "$install_path" --lead-days "$lead_days" --max-age-hours "$max_age_hours" --max-per-run "$max_per_run"

trap - ERR HUP INT TERM
echo "BACKUP_DIR=$backup_dir"
echo "SCRIPT_SHA256=$written_sha"
echo "WORKBUDDY_KEEPALIVE_CRON_APPLIED"
'@

$remoteCommand = $remoteCommand.
  Replace("__APPLY__", $applyValue).
  Replace("__REMOVE__", $removeValue).
  Replace("__SCHEDULE__", $Schedule).
  Replace("__LEAD_DAYS__", [string]$LeadDays).
  Replace("__MAX_AGE_HOURS__", [string]$MaxAgeHours).
  Replace("__MAX_PER_RUN__", [string]$MaxPerRun).
  Replace("__DELAY_SECONDS__", [string]$DelaySeconds).
  Replace("__DELAY_JITTER_SECONDS__", [string]$DelayJitterSeconds).
  Replace("__JITTER_SECONDS__", [string]$JitterSeconds).
  Replace("__SCRIPT_SHA256__", $keepaliveSha256).
  Replace("__SCRIPT_B64__", $keepaliveBase64)

Invoke-LauncherRemoteCommand `
  -Python $script:Python `
  -ProjectRoot $repoRoot `
  -Config $Config `
  -Profile $Profile `
  -Command $remoteCommand `
  -IdleTimeoutSeconds 120 `
  -HardTimeoutSeconds 300
