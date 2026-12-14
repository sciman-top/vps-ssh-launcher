#requires -Version 7
# Aliyun plugin transaction (one container recreate for both lanes):
#   workbuddy-provider 1.2.0-hardened.1 -> 1.2.0-hardened.2  (sliding 6h session stickiness)
#   traework-provider  1.0.6 (upstream)  -> 1.0.6-hardened.1 (same change)
# Default is a read-only preview; -Apply replaces both libraries and recreates the single
# CPA container under the maintenance lock and the admission drain lock, with an automatic
# restore of both libraries on any failed check. It does not touch the image, config or
# auth files.
param([switch]$Apply)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $repo 'scripts/lib/project_environment.ps1')
Initialize-WindowsProcessEnvironment
$py = Resolve-ProjectPython -ProjectRoot $repo -AllowPyLauncher
$body = @'
set -Eeuo pipefail
umask 077
apply=__APPLY__
dir=/opt/cliproxyapi-cn
container=cli-proxy-api-cn
stage=/root/cpa-plugins-20261214
wb=workbuddy-provider.so
tr=traework-provider.so
wb_old=6e238fb4a6979990ae23ef0ec4799cacc928f40c629a31b6c9188d329f7bd65d
wb_new=5594365b1616bc62e457cdae3b9d0284dadce53789d6ee2c3996f804dd8cd6f6
tr_old=8da029b22849b8a64701eea8d630e31d17cbeb836d6ad71b9ed9f228a193cfd0
tr_new=25239f84755562170896e4f89ff2882487e1881c1e7f1368bdc7e63af84f31f9
want_wb='plugin registered plugin_id=workbuddy-provider .*version=1\.2\.0-hardened\.2'
want_tr='plugin registered plugin_id=traework-provider .*version=1\.0\.6-hardened\.1'
fault='panic:|fatal error|failed to load|exec format error'
sha() { sha256sum "$1" | cut -d' ' -f1; }
idle() {
python3 - <<'PY'
import json,urllib.request
with urllib.request.urlopen('http://127.0.0.1:8318/healthz',timeout=5) as r: h=json.load(r)
assert all(not l.get('state',{}).get('inflight') and not l.get('state',{}).get('pending') for l in h['lanes'].values()), 'traffic not idle'
print('ALL_LANES_IDLE')
PY
}
ready() {
  for i in $(seq 1 30); do
    if curl --fail --silent --max-time 3 http://127.0.0.1:8317/ >/dev/null; then return 0; fi
    sleep 2
  done
  return 1
}
exec 9>/run/vps-ssh-launcher-maintenance.lock
flock -w 60 -x 9 || exit 75
[ "$(sha "$stage/$wb")" = "$wb_new" ]
[ "$(sha "$stage/$tr")" = "$tr_new" ]
[ "$(sha "$dir/plugins/$wb")" = "$wb_old" ]
[ "$(sha "$dir/plugins/$tr")" = "$tr_old" ]
image=$(docker inspect "$container" --format '{{.Image}}')
config_sha=$(sha "$dir/config.yaml")
idle
echo "PLUGIN_SWAP_PREVIEW workbuddy=$wb_old->$wb_new traework=$tr_old->$tr_new image=$image"
[ "$apply" = 1 ] || { echo DRY_RUN_OK; exit 0; }
exec 8</run/cpa-admission/requests.lock
flock -w 120 -x 8 || exit 75
idle
bk="$dir/backups/$(date -u +%Y%m%dT%H%M%S.%NZ)-plugins-session-affinity"
mkdir -m 700 "$bk"
cp -a "$dir/plugins/$wb" "$bk/$wb"
cp -a "$dir/plugins/$tr" "$bk/$tr"
[ "$(sha "$bk/$wb")" = "$wb_old" ]
[ "$(sha "$bk/$tr")" = "$tr_old" ]
mutated=0
rollback() {
  rc=$?
  trap - EXIT
  if [ "$mutated" = 1 ]; then
    for f in "$wb" "$tr"; do
      cp "$bk/$f" "$dir/plugins/.$f.rollback"
      mv -f "$dir/plugins/.$f.rollback" "$dir/plugins/$f"
    done
    docker compose -f "$dir/compose.yml" up -d --force-recreate --pull never
    echo "ROLLBACK_PLUGIN_SHA workbuddy=$(sha "$dir/plugins/$wb") traework=$(sha "$dir/plugins/$tr") backup=$bk"
  fi
  exit "$rc"
}
trap rollback EXIT
for f in "$wb" "$tr"; do
  case "$f" in "$wb") src_new="$wb_new";; "$tr") src_new="$tr_new";; esac
  install -m 755 "$stage/$f" "$dir/plugins/.$f.new"
  [ "$(sha "$dir/plugins/.$f.new")" = "$src_new" ]
done
mutated=1
mv -f "$dir/plugins/.$wb.new" "$dir/plugins/$wb"
mv -f "$dir/plugins/.$tr.new" "$dir/plugins/$tr"
pre=$(date -u -d '2 seconds ago' +%FT%TZ)
docker compose -f "$dir/compose.yml" up -d --force-recreate --pull never
ready
log=''
for _ in $(seq 1 45); do
  log=$(docker logs --since "$pre" "$container" 2>&1 || true)
  if printf '%s\n' "$log" | grep -Eq "$want_wb" && printf '%s\n' "$log" | grep -Eq "$want_tr"; then break; fi
  sleep 1
done
printf '%s\n' "$log" | grep -Eq "$want_wb"
printf '%s\n' "$log" | grep -Eq "$want_tr"
if printf '%s\n' "$log" | grep -Eiq "$fault"; then
  echo START_LOG_FAULT_PATTERN
  exit 10
fi
[ "$(docker inspect "$container" --format '{{.Image}}')" = "$image" ]
[ "$(sha "$dir/config.yaml")" = "$config_sha" ]
[ "$(sha "$dir/plugins/$wb")" = "$wb_new" ]
[ "$(sha "$dir/plugins/$tr")" = "$tr_new" ]
mutated=0
trap - EXIT
echo "PLUGINS_SESSION_AFFINITY_DEPLOYED workbuddy=$wb_new traework=$tr_new backup=$bk config_unchanged=1 image_unchanged=1"
'@
$body = $body.Replace('__APPLY__', $(if ($Apply) { '1' } else { '0' }))
Invoke-LauncherRemoteCommand -Python $py -ProjectRoot $repo -Profile aliyun -Command $body -StreamStdin -IdleTimeoutSeconds 180 -HardTimeoutSeconds 300
