#requires -Version 7
# Aliyun Trae plugin transaction: 1.0.6-hardened.1 (CRLF-checkout build, 25239f84...)
# -> 1.0.6-hardened.1 (LF build of the committed patch, 8bf89183...). Same source
# and version string; only cgo symbol hashes, the embedded panel.html line endings
# and the build IDs differ. Default is a read-only preview; -Apply replaces the
# library and recreates the single CPA container under the maintenance lock and
# the admission drain lock, with an automatic restore on any failed check. It
# does not touch the image, config, auth files or the WorkBuddy plugin.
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
candidate=/root/cpa-trae-lf-20261215/traework-provider.so
old=25239f84755562170896e4f89ff2882487e1881c1e7f1368bdc7e63af84f31f9
new=8bf89183172aeacbde27d027839f0673b161a2d6297e9e9baa17db880b9099dd
new_bytes=8682432
wb=5594365b1616bc62e457cdae3b9d0284dadce53789d6ee2c3996f804dd8cd6f6
want='plugin registered plugin_id=traework-provider .*version=1\.0\.6-hardened\.1'
keep='plugin registered plugin_id=workbuddy-provider .*version=1\.2\.0-hardened\.2'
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
[ "$(sha "$dir/plugins/traework-provider.so")" = "$old" ]
[ "$(sha "$dir/plugins/workbuddy-provider.so")" = "$wb" ]
[ "$(docker exec "$container" stat -c %s /CLIProxyAPI/plugins/traework-provider.so)" = 8683840 ]
image=$(docker inspect "$container" --format '{{.Image}}')
config_sha=$(sha "$dir/config.yaml")
idle
echo "TRAE_LF_SWAP_PREVIEW old=$old new=$new image=$image"
[ "$apply" = 1 ] || { echo DRY_RUN_OK; exit 0; }
exec 8</run/cpa-admission/requests.lock
flock -w 120 -x 8 || exit 75
idle
bk="$dir/backups/$(date -u +%Y%m%dT%H%M%S.%NZ)-trae-lf-hardened1"
mkdir -m 700 "$bk"
cp -a "$dir/plugins/traework-provider.so" "$bk/traework-provider.so"
[ "$(sha "$bk/traework-provider.so")" = "$old" ]
mutated=0
rollback() {
  rc=$?
  trap - EXIT
  if [ "$mutated" = 1 ]; then
    cp "$bk/traework-provider.so" "$dir/plugins/.traework-provider.so.rollback"
    mv -f "$dir/plugins/.traework-provider.so.rollback" "$dir/plugins/traework-provider.so"
    docker compose -f "$dir/compose.yml" up -d --force-recreate --pull never
    echo "ROLLBACK_PLUGIN_SHA=$(sha "$dir/plugins/traework-provider.so") backup=$bk"
  fi
  exit "$rc"
}
trap rollback EXIT
install -m 755 "$candidate" "$dir/plugins/.traework-provider.so.new"
[ "$(sha "$dir/plugins/.traework-provider.so.new")" = "$new" ]
mutated=1
mv -f "$dir/plugins/.traework-provider.so.new" "$dir/plugins/traework-provider.so"
pre=$(date -u -d '2 seconds ago' +%FT%TZ)
docker compose -f "$dir/compose.yml" up -d --force-recreate --pull never
ready
log=''
for _ in $(seq 1 45); do
  log=$(docker logs --since "$pre" "$container" 2>&1 || true)
  printf '%s\n' "$log" | grep -Eq "$want" && printf '%s\n' "$log" | grep -Eq "$keep" && break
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
[ "$(sha "$dir/plugins/traework-provider.so")" = "$new" ]
[ "$(sha "$dir/plugins/workbuddy-provider.so")" = "$wb" ]
# The running container must see the new bytes (same version string, so the
# size inside the container is the discriminator).
[ "$(docker exec "$container" stat -c %s /CLIProxyAPI/plugins/traework-provider.so)" = "$new_bytes" ]
[ "$(docker exec "$container" sha256sum /CLIProxyAPI/plugins/traework-provider.so | cut -c1-64)" = "$new" ]
mutated=0
trap - EXIT
echo "TRAE_LF_DEPLOYED traework=$new backup=$bk config_unchanged=1 image_unchanged=1 workbuddy_unchanged=1"
'@
$body = $body.Replace('__APPLY__', $(if ($Apply) { '1' } else { '0' }))
Invoke-LauncherRemoteCommand -Python $py -ProjectRoot $repo -Profile aliyun -Command $body -StreamStdin -IdleTimeoutSeconds 180 -HardTimeoutSeconds 300
