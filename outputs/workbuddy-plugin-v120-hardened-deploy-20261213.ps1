#requires -Version 7
# WorkBuddy CN plugin transaction: 1.0.2-hardened.3 -> 1.2.0-hardened.1 on Aliyun.
# Default is a read-only preview; -Apply replaces the library and recreates the single CPA container
# under the maintenance lock and the admission drain lock, with an automatic restore on any failed check.
# It does not touch the image, config or auth files.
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
candidate=/root/cpa-wb-plugin-20261213/workbuddy-provider.so
old=68a862cf6ccb2651aed146a07d585ca368a1990cbbc689441e060278192d6231
new=6e238fb4a6979990ae23ef0ec4799cacc928f40c629a31b6c9188d329f7bd65d
want='plugin registered plugin_id=workbuddy-provider .*version=1\.2\.0-hardened\.1'
keep='plugin registered plugin_id=traework-provider .*version=1\.0\.6'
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
[ "$(sha "$candidate")" = "$new" ]
[ "$(sha "$dir/plugins/workbuddy-provider.so")" = "$old" ]
image=$(docker inspect "$container" --format '{{.Image}}')
config_sha=$(sha "$dir/config.yaml")
idle
echo "PLUGIN_SWAP_PREVIEW old=$old new=$new image=$image"
[ "$apply" = 1 ] || { echo DRY_RUN_OK; exit 0; }
exec 8</run/cpa-admission/requests.lock
flock -w 120 -x 8 || exit 75
idle
bk="$dir/backups/$(date -u +%Y%m%dT%H%M%S.%NZ)-plugin-120-hardened1"
mkdir -m 700 "$bk"
cp -a "$dir/plugins/workbuddy-provider.so" "$bk/workbuddy-provider.so"
[ "$(sha "$bk/workbuddy-provider.so")" = "$old" ]
mutated=0
rollback() {
  rc=$?
  trap - EXIT
  if [ "$mutated" = 1 ]; then
    cp "$bk/workbuddy-provider.so" "$dir/plugins/.workbuddy-provider.so.rollback"
    mv -f "$dir/plugins/.workbuddy-provider.so.rollback" "$dir/plugins/workbuddy-provider.so"
    docker compose -f "$dir/compose.yml" up -d --force-recreate --pull never
    echo "ROLLBACK_PLUGIN_SHA=$(sha "$dir/plugins/workbuddy-provider.so") backup=$bk"
  fi
  exit "$rc"
}
trap rollback EXIT
install -m 755 "$candidate" "$dir/plugins/.workbuddy-provider.so.new"
mutated=1
mv -f "$dir/plugins/.workbuddy-provider.so.new" "$dir/plugins/workbuddy-provider.so"
pre=$(date -u -d '2 seconds ago' +%FT%TZ)
docker compose -f "$dir/compose.yml" up -d --force-recreate --pull never
ready
log=''
for _ in $(seq 1 30); do
  log=$(docker logs --since "$pre" "$container" 2>&1 || true)
  printf '%s\n' "$log" | grep -Eq "$want" && break
  sleep 1
done
printf '%s\n' "$log" | grep -Eq "$want"
printf '%s\n' "$log" | grep -Eq "$keep"
if printf '%s\n' "$log" | grep -Eiq "$fault"; then
  echo START_LOG_FAULT_PATTERN
  exit 10
fi
[ "$(docker inspect "$container" --format '{{.Image}}')" = "$image" ]
[ "$(sha "$dir/config.yaml")" = "$config_sha" ]
[ "$(sha "$dir/plugins/workbuddy-provider.so")" = "$new" ]
mutated=0
trap - EXIT
echo "PLUGIN_V120_HARDENED1_DEPLOYED backup=$bk config_unchanged=1 image_unchanged=1"
'@
$body = $body.Replace('__APPLY__', $(if ($Apply) { '1' } else { '0' }))
Invoke-LauncherRemoteCommand -Python $py -ProjectRoot $repo -Profile aliyun -Command $body -StreamStdin -IdleTimeoutSeconds 180 -HardTimeoutSeconds 300
