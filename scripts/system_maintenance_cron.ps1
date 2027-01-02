#requires -Version 7
param(
  [string]$Config,
  [Parameter(Mandatory = $true)]
  [ValidateSet("bwg", "zz", "aliyun")]
  [string]$Profile,
  [string]$Schedule = "",
  [switch]$PreserveAutoReboot,
  [switch]$EnableAutoReboot,
  [switch]$Apply
)

# Monthly apt system maintenance (upgrade + cleanup) on one VPS.
# Schedule uses the server's local time: bwg/zz run in UTC, so their default
# "0 14 1 * *" fires at 22:00 UTC+8 on day 1 of every month; aliyun runs in
# Asia/Shanghai (UTC+8), so its default "0 4 1 * *" fires at 04:00 CST on day 1
# (outside daytime traffic, 02:20 keepalive, and 06:00 unattended-upgrades).
# Default is a read-only probe; -Apply installs the wrapper and the cron line
# with backup + rollback. bwg/aliyun never reboot automatically unless
# explicitly configured. zz can explicitly preserve its existing reviewed
# AUTO_REBOOT_ON_MAINT=1 delay=15 policy.

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
. (Join-Path $PSScriptRoot "lib\project_environment.ps1")

Initialize-WindowsProcessEnvironment
if ([string]::IsNullOrWhiteSpace($Schedule)) {
  $Schedule = if ($Profile -eq "aliyun") { "0 4 1 * *" } else { "0 14 1 * *" }
}
if ($Schedule -notmatch '^[0-9*,/\-]+ [0-9*,/\-]+ [0-9*,/\-]+ [0-9*,/\-]+ [0-9*,/\-]+$') {
  throw "Schedule must be a five-field cron expression."
}
$script:Python = Resolve-ProjectPython -ProjectRoot $repoRoot -AllowPyLauncher

$Config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot -Config $Config
if (-not (Test-Path -LiteralPath $Config)) {
  throw "Config file not found: $Config"
}
if ($PreserveAutoReboot -and $Profile -ne "zz") {
  throw "-PreserveAutoReboot is restricted to profile zz."
}

$applyValue = if ($Apply) { "1" } else { "0" }
$preserveAutoRebootValue = if ($PreserveAutoReboot) { "1" } else { "0" }
$enableAutoRebootValue = if ($EnableAutoReboot) { "1" } else { "0" }

$remoteCommand = @"
set -Eeuo pipefail
profile='__PROFILE__'
schedule='$Schedule'
apply='$applyValue'
preserve_auto_reboot='__PRESERVE_AUTO_REBOOT__'
enable_auto_reboot='__ENABLE_AUTO_REBOOT__'
maintenance_script='/usr/local/sbin/monthly-maintenance.sh'
cron_file='/etc/cron.d/vps-launcher-monthly-maintenance'
logrotate_file='/etc/logrotate.d/vps-launcher-monthly-maintenance'
lock_file='/run/vps-ssh-launcher-maintenance.lock'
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
  backup_file "`$maintenance_script" maintenance-wrapper
  backup_file "`$cron_file" cron-file
  backup_file "`$logrotate_file" logrotate-file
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
  restore_file "`$maintenance_script" maintenance-wrapper || rollback_failed=1
  restore_file "`$cron_file" cron-file || rollback_failed=1
  restore_file "`$logrotate_file" logrotate-file || rollback_failed=1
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

write_maintenance_wrapper() {
  cat > "`$maintenance_script" <<'EOF'
#!/usr/bin/env bash
# Monthly system maintenance for apt-based hosts.
# Steps: apt-get update + upgrade (including required new packages) +
# autoremove --purge + autoclean, then a 30-day journal vacuum. Reboot is
# disabled unless the root-owned cron injects the reviewed zz policy.
# Manual trigger rule: run this wrapper as the only remote command, verify in a
# second SSH command, and never trigger multiple VPS maintenance in parallel.
set -uo pipefail
LOG="/var/log/monthly-maintenance.log"
LOCK_FILE="/run/vps-ssh-launcher-maintenance.lock"
STATUS_DIR="/var/lib/vps-ssh-launcher/maintenance-status"
STATUS_FILE="`$STATUS_DIR/monthly-maintenance.status"
STATUS_STARTED_AT="`$(date -u +%FT%TZ)"
AUTO_REBOOT_ON_MAINT="`${AUTO_REBOOT_ON_MAINT:-0}"
AUTO_REBOOT_DELAY_MIN="`${AUTO_REBOOT_DELAY_MIN:-15}"

write_status() {
  # Best effort only: status persistence must never change the maintenance
  # result or mask an apt/verification failure.
  local result="`$1" code="`$2" finished tmp
  finished="`$(date -u +%FT%TZ)"
  mkdir -m 700 -p "`$STATUS_DIR" 2>/dev/null || return 0
  tmp="`$(mktemp "`$STATUS_FILE.XXXXXX" 2>/dev/null || true)"
  [ -n "`$tmp" ] || return 0
  {
    printf 'name=monthly-maintenance\n'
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
  if [ "`$code" -eq 0 ]; then
    result=success
  elif [ "`$code" -eq 75 ]; then
    result=busy
  fi
  write_status "`$result" "`$code"
  exit "`$code"
}

log() { echo "[`$(date '+%Y-%m-%d %H:%M:%S')] `$*" >> "`$LOG"; }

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

kernel_meta_package() (
  # A running kernel installed as linux-image-<abi> does not keep the
  # distribution's meta package installed. When that meta package is absent,
  # apt-get upgrade --with-new-pkgs cannot see kernels whose ABI package name
  # changes. Select the matching supported meta package from the running flavor.
  [ -r /etc/os-release ] || exit 1
  . /etc/os-release
  running="`$(uname -r)"
  flavor="`${running##*-}"
  case "`${ID:-}:`${flavor}" in
    ubuntu:generic) printf '%s\n' linux-image-generic ;;
    debian:amd64) printf '%s\n' linux-image-amd64 ;;
    *) return 1 ;;
  esac
)

latest_installed_kernel() {
  command -v dpkg-query >/dev/null 2>&1 || return 1
  dpkg-query -W -f='`${Package}\n' 'linux-image-[0-9]*' 2>/dev/null |
    sed 's/^linux-image-//' |
    sort -V |
    tail -n 1
}

verify_proxy_services() {
  local checked=0 failed=0
  if [ -x /etc/v2ray-agent/xray/xray ] && [ -d /etc/v2ray-agent/xray/conf ]; then
    checked=1
    if ! /etc/v2ray-agent/xray/xray run -test -confdir /etc/v2ray-agent/xray/conf >> "`$LOG" 2>&1 ||
       ! service_is_active xray; then
      log "ERROR: Xray post-maintenance verification failed"
      failed=1
    fi
  fi
  if [ -x /etc/v2ray-agent/sing-box/sing-box ] && [ -f /etc/v2ray-agent/sing-box/conf/config.json ]; then
    checked=1
    if ! /etc/v2ray-agent/sing-box/sing-box check -c /etc/v2ray-agent/sing-box/conf/config.json >> "`$LOG" 2>&1 ||
       ! service_is_active sing-box; then
      log "ERROR: sing-box post-maintenance verification failed"
      failed=1
    fi
  fi
  if command -v nginx >/dev/null 2>&1; then
    checked=1
    if ! nginx -t >> "`$LOG" 2>&1; then
      log "ERROR: Nginx post-maintenance configuration test failed"
      failed=1
    fi
    if ! service_is_active nginx; then
      log "ERROR: Nginx post-maintenance service verification failed"
      failed=1
    fi
  fi
  if command -v fail2ban-client >/dev/null 2>&1; then
    checked=1
    if ! fail2ban-client ping >/dev/null 2>&1; then
      log "ERROR: fail2ban post-maintenance verification failed"
      failed=1
    fi
  fi
  if command -v systemctl >/dev/null 2>&1; then
    for unit in cpa-admission-cn.service frps.service; do
      if systemctl is-enabled --quiet "`$unit" 2>/dev/null; then
        checked=1
        if ! service_is_active "`$unit"; then
          log "ERROR: `$unit post-maintenance verification failed"
          failed=1
        fi
      fi
    done
  fi
  if [ "`$checked" -eq 0 ]; then
    log "INFO: no managed proxy service detected; service verification skipped"
  else
    log "INFO: managed proxy services verified after apt phase"
  fi
  return "`$failed"
}

exec 9>"`$LOCK_FILE"
if ! flock -n 9; then
  log "DEFERRED_BUSY: another maintenance/update job is already running"
  exit 75
fi
trap status_on_exit EXIT
write_status running 0

if ! command -v apt-get >/dev/null 2>&1; then
  log "ERROR: apt-get not available; wrapper only supports apt-based hosts"
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
# DPkg::Lock::Timeout makes apt wait for the dpkg frontend lock instead of
# failing immediately. The shared flock only serialises this repo's own
# maintenance entries; it cannot exclude the host's unattended-upgrades timer,
# and a lock collision used to end the whole monthly run as a hard failure.
APT_LOCK_OPTS=(-o DPkg::Lock::Timeout=600)
APT_OPTS=(-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "`${APT_LOCK_OPTS[@]}" -y)
fail=0
FAILURE_REASONS=""

record_failure() {
  local reason="`$1"
  fail=1
  if [ -z "`$FAILURE_REASONS" ]; then
    FAILURE_REASONS="`$reason"
  else
    FAILURE_REASONS="`$FAILURE_REASONS,`$reason"
  fi
  log "ERROR: `$reason"
}

package_state_sha() {
  if ! command -v dpkg-query >/dev/null 2>&1; then
    printf 'unavailable\n'
    return 0
  fi
  dpkg-query -W -f='`${binary:Package}\t`${Status}\t`${Version}\n' 2>/dev/null |
    LC_ALL=C sort |
    sha256sum |
    awk '{print `$1}'
}

step() {
  local name="`$1"; shift
  log "INFO: `$name"
  if ! "`$@" >> "`$LOG" 2>&1; then
    record_failure "`$name"
  fi
}

log "========== monthly maintenance start =========="
# Snapshot running containers before the apt phase: upgrades that touch
# docker-ce/glibc can bounce the daemon, and restart=always containers are
# expected to come back on their own. A present-but-unreachable daemon blocks
# package changes because its workloads cannot be verified afterwards.
DOCKER_SNAPSHOT_VALID=0
DOCKER_SNAPSHOT=""
DOCKER_SERVICE_ACTIVE_OR_ENABLED=0
if command -v docker >/dev/null 2>&1; then
  if ! command -v systemctl >/dev/null 2>&1 ||
     systemctl is-active --quiet docker.service 2>/dev/null ||
     systemctl is-enabled --quiet docker.service 2>/dev/null; then
    DOCKER_SERVICE_ACTIVE_OR_ENABLED=1
    if ! docker info >/dev/null 2>&1; then
      record_failure "docker-daemon-preflight"
    elif ! DOCKER_SNAPSHOT="`$(docker ps --format '{{.Names}}' | sort)"; then
      record_failure "docker-container-inventory-preflight"
    else
      DOCKER_SNAPSHOT_VALID=1
      log "INFO: docker containers before upgrade: `$(printf '%s\n' "`$DOCKER_SNAPSHOT" | tr '\n' ' ')"
    fi
  else
    log "INFO: docker-daemon-preflight=skipped(service_disabled)"
  fi
fi
if [ "`$fail" -ne 0 ]; then
  log "FAILURE_SUMMARY=`$FAILURE_REASONS"
  exit 1
fi
PACKAGE_STATE_BEFORE="`$(package_state_sha)"
log "INFO: package-state-sha256-before=`$PACKAGE_STATE_BEFORE"
DPKG_AUDIT_PRE="`$(mktemp)"
dpkg_audit_dirty() {
  # Explicit returns: this helper is invoked from an `if`, where bash ignores
  # `set -e`, so a bare trailing test would be the only thing that counts.
  if ! dpkg --audit >"`$DPKG_AUDIT_PRE" 2>&1; then
    return 0
  fi
  [ -s "`$DPKG_AUDIT_PRE" ]
}
if dpkg_audit_dirty; then
  tail -n 20 "`$DPKG_AUDIT_PRE" >> "`$LOG" 2>/dev/null || true
  # A half-configured dpkg state (interrupted apt) makes every later apt phase
  # fail in a chain, and this script used to just record it and continue.
  # Attempt the standard recovery once, then re-audit: only a state that is
  # still dirty afterwards is a real maintenance failure.
  log "WARN: dpkg-audit-pre=dirty; attempting dpkg --configure -a recovery"
  if DEBIAN_FRONTEND=noninteractive dpkg --configure -a >> "`$LOG" 2>&1 && ! dpkg_audit_dirty; then
    log "INFO: dpkg-audit-pre=recovered"
  else
    tail -n 20 "`$DPKG_AUDIT_PRE" >> "`$LOG" 2>/dev/null || true
    record_failure "dpkg-audit-pre"
  fi
else
  log "INFO: dpkg-audit-pre=clean"
fi
rm -f "`$DPKG_AUDIT_PRE"
if ! apt-get check >> "`$LOG" 2>&1; then
  record_failure "apt-get-check-pre"
else
  log "INFO: apt-get-check-pre=OK"
fi
step "apt-get update" apt-get update -o APT::Update::Error-Mode=any "`${APT_LOCK_OPTS[@]}"
KERNEL_META_PACKAGE="`$(kernel_meta_package 2>/dev/null || true)"
if [ -n "`$KERNEL_META_PACKAGE" ]; then
  log "KERNEL_META_PACKAGE=`$KERNEL_META_PACKAGE"
  KERNEL_SIM_TMP="`$(mktemp)"
  if apt-get -s -o Debug::NoLocking=1 install --no-install-recommends "`$KERNEL_META_PACKAGE" >"`$KERNEL_SIM_TMP" 2>&1; then
    KERNEL_SIM_SUMMARY="`$(grep -E '^[0-9]+ upgraded,' "`$KERNEL_SIM_TMP" | tail -n 1)"
    KERNEL_CANDIDATE="`$(grep -E '^Inst linux-image-[0-9]' "`$KERNEL_SIM_TMP" | awk '{print `$2}' | sort -V | tail -n 1)"
    log "INFO: kernel-simulation-before-install=`${KERNEL_SIM_SUMMARY:-unknown} candidate=`${KERNEL_CANDIDATE:-current}"
  else
    tail -n 20 "`$KERNEL_SIM_TMP" >> "`$LOG" 2>/dev/null || true
    record_failure "kernel-simulation-pre"
  fi
  rm -f "`$KERNEL_SIM_TMP"
else
  log "WARN: no supported kernel meta package mapping for this distribution"
fi
APT_SIM_TMP="`$(mktemp)"
if apt-get -s -o Debug::NoLocking=1 upgrade --with-new-pkgs >"`$APT_SIM_TMP" 2>&1; then
  APT_SIM_SUMMARY="`$(grep -E '^[0-9]+ upgraded,' "`$APT_SIM_TMP" | tail -n 1)"
  log "INFO: apt-simulation-before-upgrade=`${APT_SIM_SUMMARY:-unknown}"
else
  tail -n 20 "`$APT_SIM_TMP" >> "`$LOG" 2>/dev/null || true
  record_failure "apt-simulation-pre"
fi
rm -f "`$APT_SIM_TMP"
# Never start a package mutation when a preflight, index refresh, or upgrade
# simulation failed. Autoremove is simulated only after the upgrade so its
# review reflects the new package dependency and auto/manual marks.
if [ "`$fail" -ne 0 ]; then
  log "FAILURE_SUMMARY=`$FAILURE_REASONS"
  exit 1
fi
if [ -n "`$KERNEL_META_PACKAGE" ]; then
  step "apt-get install kernel meta package" apt-get install --no-install-recommends "`${APT_OPTS[@]}" "`$KERNEL_META_PACKAGE"
  if [ "`$fail" -ne 0 ]; then
    log "FAILURE_SUMMARY=`$FAILURE_REASONS"
    exit 1
  fi
fi
step "apt-get upgrade --with-new-pkgs" apt-get upgrade --with-new-pkgs "`${APT_OPTS[@]}"
if [ "`$fail" -eq 0 ]; then
  APT_PURGE_SIM_TMP="`$(mktemp)"
  if apt-get -s -o Debug::NoLocking=1 autoremove --purge >"`$APT_PURGE_SIM_TMP" 2>&1; then
    log "INFO: apt-simulation-before-autoremove-start"
    head -n 200 "`$APT_PURGE_SIM_TMP" | sed 's/^/autoremove-sim: /' >> "`$LOG" 2>/dev/null || true
    log "INFO: apt-simulation-before-autoremove-end"
    step "apt-get autoremove --purge" apt-get autoremove --purge "`${APT_OPTS[@]}"
  else
    tail -n 20 "`$APT_PURGE_SIM_TMP" >> "`$LOG" 2>/dev/null || true
    record_failure "apt-simulation-pre-autoremove"
  fi
  rm -f "`$APT_PURGE_SIM_TMP"
fi
# Defined before its call site: the wrapper runs with `set -uo pipefail`, so a
# function referenced above its own definition is "command not found" (exit 127)
# and fails the whole monthly run. This block used to sit after `exit`, which is
# why the first docker host failed every month while bash -n stayed green.
prune_verified_orphan_containers() {
  # Retired CPA build containers are a narrowly verifiable disk leak: a fixed
  # name, not running, and image no longer present. Keep foreign-created
  # containers and any container whose image remains available.
  local name running image id actual_name removed=0
  for name in cpa-wb-failover-build cpa-wb-failover-build-v2 cpa-wb-failover-build-v3; do
    if ! running="`$(docker inspect --format '{{.State.Running}}' "`$name" 2>/dev/null)"; then
      continue
    fi
    [ "`$running" = false ] || continue
    if ! image="`$(docker inspect --format '{{.Image}}' "`$name" 2>/dev/null)" ||
       [[ ! "`$image" =~ ^sha256:[0-9a-f]{64}`$ ]]; then
      log "INFO: disk-hygiene skipped=image_unreadable name=`$name"
      continue
    fi
    if docker image inspect --format '{{.Id}}' "`$image" >/dev/null 2>&1; then
      log "INFO: disk-hygiene skipped=image_present name=`$name"
      continue
    fi
    # Keep the exact-name check after Docker's name filter: the filter itself
    # is a pattern match, while this inspection proves the exact container.
    if ! id="`$(docker ps --all --quiet --no-trunc --filter "name=^/`${name}`$" 2>/dev/null)" ||
       [[ ! "`$id" =~ ^[0-9a-f]{64}`$ ]]; then
      log "INFO: disk-hygiene skipped=identity_unreadable name=`$name"
      continue
    fi
    if ! actual_name="`$(docker inspect --format '{{.Name}}' "`$id" 2>/dev/null)" ||
       [ "`$actual_name" != "/`$name" ]; then
      log "INFO: disk-hygiene skipped=name_mismatch name=`$name"
      continue
    fi
    if docker rm "`$id" >>"`$LOG" 2>&1; then
      removed="`$((removed + 1))"
    else
      log "INFO: disk-hygiene result=remove_failed name=`$name"
    fi
  done
  log "INFO: disk-hygiene scope=orphan_container removed=`$removed"
}
prune_verified_build_artifacts() {
  # Exact-prefix, minimum-age (14d) build/staging directory cleanup. Never touches
  # backups, keys, or non-allowlisted paths.
  local root_dir="`${MAINT_BUILD_ROOT:-/root}"
  local tmp_dir="`${MAINT_VAR_TMP:-/var/tmp}"
  local min_days="`${MAINT_ARTIFACT_MIN_AGE_DAYS:-14}"
  local removed=0 path
  if [ -d "`$root_dir" ]; then
    while IFS= read -r -d '' path; do
      [ -n "`$path" ] || continue
      if rm -rf -- "`$path" >>"`$LOG" 2>&1; then
        removed="`$((removed + 1))"
      fi
    done < <(find "`$root_dir" -mindepth 1 -maxdepth 1 -type d -mtime "+`$min_days" \( \
      -name 'cpa-v[0-9]*-build*' -o \
      -name 'cpa-fork-image-build*' -o \
      -name 'fork-image-proof-*' -o \
      -name 'cpa-pool-acceptance-*' -o \
      -name 'cpa-workbuddy-*-build*' -o \
      -name 'cpa-multi-plugins-*' \
    \) -print0 2>/dev/null)
  fi
  if [ -d "`$tmp_dir" ]; then
    while IFS= read -r -d '' path; do
      [ -n "`$path" ] || continue
      if rm -rf -- "`$path" >>"`$LOG" 2>&1; then
        removed="`$((removed + 1))"
      fi
    done < <(find "`$tmp_dir" -mindepth 1 -maxdepth 1 -type d -mtime "+`$min_days" \( \
      -name 'cpa-*' -o \
      -name 'xray-up-*' \
    \) -print0 2>/dev/null)
  fi
  log "INFO: disk-hygiene scope=build_artifacts min_age_days=`$min_days removed=`$removed"
}
prune_verified_backup_retention() {
  # Keep the newest 8 copies of each managed backup prefix (aligned with the
  # core-update wrapper keep_8 policy) and only prune older copies aged > 14
  # days so recent rollback material always stays intact.
  local backups_dir="`${MAINT_BACKUPS_DIR:-/var/backups}"
  local min_days="`${MAINT_BACKUP_MIN_AGE_DAYS:-14}"
  local keep=8 removed=0 prefix idx path
  [ -d "`$backups_dir" ] || { log "INFO: disk-hygiene scope=backup_retention removed=0"; return 0; }
  for prefix in 'v2ray-agent-core-update.*' 'nginx-camouflage.*'; do
    idx=0
    while IFS= read -r path; do
      [ -n "`$path" ] || continue
      idx="`$((idx + 1))"
      if [ "`$idx" -le "`$keep" ]; then
        continue
      fi
      if [ -n "`$(find "`$path" -maxdepth 0 -type d -mtime "+`$min_days" 2>/dev/null)" ]; then
        if rm -rf -- "`$path" >>"`$LOG" 2>&1; then
          removed="`$((removed + 1))"
        fi
      fi
    done < <(ls -1dt "`$backups_dir"/`$prefix 2>/dev/null || true)
  done
  log "INFO: disk-hygiene scope=backup_retention keep=`$keep min_age_days=`$min_days removed=`$removed"
}
prune_verified_docker_build_and_old_cpa_images() {
  # Only prune build cache older than 14 days (336h) and obsolete CPA tags while
  # always keeping every container-referenced image ID plus the 2 newest tags per repo.
  if ! docker info >/dev/null 2>&1; then
    log "INFO: disk-hygiene scope=docker_cpa_cache skipped=daemon_unavailable"
    return 0
  fi
  docker builder prune -af --filter "until=336h" >>"`$LOG" 2>&1 || true
  local active_ids repo keep=2 idx ref img_id removed=0
  active_ids="`$(docker ps -a -q 2>/dev/null | xargs -r docker inspect --format '{{.Image}}' 2>/dev/null | sort -u || true)"
  for repo in 'cli-proxy-api-fork' 'eceasy/cli-proxy-api'; do
    idx=0
    while IFS=' ' read -r ref img_id; do
      [ -n "`$ref" ] || continue
      idx="`$((idx + 1))"
      if [ "`$idx" -le "`$keep" ]; then
        continue
      fi
      if [ -n "`$active_ids" ] && printf '%s\n' "`$active_ids" | grep -Fqx "`$img_id"; then
        continue
      fi
      if docker rmi "`$ref" >>"`$LOG" 2>&1; then
        removed="`$((removed + 1))"
      fi
    done < <(docker images --no-trunc --format '{{.Repository}}:{{.Tag}} {{.ID}}' "`$repo" 2>/dev/null | grep -v ':<none> ' || true)
  done
  log "INFO: disk-hygiene scope=docker_cpa_images keep=`$keep removed=`$removed"
}
if [ "`$fail" -eq 0 ]; then
  step "apt-get autoclean" apt-get autoclean
  step "apt-get clean" apt-get clean
  step "journalctl --vacuum-time=30d" journalctl --vacuum-time=30d
  step "verified build artifact hygiene" prune_verified_build_artifacts
  step "verified backup retention hygiene" prune_verified_backup_retention
fi
if [ "`$fail" -eq 0 ] && [ "`$DOCKER_SERVICE_ACTIVE_OR_ENABLED" -eq 1 ] && command -v docker >/dev/null 2>&1; then
  step "verified orphan container hygiene" prune_verified_orphan_containers
  step "verified docker build cache and CPA image hygiene" prune_verified_docker_build_and_old_cpa_images
fi
PACKAGE_STATE_AFTER="`$(package_state_sha)"
log "INFO: package-state-sha256-after=`$PACKAGE_STATE_AFTER"
if [ "`$PACKAGE_STATE_BEFORE" = "`$PACKAGE_STATE_AFTER" ]; then
  log "INFO: package-state-change=none"
else
  log "INFO: package-state-change=changed"
fi
DPKG_AUDIT_POST="`$(mktemp)"
if ! dpkg --audit >"`$DPKG_AUDIT_POST" 2>&1; then
  tail -n 20 "`$DPKG_AUDIT_POST" >> "`$LOG" 2>/dev/null || true
  record_failure "dpkg-audit-post"
elif [ -s "`$DPKG_AUDIT_POST" ]; then
  tail -n 20 "`$DPKG_AUDIT_POST" >> "`$LOG" 2>/dev/null || true
  record_failure "dpkg-audit-post"
else
  log "INFO: dpkg-audit-post=clean"
fi
rm -f "`$DPKG_AUDIT_POST"
if ! apt-get check >> "`$LOG" 2>&1; then
  record_failure "apt-get-check-post"
else
  log "INFO: apt-get-check-post=OK"
fi
APT_SIM_POST="`$(mktemp)"
if apt-get -s -o Debug::NoLocking=1 upgrade --with-new-pkgs >"`$APT_SIM_POST" 2>&1; then
  APT_POST_SUMMARY="`$(grep -E '^[0-9]+ upgraded,' "`$APT_SIM_POST" | tail -n 1)"
  log "INFO: apt-simulation-after-upgrade=`${APT_POST_SUMMARY:-unknown}"
else
  tail -n 20 "`$APT_SIM_POST" >> "`$LOG" 2>/dev/null || true
  record_failure "apt-simulation-post"
fi
rm -f "`$APT_SIM_POST"

if [ "`$DOCKER_SNAPSHOT_VALID" -eq 1 ]; then
  log "INFO: re-verifying docker containers recovered after apt phase"
  missing=""
  docker_readback_failed=0
  for _ in `$(seq 1 12); do
    if ! docker info >/dev/null 2>&1; then
      docker_readback_failed=1
    elif ! running="`$(docker ps --format '{{.Names}}' | sort)"; then
      docker_readback_failed=1
    else
      docker_readback_failed=0
      missing="`$(printf '%s\n' "`$DOCKER_SNAPSHOT" | grep -Fxv -f <(printf '%s\n' "`$running") || true)"
      if [ -z "`$missing" ]; then
        break
      fi
    fi
    sleep 10
  done
  if [ "`$docker_readback_failed" -eq 1 ]; then
    log "ERROR: Docker daemon or container inventory remained unavailable after apt phase"
    record_failure "docker-daemon-post-maintenance"
  elif [ -n "`$missing" ]; then
    for name in `$missing; do
      log "WARN: container not running after upgrade; attempting explicit start: `$name"
      docker start "`$name" >/dev/null 2>&1 || log "ERROR: explicit start failed: `$name"
    done
    sleep 10
    if ! docker info >/dev/null 2>&1 ||
       ! running="`$(docker ps --format '{{.Names}}' 2>/dev/null | sort)"; then
      docker_readback_failed=1
    else
      missing="`$(printf '%s\n' "`$DOCKER_SNAPSHOT" | grep -Fxv -f <(printf '%s\n' "`$running") || true)"
    fi
  fi
  if [ "`$docker_readback_failed" -eq 1 ]; then
    log "ERROR: Docker daemon or container inventory became unavailable during recovery"
    record_failure "docker-daemon-recovery"
  elif [ -n "`$missing" ]; then
    log "ERROR: containers still down after recovery attempt: `$(printf '%s\n' "`$missing" | tr '\n' ' ')"
    record_failure "docker-containers-missing"
  else
    log "INFO: docker containers verified running"
  fi
fi

# A daemon bounce mid-request used to latch admission's fail-closed
# unverified_request hold just like a canary restart would (2026-10-21 case);
# since 2026-10-31 the loader clears stale markers into a bounded window.
# Detection only: enforcement stays with doctor ==lane-hold==, and release of
# genuine risk holds is the operator's manual flow in cpa-gateway.md — never
# automated here.
if command -v python3 >/dev/null 2>&1; then
  HOLD_SCAN="`$(python3 - <<'PY'
import json
from pathlib import Path
held = []
for name in (
    'chatgpt-risk.json',
    'workbuddy-risk.json',
    'workbuddy-intl-risk.json',
    'traework-risk.json',
    'antigravity-risk.json',
):
    try:
        data = json.loads((Path('/var/lib/cpa-admission') / name).read_text())
    except (OSError, ValueError):
        continue
    reason = data.get('hold_reason')
    if reason is not None:
        held.append(name + '=' + str(reason))
print(','.join(held))
PY
)"
  if [ -n "`$HOLD_SCAN" ]; then
    log "WARN: lane-hold-state-after-maintenance=`$HOLD_SCAN recover-per=cpa-gateway.md"
  else
    log "INFO: lane-hold-state-after-maintenance=clean"
  fi
fi

if ! verify_proxy_services; then
  record_failure "proxy-services"
fi

KERNEL_RUNNING="`$(uname -r)"
KERNEL_LATEST_INSTALLED="`$(latest_installed_kernel 2>/dev/null || true)"
if [ -n "`$KERNEL_LATEST_INSTALLED" ] && [ "`$KERNEL_LATEST_INSTALLED" != "`$KERNEL_RUNNING" ]; then
  log "KERNEL_REBOOT_REQUIRED=pending running=`$KERNEL_RUNNING installed=`$KERNEL_LATEST_INSTALLED"
fi
if [ -f /run/reboot-required ]; then
  # Structured marker so the outcome is greppable from the local probe; the
  # age is how long this boot has been pending, since /run is tmpfs.
  REBOOT_AGE_DAYS=`$(( ( `$(date +%s) - `$(stat -c %Y /run/reboot-required) ) / 86400 ))
  log "REBOOT_REQUIRED=pending age_days=`$REBOOT_AGE_DAYS"
  log "WARN: reboot required"
  cat /run/reboot-required.pkgs >> "`$LOG" 2>/dev/null || true
  if [ "`$AUTO_REBOOT_ON_MAINT" = '1' ] && [ "`$fail" -eq 0 ]; then
    if ! [[ "`$AUTO_REBOOT_DELAY_MIN" =~ ^[0-9]+$ ]] ||
       [ "`$AUTO_REBOOT_DELAY_MIN" -lt 1 ] ||
       [ "`$AUTO_REBOOT_DELAY_MIN" -gt 60 ]; then
      log "ERROR: AUTO_REBOOT_DELAY_MIN must be an integer from 1 through 60"
      record_failure "reboot-delay-invalid"
    else
      log "NOTICE: scheduling reviewed automatic reboot in `$AUTO_REBOOT_DELAY_MIN minutes"
      if ! shutdown -r "+`$AUTO_REBOOT_DELAY_MIN" "System maintenance: reboot required" >> "`$LOG" 2>&1; then
        record_failure "reboot-schedule"
      fi
    fi
  elif [ "`$AUTO_REBOOT_ON_MAINT" = '1' ]; then
    log "NOTICE: automatic reboot suppressed because maintenance checks failed"
  else
    log "NOTICE: automatic reboot disabled"
  fi
else
  log "REBOOT_REQUIRED=none"
fi

# Structured disk water line: month-over-month accumulation becomes greppable
# from /var/log/monthly-maintenance.log without adding any automation surface.
log "DISK_ROOT_AFTER=`$(df -h / | tail -1)"

if [ "`$fail" -eq 0 ]; then
  log "FAILURE_SUMMARY=none"
  log "========== monthly maintenance done =========="
else
  log "FAILURE_SUMMARY=`$FAILURE_REASONS"
  log "========== monthly maintenance finished with errors =========="
fi
exit "`$fail"
EOF
  chmod 755 "`$maintenance_script"
}

install_cron() {
  reboot_env=''
  if [ "`$enable_auto_reboot" = '1' ]; then
    reboot_env='AUTO_REBOOT_ON_MAINT=1 AUTO_REBOOT_DELAY_MIN=15 '
  elif [ -e "`$cron_file" ] && grep -q 'AUTO_REBOOT' "`$cron_file"; then
    if [ "`$profile" != 'zz' ] || [ "`$preserve_auto_reboot" != '1' ]; then
      echo 'REFUSED: existing AUTO_REBOOT policy requires zz with -PreserveAutoReboot' >&2
      return 1
    fi
    if ! grep -Fq 'root AUTO_REBOOT_ON_MAINT=1 AUTO_REBOOT_DELAY_MIN=15 /bin/bash /etc/v2ray-agent/auto_system_maint.sh' "`$cron_file" &&
       ! grep -Fq "root AUTO_REBOOT_ON_MAINT=1 AUTO_REBOOT_DELAY_MIN=15 /bin/bash `$maintenance_script" "`$cron_file"; then
      echo 'REFUSED: existing AUTO_REBOOT cron is not the reviewed delay=15 policy' >&2
      return 1
    fi
    reboot_env='AUTO_REBOOT_ON_MAINT=1 AUTO_REBOOT_DELAY_MIN=15 '
  elif [ "`$preserve_auto_reboot" = '1' ]; then
    echo 'REFUSED: -PreserveAutoReboot requires the reviewed existing zz AUTO_REBOOT cron' >&2
    return 1
  fi
  tmp="`$(mktemp)"
  current="`$(mktemp)"
  error="`$(mktemp)"
  if ! read_crontab_or_empty "`$current" "`$error"; then
    rm -f "`$tmp" "`$current" "`$error"
    return 1
  fi
  sed -E '/\/usr\/local\/sbin\/monthly-maintenance\.sh/d' "`$current" > "`$tmp"
  if ! crontab "`$tmp"; then
    rm -f "`$tmp" "`$current" "`$error"
    return 1
  fi
  rm -f "`$tmp" "`$current" "`$error"
  printf 'SHELL=/bin/bash\n%s root %s/bin/bash %s\n' "`$schedule" "`$reboot_env" "`$maintenance_script" > "`$cron_file"
  chmod 644 "`$cron_file"
}

install_logrotate() {
  # /var/log/monthly-maintenance.log is append-only and previously grew
  # unbounded; keep six compressed generations.
  cat > "`$logrotate_file" <<'EOF'
/var/log/monthly-maintenance.log {
    su root root
    monthly
    rotate 6
    size 10M
    compress
    delaycompress
    missingok
    notifempty
}
EOF
  chmod 644 "`$logrotate_file"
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
  echo "PRUNE scope=monthly_deploy_backups removed=`$removed policy=keep_`$keep"
}


if [ "`$apply" = '1' ]; then
  if [ "`$(id -u)" != '0' ]; then
    echo 'apply requires root' >&2
    exit 4
  fi
  if ! command -v flock >/dev/null 2>&1; then
    echo 'missing dependency: flock' >&2
    exit 3
  fi
  exec 9>"`$lock_file"
  if ! flock -n 9; then
    echo "REFUSE busy lock=`$lock_file" >&2
    exit 75
  fi
  if ! command -v apt-get >/dev/null 2>&1; then
    echo 'missing apt-get; monthly maintenance only supports apt-based hosts' >&2
    exit 2
  fi
  backup_dir="`$(mktemp -d /var/backups/v2ray-agent-maint.XXXXXX)"
  chmod 700 "`$backup_dir"
  backup_apply_state
  trap rollback_apply ERR
  trap 'rollback_apply 130' INT
  trap 'rollback_apply 143' TERM
  trap 'rollback_apply 129' HUP
  write_maintenance_wrapper
  install_cron
  install_logrotate
  trap - ERR HUP INT TERM
  prune_deploy_backups
  echo "APPLY_BACKUP_DIR=`$backup_dir"
fi

echo '==apt=='
command -v apt-get || true
echo '==schedule=='
echo "`$schedule"
echo "profile=`$profile auto_reboot_policy=`$preserve_auto_reboot"
echo '==cron=='
echo '--crontab-legacy--'
crontab -l 2>/dev/null | sed -n -E '/monthly-maintenance\.sh/p' || true
echo "--`$cron_file--"
if [ -e "`$cron_file" ]; then
  cat "`$cron_file"
else
  echo missing
fi
echo '==script=='
if [ -e "`$maintenance_script" ]; then
  ls -l "`$maintenance_script"
  grep -nE 'LOCK_FILE|flock|DEBIAN_FRONTEND|force-conf|apt-get|autoremove|autoclean|vacuum|reboot-required|AUTO_REBOOT|shutdown -r|DOCKER_SNAPSHOT|re-verifying|explicit start|still down|orphan container hygiene' "`$maintenance_script" || true
  bash -n "`$maintenance_script"
  echo syntax-ok
else
  echo missing
fi
echo '==logrotate=='
if [ -e "`$logrotate_file" ]; then
  cat "`$logrotate_file"
  if command -v logrotate >/dev/null 2>&1; then
    logrotate -d "`$logrotate_file" >/dev/null 2>&1 && echo logrotate-config-ok || echo logrotate-config-invalid
  fi
else
  echo missing
fi
echo '==kernel-update=='
running_kernel="`$(uname -r)"
kernel_meta=""
if [ -r /etc/os-release ]; then
  distro_id="`$(sed -n 's/^ID=//p' /etc/os-release | head -n 1 | tr -d '"')"
  kernel_flavor="`${running_kernel##*-}"
  case "`${distro_id}:`${kernel_flavor}" in
    ubuntu:generic) kernel_meta=linux-image-generic ;;
    debian:amd64) kernel_meta=linux-image-amd64 ;;
  esac
fi
echo "running_kernel=`$running_kernel"
echo "kernel_meta_package=`${kernel_meta:-not-applicable}"
if [ -n "`$kernel_meta" ] && dpkg-query -W -f='`${Status}\n' "`$kernel_meta" 2>/dev/null | grep -q 'install ok installed'; then
  echo 'kernel_meta_tracking=installed'
elif [ -n "`$kernel_meta" ]; then
  echo 'kernel_meta_tracking=missing'
else
  echo 'kernel_meta_tracking=not-applicable'
fi
if command -v apt-cache >/dev/null 2>&1 && [ -n "`$kernel_meta" ]; then
  kernel_candidate="`$(apt-cache policy "`$kernel_meta" 2>/dev/null | sed -n 's/^  Candidate: //p' | head -n 1)"
  echo "kernel_meta_candidate=`${kernel_candidate:-unknown}"
fi
echo '==monthly-log=='
# Surface the last structured outcome instead of leaving it to age silently in
# a remote log no gate reads. Only the wrapper's own marker lines are echoed;
# the apt transcript itself stays in the log.
if [ -e /var/log/monthly-maintenance.log ]; then
  grep -E 'FAILURE_SUMMARY=|REBOOT_REQUIRED=|KERNEL_|package-state-change=|apt-simulation-before-|apt-simulation-after-|disk-hygiene|ROLLBACK_VERIFIED|ROLLBACK_FAILED|WARN: |ERROR: ' /var/log/monthly-maintenance.log 2>/dev/null | tail -n 20 || true
else
  echo missing
fi
if [ "`$apply" = '1' ]; then
  trap - ERR HUP INT TERM
fi
"@

$remoteCommand = $remoteCommand.
  Replace("__PROFILE__", $Profile).
  Replace("__PRESERVE_AUTO_REBOOT__", $preserveAutoRebootValue).
  Replace("__ENABLE_AUTO_REBOOT__", $enableAutoRebootValue)

Invoke-LauncherRemoteCommand -Python $script:Python -ProjectRoot $repoRoot -Config $Config -Profile $Profile -Command $remoteCommand
