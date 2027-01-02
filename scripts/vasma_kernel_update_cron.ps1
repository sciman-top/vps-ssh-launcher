#requires -Version 7
param(
  [string]$Config,
  [Parameter(Mandatory = $true)]
  [ValidateSet("bwg", "zz")]
  [string]$Profile,
  [Parameter(Mandatory = $true)]
  [ValidateSet("xray", "sing-box")]
  [string]$Kernel,
  [string]$Version,
  [Alias("Sha256")]
  [string]$InstalledSha256,
  [string]$VasmaSha256,
  [string]$Schedule = "",
  [string]$MaintenanceLockFile = "/run/vps-ssh-launcher-maintenance.lock",
  [switch]$Apply
)

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
. (Join-Path $PSScriptRoot "lib\project_environment.ps1")

Initialize-WindowsProcessEnvironment
$allowedKernelsByProfile = @{
  "bwg" = @("xray", "sing-box")
  # zz gained an xray core with the 2026-10-31 parity work (e0f387b: REALITY
  # 443 + XHTTP 21470/10094, sing-box reduced to Hysteria2), so its weekly
  # wrapper lane must exist too or that core has no update path at all.
  "zz"  = @("xray", "sing-box")
}
$allowedKernels = $allowedKernelsByProfile[$Profile]
if ($allowedKernels -notcontains $Kernel) {
  throw "Profile $Profile is pinned to the active $($allowedKernels -join '/') lane(s); refusing Kernel=$Kernel."
}
# A dual-lane profile keeps the sibling core's wrapper and cron line when one
# lane is re-projected; single-lane profiles keep deleting the dormant one.
$keepOtherWrapper = if ($allowedKernels.Count -gt 1) { "1" } else { "0" }
# zz's xray core is installed outside vasma (manual dual-core parity work), so
# vasma's Xray menu pipeline is only valid on bwg. The zz xray wrapper keeps
# its pin-freshness and verification duties, but a version change must go
# through the controlled manual core swap (backup -> stop -> swap -> sha
# verify -> start) and a matching re-pin; until then the wrapper reports
# UNVERIFIED (exit 10) instead of driving the menu on a core vasma cannot see.
$menuUpdateAllowed = if ($Profile -eq "zz" -and $Kernel -eq "xray") { "0" } else { "1" }
# Per-profile Google/Gemini IPv4 pin list for the sing-box lane. The values
# live in scripts/lib/proxy_google_ipv4_domains.ps1 (single source shared
# with google_ipv4_routing.ps1's xray contract) so the two cores cannot
# drift apart on the next domain addition: bwg carries the 14-domain xray
# scope (anthropic.com/claude.ai since 2026-10-19, claude.com and
# platform.claude.com aligned 2026-10-31); zz stays at the 10-domain design
# (v4-only host, the extra domains would be no-ops).
. (Join-Path $PSScriptRoot "lib\proxy_google_ipv4_domains.ps1")
$singboxGoogleIpv4DomainsByProfile = $GoogleIpv4DomainsByProfile
$sbGoogleDomainsJson = ($singboxGoogleIpv4DomainsByProfile[$Profile] | ForEach-Object { '"' + $_ + '"' }) -join ','
# An empty -Schedule picks the selected lane's canonical slot so omitting the
# flag can never drift a dual-lane host into same-minute sibling collisions.
$canonicalScheduleByKernel = @{ "xray" = "20 14 * * 5"; "sing-box" = "30 14 * * 5" }
if (-not $Schedule) {
  $Schedule = $canonicalScheduleByKernel[$Kernel]
}
# On a dual-lane profile the selected lane must never take its sibling's
# canonical minute: both cron lines would fire together and the shared
# flock would silently starve one lane (exit 75) every week.
if ($allowedKernels.Count -gt 1) {
  $siblingKernel = if ($Kernel -eq "xray") { "sing-box" } else { "xray" }
  if ($Schedule -eq $canonicalScheduleByKernel[$siblingKernel]) {
    throw "Schedule '$Schedule' is the sibling $siblingKernel lane's canonical slot on a dual-lane profile; choose a different minute."
  }
}
if ($Schedule -notmatch '^[0-9*,/\-]+ [0-9*,/\-]+ [0-9*,/\-]+ [0-9*,/\-]+ [0-9*,/\-]+$') {
  throw "Schedule must be a five-field cron expression."
}
if ($MaintenanceLockFile -notmatch '^/run/[A-Za-z0-9._/-]+$') {
  throw "MaintenanceLockFile must be an absolute /run path without whitespace."
}
$normalizedVersion = if ($Version) { $Version.Trim().TrimStart('v') } else { "" }
# Pin shape is validated whenever a value is provided, not only under -Apply:
# these strings are interpolated into the remote bash payload in read mode
# too, so an unvalidated value must never reach the projection.
if ($normalizedVersion -and $normalizedVersion -notmatch '^[0-9]+\.[0-9]+\.[0-9]+$') {
  throw "-Version must look like 26.3.27 so vasma output can be verified."
}
if ($InstalledSha256 -and $InstalledSha256 -notmatch '^(?i:[0-9a-f]{64})$') {
  throw "-InstalledSha256 (or legacy -Sha256) must be a 64-hex pin when provided."
}
if ($VasmaSha256 -and $VasmaSha256 -notmatch '^(?i:[0-9a-f]{64})$') {
  throw "-VasmaSha256 must be a 64-hex pin when provided."
}
if ($Apply) {
  if (-not $normalizedVersion) {
    throw "-Apply requires -Version like 26.3.27 so vasma output can be verified."
  }
  if (-not $InstalledSha256) {
    throw "-Apply requires a 64-hex -InstalledSha256 (or legacy -Sha256) pin for the selected installed core binary."
  }
  if (-not $VasmaSha256) {
    throw "-Apply requires a 64-hex -VasmaSha256 pin for the deployed vasma script."
  }
}
$targetVersion = if ($normalizedVersion) { "v$normalizedVersion" } else { "" }
$expectedSha256 = if ($InstalledSha256) { $InstalledSha256.ToLowerInvariant() } else { "" }
$expectedVasmaSha256 = if ($VasmaSha256) { $VasmaSha256.ToLowerInvariant() } else { "" }
$script:Python = Resolve-ProjectPython -ProjectRoot $repoRoot -AllowPyLauncher

$Config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot -Config $Config
if (-not (Test-Path -LiteralPath $Config)) {
  throw "Config file not found: $Config"
}

$applyValue = if ($Apply) { "1" } else { "0" }

$remoteCommand = @"
set -Eeuo pipefail
kernel='$Kernel'
schedule='$Schedule'
apply='$applyValue'
keep_other_wrapper='$keepOtherWrapper'
menu_update_allowed='$menuUpdateAllowed'
target_version='$targetVersion'
expected_sha256='$expectedSha256'
expected_vasma_sha256='$expectedVasmaSha256'
# Per-lane schedules for the projected cron file: the selected lane uses
# -Schedule; the sibling lane keeps its canonical slot so a dual-lane host
# never fires both wrappers in the same minute against the shared flock.
xray_lane_schedule='20 14 * * 5'
singbox_lane_schedule='30 14 * * 5'

xray_script='/etc/v2ray-agent/auto_update_xray.sh'
singbox_script='/etc/v2ray-agent/auto_update_singbox.sh'
cron_file='/etc/cron.d/vps-launcher-kernel-update'
lock_file='$MaintenanceLockFile'
# Schedule lives in /etc/cron.d, NOT root's crontab: vasma installCronTLS
# rewrites `crontab -l` with `sed '/v2ray-agent/d'`, silently deleting any
# line whose path contains /etc/v2ray-agent/ (proven 2026-09-24 on bwg).

backup_file() {
  path="`$1"
  name="`$2"
  if [ -e "`$path" ]; then
    cp -a "`$path" "`$backup_dir/`$name"
  else
    : > "`$backup_dir/`$name.missing"
  fi
}

backup_apply_state() {
  backup_file "`$xray_script" xray-wrapper
  backup_file "`$singbox_script" singbox-wrapper
  backup_file "`$cron_file" cron-file
  read_crontab_or_empty "`$backup_dir/crontab" "`$backup_dir/crontab.error"
  if [ "`$CRONTAB_MISSING" -eq 1 ]; then
    rm -f "`$backup_dir/crontab"
    : > "`$backup_dir/crontab.missing"
  fi
  rm -f "`$backup_dir/crontab.error"
}

read_crontab_or_empty() {
  output_path="`$1"
  error_path="`$2"
  CRONTAB_MISSING=0
  if crontab -l > "`$output_path" 2>"`$error_path"; then
    return 0
  fi
  if grep -qiE 'no crontab for ' "`$error_path"; then
    : > "`$output_path"
    CRONTAB_MISSING=1
    return 0
  fi
  cat "`$error_path" >&2 || true
  return 1
}

restore_file() {
  path="`$1"
  name="`$2"
  if [ -f "`$backup_dir/`$name.missing" ]; then
    rm -f "`$path"
  else
    cp -a "`$backup_dir/`$name" "`$path"
  fi
}

restore_apply_state() {
  set +e
  rollback_failed=0
  restore_file "`$xray_script" xray-wrapper || rollback_failed=1
  restore_file "`$singbox_script" singbox-wrapper || rollback_failed=1
  restore_file "`$cron_file" cron-file || rollback_failed=1
  if [ -f "`$backup_dir/crontab.missing" ]; then
    crontab -r 2>/dev/null || {
      restore_error="`$(mktemp)"
      if ! crontab -l >/dev/null 2>"`$restore_error"; then
        grep -qiE 'no crontab for ' "`$restore_error" || rollback_failed=1
      else
        rollback_failed=1
      fi
      rm -f "`$restore_error"
    }
  else
    crontab "`$backup_dir/crontab" || rollback_failed=1
  fi
  if [ "`$rollback_failed" -eq 0 ]; then
    echo "ROLLBACK_VERIFIED backup=`$backup_dir"
  else
    echo "ROLLBACK_FAILED backup=`$backup_dir"
  fi
}

rollback_apply() {
  rc="`${1:-`$?}"
  trap - ERR HUP INT TERM
  restore_apply_state
  exit "`$rc"
}

require_vasma() {
  for candidate in /usr/bin/vasma /usr/sbin/vasma; do
    if [ -x "`$candidate" ]; then
      return 0
    fi
  done
  echo 'missing executable /usr/bin/vasma or /usr/sbin/vasma' >&2
  exit 2
}

require_vasma_pin() {
  if [ "`$apply" != '1' ]; then
    return 0
  fi
  vasma_path="`$(for candidate in /usr/bin/vasma /usr/sbin/vasma; do
    if [ -x "`$candidate" ]; then printf '%s' "`$candidate"; break; fi
  done)"
  if [ -z "`$vasma_path" ]; then
    echo 'missing executable /usr/bin/vasma or /usr/sbin/vasma' >&2
    exit 2
  fi
  actual_vasma_sha256="`$(sha256sum "`$vasma_path" | awk '{print `$1}')"
  if [ "`$actual_vasma_sha256" != "`$expected_vasma_sha256" ]; then
    echo "vasma SHA-256 mismatch expected=`$expected_vasma_sha256 actual=`$actual_vasma_sha256" >&2
    exit 13
  fi
}

require_update_dependencies() {
  for command_name in curl jq sha256sum flock; do
    if ! command -v "`$command_name" >/dev/null 2>&1; then
      echo "missing dependency: `$command_name" >&2
      exit 3
    fi
  done
  if ! command -v systemctl >/dev/null 2>&1 && ! command -v rc-service >/dev/null 2>&1; then
    echo 'missing service manager: systemctl or rc-service' >&2
    exit 3
  fi
}

write_xray_wrapper() {
  cat > "`$xray_script" <<'EOF'
#!/usr/bin/env bash
# Auto-update Xray core through v2ray-agent/vasma.
# Menu path: 16.core管理 -> 1.Xray-core -> 1.升级Xray-core.
# Manual trigger rule: run this wrapper as the only remote command, verify in a
# second SSH command, and never trigger multiple VPS kernel updates in parallel.
set -Eeuo pipefail
LOG="/etc/v2ray-agent/crontab_xray_update.log"
LOCK_FILE="__LOCK_FILE__"
XRAY_BINARY="/etc/v2ray-agent/xray/xray"
XRAY_CONFDIR="/etc/v2ray-agent/xray/conf"
TARGET_VERSION="__TARGET_VERSION__"
EXPECTED_SHA256="__EXPECTED_SHA256__"
EXPECTED_VASMA_SHA256="__EXPECTED_VASMA_SHA256__"
MENU_UPDATE_ALLOWED="__MENU_UPDATE_ALLOWED__"
VASMA=""
BACKUP_DIR=""
CORE_BACKUP_ROOT="/var/backups"
UPDATE_STARTED=0
STATUS_DIR="/var/lib/vps-ssh-launcher/maintenance-status"
STATUS_FILE="/var/lib/vps-ssh-launcher/maintenance-status/kernel-xray.status"
STATUS_STARTED_AT="`$(date -u +%FT%TZ)"

write_status() {
  local result="`$1" code="`$2" finished tmp
  finished="`$(date -u +%FT%TZ)"
  mkdir -m 700 -p "`$STATUS_DIR" 2>/dev/null || return 0
  tmp="`$(mktemp "`$STATUS_FILE.XXXXXX" 2>/dev/null || true)"
  [ -n "`$tmp" ] || return 0
  {
    printf 'name=kernel-xray\n'
    printf 'started_at=%s\n' "`$STATUS_STARTED_AT"
    printf 'finished_at=%s\n' "`$finished"
    printf 'result=%s\n' "`$result"
    printf 'exit_code=%s\n' "`$code"
  } > "`$tmp" 2>/dev/null || true
  chmod 600 "`$tmp" 2>/dev/null || true
  mv -f -- "`$tmp" "`$STATUS_FILE" 2>/dev/null || rm -f -- "`$tmp"
}

status_on_exit() {
  local code="`$?" result=failed
  if [ "`$code" -eq 0 ]; then result=success; fi
  if [ "`$code" -eq 10 ]; then result=unverified; fi
  if [ "`$code" -eq 75 ]; then result=busy; fi
  write_status "`$result" "`$code"
  exit "`$code"
}

log() { echo "[`$(date '+%Y-%m-%d %H:%M:%S')] `$*" >> "`$LOG"; }

find_vasma() {
  for candidate in /usr/bin/vasma /usr/sbin/vasma; do
    if [ -x "`$candidate" ]; then
      VASMA="`$candidate"
      return 0
    fi
  done
  return 1
}

service_manager() {
  if command -v systemctl >/dev/null 2>&1 && systemctl cat "`$1" >/dev/null 2>&1; then
    printf 'systemctl\n'
  elif command -v rc-service >/dev/null 2>&1; then
    printf 'rc-service\n'
  else
    return 1
  fi
}

service_is_active() {
  manager="`$(service_manager "`$1")" || return 1
  if [ "`$manager" = systemctl ]; then
    systemctl is-active --quiet "`$1"
  else
    rc-service "`$1" status >/dev/null 2>&1
  fi
}

service_restart() {
  manager="`$(service_manager "`$1")" || return 1
  if [ "`$manager" = systemctl ]; then
    systemctl restart "`$1"
  else
    rc-service "`$1" restart
  fi
}

service_start() {
  manager="`$(service_manager "`$1")" || return 1
  if [ "`$manager" = systemctl ]; then
    systemctl start "`$1"
  else
    rc-service "`$1" start
  fi
}

restore_binary() {
  local source="`$1" destination="`$2" candidate
  candidate="`$(mktemp "`$destination.rollback.XXXXXX")" || return 1
  if ! cp -a -- "`$source" "`$candidate" ||
     ! cmp -s -- "`$source" "`$candidate" ||
     ! mv -f -- "`$candidate" "`$destination"; then
    rm -f -- "`$candidate"
    return 1
  fi
}

recover_on_error() {
  local rc="`${1:-`$?}"
  trap - ERR HUP INT TERM
  set +e
  log "ERROR: vasma Xray-core update failed with exit=`$rc; checking xray state"
  restored=0
  if [ "`$UPDATE_STARTED" = '1' ] && [ -n "`$BACKUP_DIR" ] && [ -f "`$BACKUP_DIR/xray" ]; then
    if restore_binary "`$BACKUP_DIR/xray" "`$XRAY_BINARY"; then
      restored=1
      log "WARN: restored pre-update Xray binary after failure"
      # Restore geodata too when a backup exists, mirroring restore_xray:
      # a signal arriving in the "geodata refreshed, binary not yet swapped"
      # window must not leave new geodata behind the rolled-back binary.
      for geofile in geoip.dat geosite.dat; do
        if [ -f "`$BACKUP_DIR/`$geofile" ]; then
          cp -a "`$BACKUP_DIR/`$geofile" "/etc/v2ray-agent/xray/`$geofile" ||
            log "ERROR: restoring pre-update `$geofile after failure failed"
        fi
      done
      service_restart xray >> "`$LOG" 2>&1 || log "ERROR: xray restart after rollback failed"
    else
      log "ERROR: restoring pre-update Xray binary failed"
    fi
  fi
  if [ "`$restored" = '1' ]; then
    if verify_current_xray; then
      log "ROLLBACK_VERIFIED backup=`$BACKUP_DIR"
    else
      log "ERROR: Xray service/config verification after rollback failed"
    fi
  elif ! service_is_active xray; then
    log "WARN: xray inactive after failure; trying service start"
    service_start xray >> "`$LOG" 2>&1 || true
  fi
  exit "`$rc"
}
trap recover_on_error ERR
trap 'recover_on_error 130' INT
trap 'recover_on_error 143' TERM
trap 'recover_on_error 129' HUP

exec 9>"`$LOCK_FILE"
if ! flock -n 9; then
  log "DEFERRED_BUSY: another maintenance/update job is already running"
  exit 75
fi
trap status_on_exit EXIT
write_status running 0

if ! find_vasma; then
  log "ERROR: /usr/bin/vasma or /usr/sbin/vasma not executable"
  exit 1
fi
if [ "`$(sha256sum "`$VASMA" | awk '{print `$1}')" != "`$EXPECTED_VASMA_SHA256" ]; then
  log "ERROR: vasma SHA-256 mismatch; refusing unreviewed script"
  exit 13
fi
if [ ! -x "`$XRAY_BINARY" ] || [ ! -d "`$XRAY_CONFDIR" ]; then
  log "ERROR: v2ray-agent Xray layout not detected; refusing vasma compatibility path"
  exit 4
fi
if [ -z "`$TARGET_VERSION" ] || [ -z "`$EXPECTED_SHA256" ]; then
  log "ERROR: no version/SHA-256 pin was projected; vasma update refused"
  exit 5
fi

verify_vasma_anchors() {
  # The menu pipeline is position-coupled to the deployed script's prompts.
  # Refuse before driving vasma if the expected menu structure is absent, so a
  # repointed or rewritten vasma cannot receive inputs meant for another menu.
  if ! grep -qF '16.core管理' "`$VASMA" \
     || ! grep -qF 'coreVersionManageMenu' "`$VASMA" \
     || ! grep -qF 'xrayVersionManageMenu' "`$VASMA"; then
    log "ERROR: vasma menu anchors missing for xray pipeline; refusing"
    exit 12
  fi
  if ! grep -qF '1.升级Xray-core' "`$VASMA" \
     && ! grep -qF '1.Upgrade Xray-core' "`$VASMA"; then
    log "ERROR: Xray menu label anchors missing; refusing"
    exit 12
  fi
  if ! grep -qF '是否更新、升级？[y/n]' "`$VASMA" \
     && ! grep -qF '是否更新？[y/n]' "`$VASMA" \
     && ! grep -qF '是否重新安装？[y/n]' "`$VASMA" \
     && ! grep -qF 'Update? [y/n]' "`$VASMA" \
     && ! grep -qF 'Upgrade? [y/n]' "`$VASMA"; then
    log "ERROR: vasma update prompt anchors missing; refusing"
    exit 12
  fi
}
verify_vasma_anchors

current_xray_version() {
  "`$XRAY_BINARY" --version | awk 'NR == 1 { print "v" `$2 }'
}

vasma_visible_stable_xray_version() {
  curl -fsSL --connect-timeout 10 --max-time 30 "https://api.github.com/repos/XTLS/Xray-core/releases/latest" |
    jq -r '.tag_name // empty'
}

verify_current_xray() {
  # Called from `if ! verify_current_xray` as well: bash ignores `set -e`
  # inside a function run in a condition context, so each check must
  # short-circuit explicitly instead of relying on errexit.
  service_is_active xray || return 1
  "`$XRAY_BINARY" run -test -confdir "`$XRAY_CONFDIR" >> "`$LOG" 2>&1 || return 1
}

verify_target_xray() {
  # Same reason: bare `[ ... ]` lines are swallowed under `if !`, which made
  # the pinned version/SHA-256 assertions dead code (2026-10-04 full-chain
  # audit). They are the fail-closed contract, so they must return explicitly.
  [ "`$(current_xray_version)" = "`$TARGET_VERSION" ] || return 1
  [ "`$(sha256sum "`$XRAY_BINARY" | awk '{print `$1}')" = "`$EXPECTED_SHA256" ] || return 1
  [ -x "`$XRAY_BINARY" ] || return 1
  verify_current_xray || return 1
}

prune_core_backups() {
  # Bounded retention for this lane's own backup family. Without it the weekly
  # upgrade accumulates a full binary + conf snapshot per release forever.
  # Only ever runs after a verified success, and never touches the backup this
  # run just created (it stays the rollback source until the next success).
  # Best effort by design: under `set -o pipefail` a prune failure must never
  # turn an otherwise successful upgrade into a non-zero cron result.
  local keep=8 entry
  find "`$CORE_BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name 'v2ray-agent-core-update.*' -printf '%T@ %p\n' 2>/dev/null |
    sort -rn |
    tail -n +`$((keep + 1)) |
    cut -d' ' -f2- |
    while IFS= read -r entry; do
      if [ "`$entry" = "`$BACKUP_DIR" ]; then
        continue
      fi
      rm -rf -- "`$entry" 2>/dev/null || log "WARN: backup prune failed path=`$entry"
    done || true
  log "PRUNE scope=core_backups policy=keep_`$keep"
}

restore_xray() {
  if [ -z "`$BACKUP_DIR" ] || [ ! -f "`$BACKUP_DIR/xray" ]; then
    log "ERROR: Xray rollback backup is missing"
    return 1
  fi
  if ! restore_binary "`$BACKUP_DIR/xray" "`$XRAY_BINARY"; then
    log "ERROR: restoring pre-update Xray binary failed"
    return 1
  fi
  geodata_restored=1
  for geofile in geoip.dat geosite.dat; do
    if [ -f "`$BACKUP_DIR/`$geofile" ] && ! cp -a "`$BACKUP_DIR/`$geofile" "/etc/v2ray-agent/xray/`$geofile"; then
      geodata_restored=0
    fi
  done
  if [ "`$geodata_restored" -ne 1 ]; then
    log "ERROR: restoring pre-update Xray geodata failed"
    return 1
  fi
  if ! service_restart xray; then
    log "ERROR: xray restart after rollback failed"
    return 1
  fi
  if ! verify_current_xray; then
    log "ERROR: Xray service/config verification after rollback failed"
    return 1
  fi
  UPDATE_STARTED=0
  log "ROLLBACK_VERIFIED backup=`$BACKUP_DIR"
}

log "========== vasma Xray-core update start =========="
current_version="`$(current_xray_version)"
if [ "`$current_version" = "`$TARGET_VERSION" ] && [ "`$(sha256sum "`$XRAY_BINARY" | awk '{print `$1}')" = "`$EXPECTED_SHA256" ]; then
  verify_current_xray
  log "INFO: pinned Xray version and hash already match; skip reinstall"
  exit 0
fi
if ! latest_version="`$(vasma_visible_stable_xray_version)"; then
  log "UNVERIFIED: unable to query latest stable Xray version; keep and verify current installation"
  verify_current_xray
  log "========== vasma Xray-core update skipped =========="
  exit 10
fi
if [ -z "`$latest_version" ]; then
  log "UNVERIFIED: vasma-visible stable Xray version is empty; skip update to avoid empty download URL"
  verify_current_xray
  log "========== vasma Xray-core update skipped =========="
  exit 10
fi
if [ "`$current_version" = "`$latest_version" ]; then
  log "INFO: current Xray version `$current_version equals vasma-visible latest but hash differs; reinstalling pinned target"
fi
if [ "`$latest_version" != "`$TARGET_VERSION" ]; then
  log "UNVERIFIED: upstream latest `$latest_version does not equal pinned target `$TARGET_VERSION; skip vasma"
  verify_current_xray
  exit 10
fi
if [ "`$MENU_UPDATE_ALLOWED" != "1" ]; then
  # Only reachable when a menu drive was imminent (upstream latest equals the
  # pinned target and the running binary does not): this lane is manually
  # managed, so keep the verified install and defer to the manual core swap.
  log "UNVERIFIED: xray menu update is disabled on this profile (manually managed core); run the controlled manual core swap, then re-pin"
  verify_current_xray
  exit 10
fi
BACKUP_DIR="`$(mktemp -d "`$CORE_BACKUP_ROOT"/v2ray-agent-core-update.XXXXXX)"
chmod 700 "`$BACKUP_DIR"
cp -a "`$XRAY_BINARY" "`$BACKUP_DIR/xray"
# vasma's Xray-core update also refreshes geodata; without a backup a
# geodata-caused failure would survive the binary-only rollback.
if [ -f /etc/v2ray-agent/xray/geoip.dat ]; then cp -a /etc/v2ray-agent/xray/geoip.dat "`$BACKUP_DIR/geoip.dat"; fi
if [ -f /etc/v2ray-agent/xray/geosite.dat ]; then cp -a /etc/v2ray-agent/xray/geosite.dat "`$BACKUP_DIR/geosite.dat"; fi
UPDATE_STARTED=1
printf '16\n1\n1\ny\n' | "`$VASMA" >> "`$LOG" 2>&1
if ! verify_target_xray; then
  log "ERROR: pinned Xray version/hash/config verification failed"
  restore_xray || log "ROLLBACK_FAILED backup=`$BACKUP_DIR"
  exit 11
fi
UPDATE_STARTED=0
trap - ERR HUP INT TERM
log "========== vasma Xray-core update done =========="
prune_core_backups
EOF
  sed -i "s|__LOCK_FILE__|`$lock_file|g; s/__TARGET_VERSION__/`$target_version/; s/__EXPECTED_SHA256__/`$expected_sha256/; s/__EXPECTED_VASMA_SHA256__/`$expected_vasma_sha256/; s/__MENU_UPDATE_ALLOWED__/`$menu_update_allowed/" "`$xray_script"
  chmod 755 "`$xray_script"
}

write_singbox_wrapper() {
  cat > "`$singbox_script" <<'EOF'
#!/usr/bin/env bash
# Auto-update sing-box core through v2ray-agent/vasma.
# Menu path: 16.core管理 -> 2.sing-box -> 1.升级 sing-box.
# Manual trigger rule: run this wrapper as the only remote command, verify in a
# second SSH command, and never trigger multiple VPS kernel updates in parallel.
set -Eeuo pipefail
LOG="/etc/v2ray-agent/crontab_singbox_update.log"
LOCK_FILE="__LOCK_FILE__"
SINGBOX_CONFIG="/etc/v2ray-agent/sing-box/conf/config.json"
SINGBOX_CONF_DIR="/etc/v2ray-agent/sing-box/conf"
SINGBOX_SOURCE_DIR="/etc/v2ray-agent/sing-box/conf/config"
SINGBOX_ROUTE_FRAGMENT="/etc/v2ray-agent/sing-box/conf/config/99_vps_ssh_launcher_google_ipv4.json"
SINGBOX_OLD_GOOGLE_FRAGMENT="/etc/v2ray-agent/sing-box/conf/config/99_vps_ssh_launcher_google_ipv4_only.json"
SINGBOX_LEGACY_FRAGMENT="/etc/v2ray-agent/sing-box/conf/config/99_vps_ssh_launcher_ipv4_only.json"
SINGBOX_BINARY="/etc/v2ray-agent/sing-box/sing-box"
TARGET_VERSION="__TARGET_VERSION__"
EXPECTED_SHA256="__EXPECTED_SHA256__"
EXPECTED_VASMA_SHA256="__EXPECTED_VASMA_SHA256__"
VASMA=""
BACKUP_DIR=""
ROUTE_BACKUP_DIR=""
ROUTE_CHANGED=0
CONFIG_CHANGED=0
CORE_BACKUP_ROOT="/var/backups"
UPDATE_STARTED=0
STATUS_DIR="/var/lib/vps-ssh-launcher/maintenance-status"
STATUS_FILE="/var/lib/vps-ssh-launcher/maintenance-status/kernel-sing-box.status"
STATUS_STARTED_AT="`$(date -u +%FT%TZ)"

write_status() {
  local result="`$1" code="`$2" finished tmp
  finished="`$(date -u +%FT%TZ)"
  mkdir -m 700 -p "`$STATUS_DIR" 2>/dev/null || return 0
  tmp="`$(mktemp "`$STATUS_FILE.XXXXXX" 2>/dev/null || true)"
  [ -n "`$tmp" ] || return 0
  {
    printf 'name=kernel-sing-box\n'
    printf 'started_at=%s\n' "`$STATUS_STARTED_AT"
    printf 'finished_at=%s\n' "`$finished"
    printf 'result=%s\n' "`$result"
    printf 'exit_code=%s\n' "`$code"
  } > "`$tmp" 2>/dev/null || true
  chmod 600 "`$tmp" 2>/dev/null || true
  mv -f -- "`$tmp" "`$STATUS_FILE" 2>/dev/null || rm -f -- "`$tmp"
}

status_on_exit() {
  local code="`$?" result=failed
  if [ "`$code" -eq 0 ]; then result=success; fi
  if [ "`$code" -eq 10 ]; then result=unverified; fi
  if [ "`$code" -eq 75 ]; then result=busy; fi
  write_status "`$result" "`$code"
  exit "`$code"
}

log() { echo "[`$(date '+%Y-%m-%d %H:%M:%S')] `$*" >> "`$LOG"; }

find_vasma() {
  for candidate in /usr/bin/vasma /usr/sbin/vasma; do
    if [ -x "`$candidate" ]; then
      VASMA="`$candidate"
      return 0
    fi
  done
  return 1
}

service_manager() {
  if command -v systemctl >/dev/null 2>&1 && systemctl cat "`$1" >/dev/null 2>&1; then
    printf 'systemctl\n'
  elif command -v rc-service >/dev/null 2>&1; then
    printf 'rc-service\n'
  else
    return 1
  fi
}

service_is_active() {
  manager="`$(service_manager "`$1")" || return 1
  if [ "`$manager" = systemctl ]; then
    systemctl is-active --quiet "`$1"
  else
    rc-service "`$1" status >/dev/null 2>&1
  fi
}

service_restart() {
  manager="`$(service_manager "`$1")" || return 1
  if [ "`$manager" = systemctl ]; then
    systemctl restart "`$1"
  else
    rc-service "`$1" restart
  fi
}

service_start() {
  manager="`$(service_manager "`$1")" || return 1
  if [ "`$manager" = systemctl ]; then
    systemctl start "`$1"
  else
    rc-service "`$1" start
  fi
}

restore_binary() {
  local source="`$1" destination="`$2" candidate
  candidate="`$(mktemp "`$destination.rollback.XXXXXX")" || return 1
  if ! cp -a -- "`$source" "`$candidate" ||
     ! cmp -s -- "`$source" "`$candidate" ||
     ! mv -f -- "`$candidate" "`$destination"; then
    rm -f -- "`$candidate"
    return 1
  fi
}

restore_singbox_conf() {
  local source_dir="`$1" target_dir="`$2" stage_dir failed_dir
  [ -d "`$source_dir" ] || return 1
  stage_dir="`$target_dir.rollback.`$`$"
  failed_dir="`$target_dir.failed.`$`$"
  rm -rf -- "`$stage_dir" "`$failed_dir"
  if ! cp -a -- "`$source_dir" "`$stage_dir"; then
    rm -rf -- "`$stage_dir"
    return 1
  fi
  if [ -e "`$target_dir" ]; then
    if ! mv -- "`$target_dir" "`$failed_dir"; then
      rm -rf -- "`$stage_dir"
      return 1
    fi
  fi
  if ! mv -- "`$stage_dir" "`$target_dir"; then
    if [ -e "`$failed_dir" ] && [ ! -e "`$target_dir" ]; then
      mv -- "`$failed_dir" "`$target_dir" || true
    fi
    rm -rf -- "`$stage_dir"
    return 1
  fi
  rm -rf -- "`$failed_dir"
}

recover_on_error() {
  local rc="`${1:-`$?}"
  trap - ERR HUP INT TERM
  set +e
  log "ERROR: vasma sing-box update failed with exit=`$rc; checking sing-box state"
  restored=0
  if [ "`$UPDATE_STARTED" = '1' ] && [ -n "`$BACKUP_DIR" ] && [ -f "`$BACKUP_DIR/sing-box" ] && [ -d "`$BACKUP_DIR/conf" ]; then
    if restore_singbox_conf "`$BACKUP_DIR/conf" "`$SINGBOX_CONF_DIR" &&
       restore_binary "`$BACKUP_DIR/sing-box" "`$SINGBOX_BINARY"; then
      restored=1
      log "WARN: restored pre-update sing-box binary and configuration after failure"
      service_restart sing-box >> "`$LOG" 2>&1 || log "ERROR: sing-box restart after rollback failed"
    else
      log "ERROR: restoring pre-update sing-box binary failed"
    fi
  fi
  if [ "`$restored" = '1' ]; then
    if verify_current_singbox; then
      log "ROLLBACK_VERIFIED backup=`$BACKUP_DIR"
    else
      log "ERROR: sing-box service/config verification after rollback failed"
    fi
  elif { [ "`$ROUTE_CHANGED" = '1' ] || [ "`$CONFIG_CHANGED" = '1' ]; } && [ -n "`$ROUTE_BACKUP_DIR" ]; then
    if restore_route_state &&
       service_restart sing-box >> "`$LOG" 2>&1 &&
       service_is_active sing-box &&
       "`$SINGBOX_BINARY" check -c "`$SINGBOX_CONFIG" >> "`$LOG" 2>&1; then
      log "ROLLBACK_VERIFIED route_backup=`$ROUTE_BACKUP_DIR"
    else
      log "ERROR: sing-box route rollback verification failed"
    fi
  elif ! service_is_active sing-box; then
    log "WARN: sing-box inactive after failure; trying service start"
    service_start sing-box >> "`$LOG" 2>&1 || true
  fi
  exit "`$rc"
}
trap recover_on_error ERR
trap 'recover_on_error 130' INT
trap 'recover_on_error 143' TERM
trap 'recover_on_error 129' HUP

exec 9>"`$LOCK_FILE"
if ! flock -n 9; then
  log "DEFERRED_BUSY: another maintenance/update job is already running"
  exit 75
fi
trap status_on_exit EXIT
write_status running 0

if ! find_vasma; then
  log "ERROR: /usr/bin/vasma or /usr/sbin/vasma not executable"
  exit 1
fi
if [ "`$(sha256sum "`$VASMA" | awk '{print `$1}')" != "`$EXPECTED_VASMA_SHA256" ]; then
  log "ERROR: vasma SHA-256 mismatch; refusing unreviewed script"
  exit 13
fi
if [ ! -x "`$SINGBOX_BINARY" ] || [ ! -f "`$SINGBOX_CONFIG" ]; then
  log "ERROR: v2ray-agent sing-box layout not detected; refusing vasma compatibility path"
  exit 4
fi
if [ -z "`$TARGET_VERSION" ] || [ -z "`$EXPECTED_SHA256" ]; then
  log "ERROR: no version/SHA-256 pin was projected; vasma update refused"
  exit 5
fi

verify_vasma_anchors() {
  # The menu pipeline is position-coupled to the deployed script's prompts.
  # Refuse before driving vasma if the expected menu structure is absent, so a
  # repointed or rewritten vasma cannot receive inputs meant for another menu.
  if ! grep -qF '16.core管理' "`$VASMA" \
     || ! grep -qF 'coreVersionManageMenu' "`$VASMA" \
     || ! grep -qF 'singBoxVersionManageMenu' "`$VASMA"; then
    log "ERROR: vasma menu anchors missing for sing-box pipeline; refusing"
    exit 12
  fi
  if ! grep -qF '1.升级 sing-box' "`$VASMA" \
     && ! grep -qF '1. Upgrade sing-box' "`$VASMA"; then
    log "ERROR: sing-box menu label anchors missing; refusing"
    exit 12
  fi
  if ! grep -qF '是否更新、升级？[y/n]' "`$VASMA" \
     && ! grep -qF 'Update? [y/n]' "`$VASMA" \
     && ! grep -qF 'Upgrade? [y/n]' "`$VASMA"; then
    log "ERROR: vasma update prompt anchors missing; refusing"
    exit 12
  fi
}
verify_vasma_anchors

current_singbox_version() {
  "`$SINGBOX_BINARY" version | awk '/^sing-box version/ { print "v" `$3 }'
}

vasma_visible_stable_singbox_version() {
  curl -fsSL --connect-timeout 10 --max-time 30 "https://api.github.com/repos/SagerNet/sing-box/releases/latest" |
    jq -r '.tag_name // empty'
}

backup_route_state() {
  ROUTE_BACKUP_DIR="`$(mktemp -d /var/backups/v2ray-agent-route.XXXXXX)"
  chmod 700 "`$ROUTE_BACKUP_DIR"
  if [ -e "`$SINGBOX_ROUTE_FRAGMENT" ]; then
    cp -a "`$SINGBOX_ROUTE_FRAGMENT" "`$ROUTE_BACKUP_DIR/route-fragment"
  else
    : > "`$ROUTE_BACKUP_DIR/route-fragment.missing"
  fi
  if [ -e "`$SINGBOX_OLD_GOOGLE_FRAGMENT" ]; then
    cp -a "`$SINGBOX_OLD_GOOGLE_FRAGMENT" "`$ROUTE_BACKUP_DIR/old-google-fragment"
  else
    : > "`$ROUTE_BACKUP_DIR/old-google-fragment.missing"
  fi
  if [ -e "`$SINGBOX_LEGACY_FRAGMENT" ]; then
    cp -a "`$SINGBOX_LEGACY_FRAGMENT" "`$ROUTE_BACKUP_DIR/legacy-global-fragment"
  else
    : > "`$ROUTE_BACKUP_DIR/legacy-global-fragment.missing"
  fi
  if [ -f "`$SINGBOX_CONFIG" ]; then
    cp -a "`$SINGBOX_CONFIG" "`$ROUTE_BACKUP_DIR/config.json"
  else
    : > "`$ROUTE_BACKUP_DIR/config.json.missing"
  fi
}

restore_route_state() {
  [ -n "`$ROUTE_BACKUP_DIR" ] || return 0
  if [ -f "`$ROUTE_BACKUP_DIR/route-fragment.missing" ]; then
    rm -f "`$SINGBOX_ROUTE_FRAGMENT"
  else
    cp -a "`$ROUTE_BACKUP_DIR/route-fragment" "`$SINGBOX_ROUTE_FRAGMENT"
  fi
  if [ -f "`$ROUTE_BACKUP_DIR/old-google-fragment.missing" ]; then
    rm -f "`$SINGBOX_OLD_GOOGLE_FRAGMENT"
  else
    cp -a "`$ROUTE_BACKUP_DIR/old-google-fragment" "`$SINGBOX_OLD_GOOGLE_FRAGMENT"
  fi
  if [ -f "`$ROUTE_BACKUP_DIR/legacy-global-fragment.missing" ]; then
    rm -f "`$SINGBOX_LEGACY_FRAGMENT"
  else
    cp -a "`$ROUTE_BACKUP_DIR/legacy-global-fragment" "`$SINGBOX_LEGACY_FRAGMENT"
  fi
  if [ -f "`$ROUTE_BACKUP_DIR/config.json.missing" ]; then
    rm -f "`$SINGBOX_CONFIG"
  else
    cp -a "`$ROUTE_BACKUP_DIR/config.json" "`$SINGBOX_CONFIG"
  fi
}

assert_google_ipv4_route() {
  path="`$1"
  jq -e '([.route.rules[] | select(.action == "resolve" and .strategy == "ipv4_only")] | length) == 1 and ([.route.rules[] | select(.action == "resolve" and .strategy == "ipv4_only")] | .[0].domain_suffix) == [$sbGoogleDomainsJson]' "`$path" >/dev/null
}

source_has_google_ipv4_route() {
  local source_file
  while IFS= read -r -d '' source_file; do
    if jq -e '([.route.rules[] | select(.action == "resolve" and .strategy == "ipv4_only")] | length) == 1 and ([.route.rules[] | select(.action == "resolve" and .strategy == "ipv4_only")] | .[0].domain_suffix) == [$sbGoogleDomainsJson]' "`$source_file" >/dev/null 2>&1; then
      return 0
    fi
  done < <(find "`$SINGBOX_SOURCE_DIR" -maxdepth 1 -type f -name '*.json' -print0)
  return 1
}

ensure_google_ipv4_route() {
  ROUTE_CHANGED=0
  CONFIG_CHANGED=0
  if [ -e "`$SINGBOX_OLD_GOOGLE_FRAGMENT" ] || [ -e "`$SINGBOX_LEGACY_FRAGMENT" ]; then
    if [ -z "`$ROUTE_BACKUP_DIR" ]; then
      backup_route_state
    fi
    rm -f "`$SINGBOX_OLD_GOOGLE_FRAGMENT" "`$SINGBOX_LEGACY_FRAGMENT"
    ROUTE_CHANGED=1
  fi
  if [ ! -d "`$SINGBOX_SOURCE_DIR" ]; then
    log "ERROR: sing-box source config directory missing; durable Google/Gemini IPv4 route cannot be enforced"
    return 1
  fi
  if [ -z "`$ROUTE_BACKUP_DIR" ]; then
    backup_route_state
  fi
  config_hash_before=missing
  if [ -f "`$SINGBOX_CONFIG" ]; then
    config_hash_before="`$(sha256sum "`$SINGBOX_CONFIG" | awk '{print `$1}')"
  fi
  if ! source_has_google_ipv4_route; then
    candidate="`$(mktemp "`$SINGBOX_ROUTE_FRAGMENT.tmp.XXXXXX")"
    trap 'rm -f -- "`${candidate:-}"' RETURN
    cat > "`$candidate" <<'VPS_IPV4_ONLY_EOF'
{
  "route": {
    "rules": [
      {
        "domain_suffix": [$sbGoogleDomainsJson],
        "action": "resolve",
        "strategy": "ipv4_only"
      }
    ]
  }
}
VPS_IPV4_ONLY_EOF
    # This function runs in a condition context (verify_current_singbox is
    # called with "|| return 1"), where bash disables errexit -- so the explicit
    # guards are what stop an unvalidated fragment from being published. Without
    # them a failed jq/chmod still reached mv and left a bad fragment in the
    # source directory.
    if ! jq empty "`$candidate"; then
      log "ERROR: generated sing-box IPv4 route fragment is not valid JSON"
      rm -f -- "`$candidate"
      return 1
    fi
    if ! chmod --reference="`$SINGBOX_SOURCE_DIR" "`$candidate" 2>/dev/null &&
       ! chmod 644 "`$candidate"; then
      log "ERROR: unable to set permissions on the sing-box route fragment"
      rm -f -- "`$candidate"
      return 1
    fi
    chown --reference="`$SINGBOX_SOURCE_DIR" "`$candidate" 2>/dev/null || true
    if ! mv -f "`$candidate" "`$SINGBOX_ROUTE_FRAGMENT"; then
      log "ERROR: unable to publish the sing-box route fragment"
      rm -f -- "`$candidate"
      return 1
    fi
    candidate=''
    trap - RETURN
    ROUTE_CHANGED=1
    log "INFO: projected durable Google/Gemini IPv4 route fragment=`$SINGBOX_ROUTE_FRAGMENT"
  fi
  # Explicit failure handling: this function is called in a condition context
  # from verify_current_singbox, so errexit will not abort on a failed merge
  # or a failed route assertion, and the route backup must only be discarded
  # after the merged config is proven to satisfy the contract.
  if ! "`$SINGBOX_BINARY" merge config.json -C "`$SINGBOX_SOURCE_DIR/" -D "`$SINGBOX_CONF_DIR/" >> "`$LOG" 2>&1; then
    log "ERROR: sing-box config merge failed; keeping pre-merge state"
    return 1
  fi
  config_hash_after="`$(sha256sum "`$SINGBOX_CONFIG" | awk '{print `$1}')"
  if [ "`$config_hash_before" != "`$config_hash_after" ]; then
    CONFIG_CHANGED=1
    log "INFO: merged sing-box config changed; runtime restart required"
  fi
  assert_google_ipv4_route "`$SINGBOX_CONFIG" || return 1
  if [ "`$ROUTE_CHANGED" = '0' ] && [ "`$CONFIG_CHANGED" = '0' ]; then
    rm -rf -- "`$ROUTE_BACKUP_DIR"
    ROUTE_BACKUP_DIR=""
  fi
}

verify_current_singbox() {
  # See verify_current_xray: errexit is ignored inside a function called in a
  # condition context, so every step must short-circuit explicitly.
  ensure_google_ipv4_route || return 1
  if [ "`$ROUTE_CHANGED" = '1' ] || [ "`$CONFIG_CHANGED" = '1' ]; then
    service_restart sing-box || return 1
  fi
  service_is_active sing-box || return 1
  "`$SINGBOX_BINARY" check -c "`$SINGBOX_CONFIG" >> "`$LOG" 2>&1 || return 1
  assert_google_ipv4_route "`$SINGBOX_CONFIG" || return 1
}

verify_target_singbox() {
  # See verify_target_xray: the pinned version/SHA-256 assertions are the
  # fail-closed contract and must not rely on errexit.
  [ "`$(current_singbox_version)" = "`$TARGET_VERSION" ] || return 1
  [ "`$(sha256sum "`$SINGBOX_BINARY" | awk '{print `$1}')" = "`$EXPECTED_SHA256" ] || return 1
  verify_current_singbox || return 1
}

prune_core_backups() {
  # Bounded retention for this lane's own backup family. Without it the weekly
  # upgrade accumulates a full binary + conf snapshot per release forever.
  # Only ever runs after a verified success, and never touches the backup this
  # run just created (it stays the rollback source until the next success).
  # Best effort by design: under `set -o pipefail` a prune failure must never
  # turn an otherwise successful upgrade into a non-zero cron result.
  local keep=8 entry
  find "`$CORE_BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name 'v2ray-agent-core-update.*' -printf '%T@ %p\n' 2>/dev/null |
    sort -rn |
    tail -n +`$((keep + 1)) |
    cut -d' ' -f2- |
    while IFS= read -r entry; do
      if [ "`$entry" = "`$BACKUP_DIR" ]; then
        continue
      fi
      rm -rf -- "`$entry" 2>/dev/null || log "WARN: backup prune failed path=`$entry"
    done || true
  log "PRUNE scope=core_backups policy=keep_`$keep"
}

restore_singbox() {
  if [ -z "`$BACKUP_DIR" ] || [ ! -f "`$BACKUP_DIR/sing-box" ]; then
    log "ERROR: sing-box rollback backup is missing"
    return 1
  fi
  if ! restore_singbox_conf "`$BACKUP_DIR/conf" "`$SINGBOX_CONF_DIR" ||
     ! restore_binary "`$BACKUP_DIR/sing-box" "`$SINGBOX_BINARY"; then
    log "ERROR: restoring pre-update sing-box binary/configuration failed"
    return 1
  fi
  if ! service_restart sing-box; then
    log "ERROR: sing-box restart after rollback failed"
    return 1
  fi
  if ! verify_current_singbox; then
    log "ERROR: sing-box service/config verification after rollback failed"
    return 1
  fi
  UPDATE_STARTED=0
  log "ROLLBACK_VERIFIED backup=`$BACKUP_DIR"
}

log "========== vasma sing-box update start =========="
current_version="`$(current_singbox_version)"
if [ "`$current_version" = "`$TARGET_VERSION" ] && [ "`$(sha256sum "`$SINGBOX_BINARY" | awk '{print `$1}')" = "`$EXPECTED_SHA256" ]; then
  verify_current_singbox
  log "INFO: pinned sing-box version and hash already match; skip reinstall"
  exit 0
fi
if ! latest_version="`$(vasma_visible_stable_singbox_version)"; then
  log "UNVERIFIED: unable to query latest stable sing-box version; keep and verify current installation"
  verify_current_singbox
  log "========== vasma sing-box update skipped =========="
  exit 10
fi
if [ -z "`$latest_version" ]; then
  log "UNVERIFIED: vasma-visible stable sing-box version is empty; skip update to avoid empty download URL"
  verify_current_singbox
  log "========== vasma sing-box update skipped =========="
  exit 10
fi
if [ "`$current_version" = "`$latest_version" ]; then
  log "INFO: current sing-box version `$current_version equals vasma-visible latest but hash differs; reinstalling pinned target"
fi
if [ "`$latest_version" != "`$TARGET_VERSION" ]; then
  log "UNVERIFIED: upstream latest `$latest_version does not equal pinned target `$TARGET_VERSION; skip vasma"
  verify_current_singbox
  exit 10
fi
BACKUP_DIR="`$(mktemp -d "`$CORE_BACKUP_ROOT"/v2ray-agent-core-update.XXXXXX)"
chmod 700 "`$BACKUP_DIR"
cp -a "`$SINGBOX_BINARY" "`$BACKUP_DIR/sing-box"
cp -a "`$SINGBOX_CONF_DIR" "`$BACKUP_DIR/conf"
UPDATE_STARTED=1
printf '16\n2\n1\ny\n' | "`$VASMA" >> "`$LOG" 2>&1
if ! verify_target_singbox; then
  log "ERROR: pinned sing-box version/hash/config verification failed"
  restore_singbox || log "ROLLBACK_FAILED backup=`$BACKUP_DIR"
  exit 11
fi
UPDATE_STARTED=0
trap - ERR HUP INT TERM
log "========== vasma sing-box update done =========="
prune_core_backups
EOF
  sed -i "s|__LOCK_FILE__|`$lock_file|g; s/__TARGET_VERSION__/`$target_version/; s/__EXPECTED_SHA256__/`$expected_sha256/; s/__EXPECTED_VASMA_SHA256__/`$expected_vasma_sha256/" "`$singbox_script"
  chmod 755 "`$singbox_script"
}

install_cron() {
  tmp="`$(mktemp)"
  current="`$(mktemp)"
  error="`$(mktemp)"
  if ! read_crontab_or_empty "`$current" "`$error"; then
    rm -f "`$tmp" "`$current" "`$error"
    return 1
  fi
  sed -E '/\/etc\/v2ray-agent\/auto_update_(xray|singbox)\.sh/d' "`$current" > "`$tmp"
  if ! crontab "`$tmp"; then
    rm -f "`$tmp" "`$current" "`$error"
    return 1
  fi
  rm -f "`$tmp" "`$current" "`$error"
  {
    printf 'SHELL=/bin/bash\n'
    if [ -e "`$xray_script" ]; then
      lane_schedule="`$xray_lane_schedule"
      if [ "`$kernel" = 'xray' ]; then lane_schedule="`$schedule"; fi
      printf '%s root /bin/bash %s\n' "`$lane_schedule" "`$xray_script"
    fi
    if [ -e "`$singbox_script" ]; then
      lane_schedule="`$singbox_lane_schedule"
      if [ "`$kernel" = 'sing-box' ]; then lane_schedule="`$schedule"; fi
      printf '%s root /bin/bash %s\n' "`$lane_schedule" "`$singbox_script"
    fi
  } > "`$cron_file"
  chmod 644 "`$cron_file"
}

prune_deploy_backups() {
  local keep=8 entry removed=0
  while IFS= read -r entry; do
    if rm -rf -- "`$entry"; then
      removed="`$((removed + 1))"
    else
      echo "PRUNE_FAILED path=`$entry" >&2
      return 0
    fi
  done < <(
    find /var/backups -mindepth 1 -maxdepth 1 -type d \
      -name 'v2ray-agent-maint.*' -printf '%T@ %p\n' |
      sort -rn | tail -n +`$((keep + 1)) | cut -d' ' -f2-
  )
  echo "PRUNE scope=kernel_deploy_backups removed=`$removed policy=keep_`$keep"
}

require_vasma
if [ "`$apply" = '1' ]; then
  require_update_dependencies
  require_vasma_pin
  if [ -z "`$target_version" ] || [ -z "`$expected_sha256" ]; then
    echo 'apply requires a version and SHA-256 pin for the selected core' >&2
    exit 6
  fi
  if [ "`$(id -u)" != '0' ]; then
    echo 'apply requires root' >&2
    exit 4
  fi
  exec 9>"`$lock_file"
  if ! flock -n 9; then
    echo "REFUSE busy lock=`$lock_file" >&2
    exit 75
  fi
fi

if [ "`$apply" = '1' ]; then
  backup_dir="`$(mktemp -d /var/backups/v2ray-agent-maint.XXXXXX)"
  chmod 700 "`$backup_dir"
  backup_apply_state
  trap rollback_apply ERR
  trap 'rollback_apply 130' INT
  trap 'rollback_apply 143' TERM
  trap 'rollback_apply 129' HUP
  if [ "`$kernel" = 'xray' ]; then
    write_xray_wrapper
    if [ "`$keep_other_wrapper" != '1' ]; then
      rm -f "`$singbox_script"
    fi
  else
    write_singbox_wrapper
    if [ "`$keep_other_wrapper" != '1' ]; then
      rm -f "`$xray_script"
    fi
  fi
  install_cron
  trap - ERR HUP INT TERM
  prune_deploy_backups
  echo "APPLY_BACKUP_DIR=`$backup_dir"
fi

echo '==vasma=='
vasma_probe_path=''
for candidate in /usr/bin/vasma /usr/sbin/vasma; do
  if [ -x "`$candidate" ]; then vasma_probe_path="`$candidate"; break; fi
done
ls -l "`$vasma_probe_path" /etc/v2ray-agent/install.sh 2>/dev/null || true
if [ -n "`$vasma_probe_path" ]; then
  sha256sum "`$vasma_probe_path" 2>/dev/null || true
fi
grep -oE '当前版本：v[0-9.]+' /etc/v2ray-agent/install.sh 2>/dev/null | head -1 || true
if [ -z "`$vasma_probe_path" ] || ! grep -qF 'coreVersionManageMenu' "`$vasma_probe_path" 2>/dev/null; then
  echo 'anchors:missing'
else
  echo 'anchors:present'
fi
echo '==selected-kernel=='
echo "`$kernel"
echo '==cron=='
echo '--crontab-legacy--'
crontab -l 2>/dev/null | sed -n -E '/auto_update_(xray|singbox)\.sh/p' || true
echo "--`$cron_file--"
if [ -e "`$cron_file" ]; then
  cat "`$cron_file"
else
  echo missing
fi
echo '==scripts=='
for f in "`$xray_script" "`$singbox_script"; do
  echo "--`$f--"
  if [ -e "`$f" ]; then
    ls -l "`$f"
    grep -nE 'vasma|printf|github|wget|curl|REPO=|Xray-core|sing-box|Menu path|ipv4_only|verify_vasma_anchors' "`$f" || true
    bash -n "`$f"
    echo syntax-ok
  else
    echo missing
  fi
done
echo '==xray-domain-strategy=='
if [ -f /etc/v2ray-agent/xray/conf/z_direct_outbound.json ]; then
  python3 - <<'PY'
import json
from pathlib import Path

path = Path('/etc/v2ray-agent/xray/conf/z_direct_outbound.json')
try:
    data = json.loads(path.read_text(encoding='utf-8'))
except Exception:
    print('z_direct_domain_strategy=invalid')
else:
    found = False
    for outbound in data.get('outbounds', []):
        if outbound.get('protocol') != 'freedom':
            continue
        found = True
        settings = outbound.get('settings') or {}
        sockopt = outbound.get('sockopt') or {}
        if 'domainStrategy' in settings:
            print(f"z_direct_domain_strategy=legacy_settings value={settings['domainStrategy']}")
        elif 'domainStrategy' in sockopt:
            print(f"z_direct_domain_strategy=sockopt value={sockopt['domainStrategy']}")
        else:
            print('z_direct_domain_strategy=unset')
    if not found:
        print('z_direct_domain_strategy=missing')
PY
else
  echo 'z_direct_domain_strategy=file-missing'
fi
echo '==kernel-pin=='
# Recurrence guard (2026-10-23, 2026-10-29): a vasma script update rewrites
# /usr/bin/vasma bytes and silently invalidates the wrapper's embedded
# EXPECTED_VASMA_SHA256, so the next weekly run fails closed with exit 13
# before any gate saw it coming. The read lane compares both embedded pins
# against live state. The live vasma hash is echoed as context evidence;
# embedded pins stay inside the wrapper, so no matched trust pair is printed.
live_vasma_sha256=''
for candidate in /usr/bin/vasma /usr/sbin/vasma; do
  if [ -x "`$candidate" ]; then
    live_vasma_sha256="`$(sha256sum "`$candidate" | awk '{print `$1}')"
    break
  fi
done
echo "vasma_live_sha256=`${live_vasma_sha256:-missing}"
for f in "`$xray_script" "`$singbox_script"; do
  if [ ! -e "`$f" ]; then
    echo "pin_freshness script=`$f state=missing vasma_pin=missing binary_pin=missing pinned_version=unknown"
    continue
  fi
  pinned_version="`$(sed -n 's/^TARGET_VERSION="\(.*\)"/\1/p' "`$f" | head -1)"
  pinned_sha256="`$(sed -n 's/^EXPECTED_SHA256="\([0-9a-fA-F]*\)"/\1/p' "`$f" | head -1)"
  pinned_vasma_sha256="`$(sed -n 's/^EXPECTED_VASMA_SHA256="\([0-9a-fA-F]*\)"/\1/p' "`$f" | head -1)"
  case "`$f" in
    "`$xray_script") live_binary=/etc/v2ray-agent/xray/xray ;;
    *) live_binary=/etc/v2ray-agent/sing-box/sing-box ;;
  esac
  live_binary_sha256=''
  if [ -x "`$live_binary" ]; then
    live_binary_sha256="`$(sha256sum "`$live_binary" | awk '{print `$1}')"
  fi
  vasma_state=missing
  if [ -n "`$pinned_vasma_sha256" ]; then
    if [ -z "`$live_vasma_sha256" ]; then
      vasma_state=absent
    elif [ "`$pinned_vasma_sha256" = "`$live_vasma_sha256" ]; then
      vasma_state=fresh
    else
      vasma_state=stale
    fi
  fi
  binary_state=missing
  if [ -n "`$pinned_sha256" ]; then
    binary_state=stale
    if [ "`$pinned_sha256" = "`$live_binary_sha256" ]; then
      binary_state=fresh
    fi
  fi
  echo "pin_freshness script=`$f vasma_pin=`$vasma_state binary_pin=`$binary_state pinned_version=`${pinned_version:-unset}"
done
echo '==kernel-update-log=='
# Local visibility for the weekly cron outcome. Only the wrappers' own
# structured marker lines are surfaced; the raw vasma transcript stays in the
# remote log because it can carry node and subscription details. UNVERIFIED
# means the upstream latest release no longer equals the projected pin: safe
# (nothing is upgraded) but the pin backlog becomes visible here instead of
# silently aging in a remote log no gate reads.
for log_file in /etc/v2ray-agent/crontab_xray_update.log /etc/v2ray-agent/crontab_singbox_update.log; do
  echo "--`$log_file--"
  if [ -e "`$log_file" ]; then
    grep -E 'UNVERIFIED|ROLLBACK_VERIFIED|ROLLBACK_FAILED|DEFERRED_BUSY|update start|update done|update skipped|skip reinstall|ERROR: |WARN: ' "`$log_file" 2>/dev/null | tail -n 8 || true
  else
    echo missing
  fi
done
echo '==proxy-camouflage=='
# Report-only anti-blocking hygiene. These are the fields GFW-style active
# probing has historically used to tell a REALITY/Hysteria2 endpoint apart from
# a genuine site; drift here lowers the cost of blocking the IP/port, but it is
# vasma-owned generated config, so this section never edits or aborts -- it only
# surfaces verdicts for the operator. No key material or credential values are
# printed: only booleans, list lengths and the configuration files that carry
# them.
if [ -d /etc/v2ray-agent/xray/conf ]; then
  python3 - <<'PY' 2>/dev/null || echo 'reality_summary=unavailable'
import glob
import json

def empty_sid(short_ids):
    return 'yes' if any(s == '' for s in short_ids) else 'no'

for path in sorted(glob.glob('/etc/v2ray-agent/xray/conf/*.json')):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for ib in data.get('inbounds', []) or []:
        rs = (ib.get('streamSettings') or {}).get('realitySettings')
        if not rs:
            continue
        names = rs.get('serverNames') or []
        sids = rs.get('shortIds') or []
        print(
            f"reality inbound={ib.get('tag') or ib.get('port')} "
            f"server_names={len(names)} "
            f"empty_short_id={empty_sid(sids)} "
            f"min_client_ver={rs.get('minClientVer') or 'unset'} "
            f"target_configured={'yes' if rs.get('target') else 'no'}"
        )
PY
fi
if [ -f /etc/v2ray-agent/sing-box/conf/config/06_hysteria2_inbounds.json ]; then
  python3 - <<'PY' 2>/dev/null || echo 'hysteria2_summary=unavailable'
import json

path = '/etc/v2ray-agent/sing-box/conf/config/06_hysteria2_inbounds.json'
try:
    data = json.load(open(path, encoding='utf-8'))
except Exception:
    print('hysteria2_summary=invalid')
else:
    for ib in data.get('inbounds', []) or []:
        if ib.get('type') != 'hysteria2':
            continue
        obfs = ib.get('obfs') or {}
        print(
            f"hysteria2 listen_port={ib.get('listen_port')} "
            f"obfs={obfs.get('type') or 'none'} "
            f"bands={'set' if ib.get('up_mbps') or ib.get('down_mbps') else 'unset'}"
        )
PY
fi
if [ -f /etc/v2ray-agent/sing-box/conf/config/07_VLESS_vision_reality_inbounds.json ]; then
  python3 - <<'PY' 2>/dev/null || echo 'singbox_reality_summary=unavailable'
import json

path = '/etc/v2ray-agent/sing-box/conf/config/07_VLESS_vision_reality_inbounds.json'
try:
    data = json.load(open(path, encoding='utf-8'))
except Exception:
    print('singbox_reality_summary=invalid')
else:
    for ib in data.get('inbounds', []) or []:
        reality = ((ib.get('tls') or {}).get('reality') or {})
        if not reality:
            continue
        sids = reality.get('short_id') or []
        hs = reality.get('handshake') or {}
        flow = ' '.join(u.get('flow', '') for u in ib.get('users', []) or []).strip()
        print(
            f"singbox_reality listen_port={ib.get('listen_port')} "
            f"handshake_server={hs.get('server') or 'unset'} "
            f"empty_short_id={'yes' if any(s == '' for s in sids) else 'no'} "
            f"flow={flow or 'none'}"
        )
PY
fi
for conf in /etc/nginx/conf.d/subscribe.conf /etc/nginx/conf.d/reality-handshake.conf; do
  if [ -f "`$conf" ]; then
    echo "camouflage_dest `$conf"
  fi
done
# Decoy-page state: a stock "Welcome to nginx!" root is itself a fingerprint.
# Report the verdict so nginx_camouflage_site.ps1 drift is visible here too.
if [ -f /usr/share/nginx/html/index.html ]; then
  if grep -qE 'Welcome to nginx!|If you see this page' /usr/share/nginx/html/index.html 2>/dev/null; then
    echo 'camouflage_root=stock-default'
  elif [ -f /usr/share/nginx/html/en/index.html ] && cmp -s /usr/share/nginx/html/index.html /usr/share/nginx/html/en/index.html; then
    echo 'camouflage_root=decoy-applied'
  else
    echo 'camouflage_root=custom'
  fi
else
  echo 'camouflage_root=missing'
fi
# Hysteria2 obfs lane: the additive 98_ fragment is projected by
# hysteria2_obfs_lane.ps1; report whether it is present and listening.
obfs_frag=/etc/v2ray-agent/sing-box/conf/config/98_vps_ssh_launcher_hysteria2_obfs.json
if [ -f "`$obfs_frag" ]; then
  obfs_port=`$(python3 -c "import json,sys;print((json.load(open(sys.argv[1])).get('inbounds') or [{}])[0].get('listen_port',''))" "`$obfs_frag" 2>/dev/null || true)
  if [ -n "`$obfs_port" ] && ss -lun 2>/dev/null | grep -q ":`$obfs_port "; then
    echo "obfs_lane=present listening=yes port=`$obfs_port"
  else
    echo "obfs_lane=present listening=no port=`${obfs_port:-?}"
  fi
else
  echo 'obfs_lane=absent'
fi
if [ "`$apply" = '1' ]; then
  trap - ERR HUP INT TERM
fi
"@

Invoke-LauncherRemoteCommand -Python $script:Python -ProjectRoot $repoRoot -Config $Config -Profile $Profile -Command $remoteCommand -RemoteTempPrefix "vasma-kernel"
