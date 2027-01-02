#requires -Version 7
[CmdletBinding()]
param(
  [string]$Config,
  [ValidateSet("aliyun")]
  [string]$Profile = "aliyun",
  [switch]$Apply
)

# Aliyun VPS host parameter optimization and maintenance-timer consolidation.
# Default is a read-only probe; -Apply writes idempotently under the shared
# maintenance lock with full backup and HUP/INT/TERM/ERR rollback:
#   1. /etc/sysctl.d/99-vps-launcher-aliyun.conf (cache pressure, backlog, TCP keepalive)
#   2. /etc/apt/apt.conf.d/51vps-launcher-unattended-tuning (auto-clean unused pkgs/kernels, no auto-reboot)
#   3. /etc/docker/daemon.json (json-file max-size=10m max-file=3; preserves registry-mirrors; SIGHUP reload only)
#   4. Disables duplicate qq-codex-bot-system-maintenance.timer once vps-launcher-monthly-maintenance is installed

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
. (Join-Path $PSScriptRoot "lib\project_environment.ps1")

Initialize-WindowsProcessEnvironment
$script:Python = Resolve-ProjectPython -ProjectRoot $repoRoot -AllowPyLauncher
$Config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot -Config $Config
if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) {
  throw "Config file not found: $Config"
}

$applyLiteral = if ($Apply) { "1" } else { "0" }

$remoteCommand = @'
#!/usr/bin/env bash
set -Eeuo pipefail
APPLY="__APPLY__"
PROFILE="__PROFILE__"
LOCK_FILE="${MAINTENANCE_LOCK_FILE:-/run/vps-ssh-launcher-maintenance.lock}"
SYSCTL_FILE="/etc/sysctl.d/99-vps-launcher-aliyun.conf"
UNATTENDED_FILE="/etc/apt/apt.conf.d/51vps-launcher-unattended-tuning"
DOCKER_DAEMON_FILE="/etc/docker/daemon.json"
MONTHLY_CRON_FILE="/etc/cron.d/vps-launcher-monthly-maintenance"
LEGACY_TIMER="qq-codex-bot-system-maintenance.timer"
BACKUP_DIR=""
LEGACY_TIMER_WAS_ENABLED=0
DOCKER_CHANGED=0

render_sysctl() {
  cat <<'EOF'
# Managed by vps-ssh-launcher scripts/aliyun_host_tuning.ps1
vm.vfs_cache_pressure = 50
net.core.netdev_max_backlog = 4096
net.ipv4.tcp_keepalive_time = 600
net.ipv4.tcp_keepalive_intvl = 30
net.ipv4.tcp_keepalive_probes = 5
EOF
}

render_unattended() {
  cat <<'EOF'
// Managed by vps-ssh-launcher scripts/aliyun_host_tuning.ps1
Unattended-Upgrade::Remove-Unused-Kernel-Packages "true";
Unattended-Upgrade::Remove-Unused-Dependencies "true";
Unattended-Upgrade::Automatic-Reboot "false";
EOF
}

backup_file() {
  local path="$1" name="$2"
  if [ -e "$path" ]; then
    cp -a "$path" "$BACKUP_DIR/$name"
  else
    : > "$BACKUP_DIR/$name.missing"
  fi
}

restore_file() {
  local path="$1" name="$2"
  if [ -f "$BACKUP_DIR/$name.missing" ]; then
    rm -f "$path"
  elif [ -e "$BACKUP_DIR/$name" ]; then
    cp -a "$BACKUP_DIR/$name" "$path"
  fi
}

rollback() {
  local rc="${1:-$?}"
  trap - ERR HUP INT TERM
  set +e
  local rb_fail=0
  if [ -n "$BACKUP_DIR" ] && [ -d "$BACKUP_DIR" ]; then
    restore_file "$SYSCTL_FILE" sysctl.conf || rb_fail=1
    restore_file "$UNATTENDED_FILE" unattended.conf || rb_fail=1
    restore_file "$DOCKER_DAEMON_FILE" docker-daemon.json || rb_fail=1
    sysctl --system >/dev/null 2>&1 || true
    if [ "$DOCKER_CHANGED" -eq 1 ]; then
      systemctl reload docker >/dev/null 2>&1 || true
    fi
    if [ "$LEGACY_TIMER_WAS_ENABLED" -eq 1 ]; then
      systemctl enable --now "$LEGACY_TIMER" >/dev/null 2>&1 || rb_fail=1
    fi
    if [ "$rb_fail" -eq 0 ]; then
      echo "ROLLBACK_VERIFIED backup=$BACKUP_DIR"
    else
      echo "ROLLBACK_FAILED backup=$BACKUP_DIR"
    fi
  fi
  exit "$rc"
}

check_docker_daemon_json() {
  python3 - "$DOCKER_DAEMON_FILE" <<'PY'
import json, sys
from pathlib import Path

p = Path(sys.argv[1])
if not p.is_file():
    print("DRIFT:missing")
    raise SystemExit(1)
try:
    data = json.loads(p.read_text(encoding="utf-8"))
except Exception:
    print("DRIFT:invalid_json")
    raise SystemExit(1)
if not isinstance(data, dict):
    print("DRIFT:not_object")
    raise SystemExit(1)
opts = data.get("log-opts")
if (
    data.get("log-driver") == "json-file"
    and isinstance(opts, dict)
    and opts.get("max-size") == "10m"
    and opts.get("max-file") == "3"
):
    print("OK")
    raise SystemExit(0)
print("DRIFT:log_opts")
raise SystemExit(1)
PY
}

merge_docker_daemon_json() {
  python3 - "$DOCKER_DAEMON_FILE" <<'PY'
import json, sys
from pathlib import Path

p = Path(sys.argv[1])
data = {}
if p.is_file():
    loaded = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise SystemExit("daemon.json must be a JSON object")
    data = loaded

changed = False
if data.get("log-driver") != "json-file":
    data["log-driver"] = "json-file"
    changed = True
opts = data.get("log-opts")
if not isinstance(opts, dict):
    opts = {}
    data["log-opts"] = opts
    changed = True
if opts.get("max-size") != "10m":
    opts["max-size"] = "10m"
    changed = True
if opts.get("max-file") != "3":
    opts["max-file"] = "3"
    changed = True

if changed:
    import os
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, indent=2) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    if p.exists():
        st = p.stat()
        os.chmod(tmp, st.st_mode & 0o777)
        os.chown(tmp, st.st_uid, st.st_gid)
    else:
        os.chmod(tmp, 0o644)
    tmp.replace(p)
    print("CHANGED")
else:
    print("UNCHANGED")
PY
}

report_state() {
  echo "==aliyun-host-tuning=="
  echo "profile=$PROFILE"
  DRIFT=0

  tmp_sysctl="$(mktemp)"
  render_sysctl > "$tmp_sysctl"
  if [ -f "$SYSCTL_FILE" ] && cmp -s "$tmp_sysctl" "$SYSCTL_FILE" &&
     [ "$(sysctl -n vm.vfs_cache_pressure 2>/dev/null || true)" = "50" ] &&
     [ "$(sysctl -n net.core.netdev_max_backlog 2>/dev/null || true)" = "4096" ] &&
     [ "$(sysctl -n net.ipv4.tcp_keepalive_time 2>/dev/null || true)" = "600" ] &&
     [ "$(sysctl -n net.ipv4.tcp_keepalive_intvl 2>/dev/null || true)" = "30" ] &&
     [ "$(sysctl -n net.ipv4.tcp_keepalive_probes 2>/dev/null || true)" = "5" ]; then
    echo "tuning_sysctl=OK"
  else
    echo "tuning_sysctl=DRIFT"
    DRIFT=1
  fi
  rm -f "$tmp_sysctl"

  tmp_unatt="$(mktemp)"
  render_unattended > "$tmp_unatt"
  if [ -f "$UNATTENDED_FILE" ] && cmp -s "$tmp_unatt" "$UNATTENDED_FILE"; then
    echo "tuning_unattended=OK"
  else
    echo "tuning_unattended=DRIFT"
    DRIFT=1
  fi
  rm -f "$tmp_unatt"

  docker_state="$(check_docker_daemon_json || true)"
  echo "tuning_docker_log_opts=$docker_state"
  if [ "$docker_state" != "OK" ]; then
    DRIFT=1
  fi

  if systemctl list-unit-files "$LEGACY_TIMER" --no-legend 2>/dev/null | grep -q "$LEGACY_TIMER"; then
    if systemctl is-active --quiet "$LEGACY_TIMER" 2>/dev/null || systemctl is-enabled --quiet "$LEGACY_TIMER" 2>/dev/null; then
      echo "legacy_qq_maint_timer=active"
      DRIFT=1
    else
      echo "legacy_qq_maint_timer=disabled"
    fi
  else
    echo "legacy_qq_maint_timer=absent"
  fi

  echo "==host-health=="
  echo "bbr_qdisc=$(sysctl -n net.ipv4.tcp_congestion_control 2>/dev/null || echo unknown)/$(sysctl -n net.core.default_qdisc 2>/dev/null || echo unknown)"
  echo "swappiness=$(sysctl -n vm.swappiness 2>/dev/null || echo unknown) vfs_cache_pressure=$(sysctl -n vm.vfs_cache_pressure 2>/dev/null || echo unknown)"
  echo "disk_root=$(df -h / | tail -1)"
  echo "mem_summary=$(free -h | awk '/^Mem:/{print "total="$2" used="$3" avail="$7}')"
  if [ -f /run/reboot-required ]; then
    echo "reboot_required=pending"
  else
    echo "reboot_required=none"
  fi
  for unit in docker.service fail2ban.service cron.service frps.service cpa-admission-cn.service; do
    echo "service_${unit}=$(systemctl is-active "$unit" 2>/dev/null || echo inactive)"
  done
  if command -v docker >/dev/null 2>&1; then
    docker ps --format 'container={{.Names}} status={{.Status}}'
  fi

  if [ "$DRIFT" -eq 0 ]; then
    echo "ALIYUN_HOST_TUNING_STATE=OK"
  else
    echo "ALIYUN_HOST_TUNING_STATE=DRIFT"
  fi
}

if [ "$APPLY" != '1' ]; then
  report_state
  exit 0
fi

if [ "$(id -u)" != "0" ]; then
  echo "apply requires root" >&2
  exit 4
fi
if ! command -v flock >/dev/null 2>&1; then
  echo "missing dependency: flock" >&2
  exit 3
fi
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "REFUSE busy lock=$LOCK_FILE" >&2
  exit 75
fi

BACKUP_DIR="$(mktemp -d /var/backups/aliyun-host-tuning.XXXXXX)"
chmod 700 "$BACKUP_DIR"
backup_file "$SYSCTL_FILE" sysctl.conf
backup_file "$UNATTENDED_FILE" unattended.conf
backup_file "$DOCKER_DAEMON_FILE" docker-daemon.json
if systemctl is-enabled --quiet "$LEGACY_TIMER" 2>/dev/null || systemctl is-active --quiet "$LEGACY_TIMER" 2>/dev/null; then
  LEGACY_TIMER_WAS_ENABLED=1
fi

trap rollback ERR
trap 'rollback 129' HUP
trap 'rollback 130' INT
trap 'rollback 143' TERM

render_sysctl > "$SYSCTL_FILE"
chmod 644 "$SYSCTL_FILE"
sysctl --load "$SYSCTL_FILE" >/dev/null

render_unattended > "$UNATTENDED_FILE"
chmod 644 "$UNATTENDED_FILE"

docker_merge_result="$(merge_docker_daemon_json)"
if [ "$docker_merge_result" = "CHANGED" ]; then
  DOCKER_CHANGED=1
  systemctl reload docker
  docker info >/dev/null 2>&1
fi

if [ -f "$MONTHLY_CRON_FILE" ] && [ "$LEGACY_TIMER_WAS_ENABLED" -eq 1 ]; then
  systemctl disable --now "$LEGACY_TIMER" >/dev/null 2>&1
fi

trap - ERR HUP INT TERM
echo "APPLY_BACKUP_DIR=$BACKUP_DIR"

report_state
if [ "$DRIFT" -ne 0 ]; then
  exit 1
fi
'@

$remoteCommand = $remoteCommand.Replace("__APPLY__", $applyLiteral).Replace("__PROFILE__", $Profile)

Invoke-LauncherRemoteCommand -Python $script:Python -ProjectRoot $repoRoot -Config $Config -Profile $Profile -Command $remoteCommand
