#requires -Version 7
# Archive v8.1.16 fork provenance (overlay patch + build manifest written by
# scripts/cpa_fork_rebuild.ps1) to /root/cpa-v8116-fork-provenance, then remove
# the reviewed-output stage.
param(
  [Parameter(Mandatory = $true)]
  [ValidatePattern('^sha256:[0-9a-f]{64}$')]
  [string]$ImageId,
  [Parameter(Mandatory = $true)]
  [ValidatePattern('^[0-9a-f]{64}$')]
  [string]$BinarySha256
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. (Join-Path $repoRoot 'scripts/lib/project_environment.ps1')
$python = Resolve-ProjectPython -ProjectRoot $repoRoot
$config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot
$command = @'
set -Eeuo pipefail
umask 077
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
PROV=/root/cpa-v8116-fork-provenance
STAGE=/var/tmp/cpa-v8116-reviewed-output
PATCH_NAME=cpa-v8.1.16-daily-cap.patch
PATCH_SHA=563e345f3f620fccc77517b9b4abad9e980b8d6398213029fba77781fd29cd55
WANT_IMAGE_ID='__IMAGEID__'
WANT_BIN='__BINARY__'

LIVE_ID=$(docker inspect --format '{{.Image}}' cli-proxy-api)
[ "$LIVE_ID" = "$WANT_IMAGE_ID" ] || { log "LIVE_IMAGE_ID_UNEXPECTED $LIVE_ID"; exit 20; }
[ ! -e "$PROV" ] || { log "PROVENANCE_DIR_EXISTS $PROV"; exit 20; }
[ -s "$STAGE/overlay-input" ] || { log PATCH_MISSING; exit 20; }
[ "$(sha256sum "$STAGE/overlay-input" | cut -d' ' -f1)" = "$PATCH_SHA" ] || { log PATCH_SHA_UNEXPECTED; exit 20; }
[ -s "$STAGE/CLIProxyAPI-8.1.16-daily-cap" ] || { log BINARY_MISSING; exit 20; }
BIN_SHA=$(sha256sum "$STAGE/CLIProxyAPI-8.1.16-daily-cap" | cut -d' ' -f1)
[ "$BIN_SHA" = "$WANT_BIN" ] || { log "BINARY_SHA_UNEXPECTED $BIN_SHA"; exit 20; }
[ -s "$STAGE/build-manifest.json" ] || { log MANIFEST_MISSING; exit 20; }
grep -q "\"binary_sha256\": \"$WANT_BIN\"" "$STAGE/build-manifest.json" || { log MANIFEST_BINARY_MISMATCH; exit 20; }
grep -q '"upstream_commit": "925a45feffcf925e6dc92bbea1c25421d8a07074"' "$STAGE/build-manifest.json" || { log MANIFEST_COMMIT_MISMATCH; exit 20; }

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
PLUGIN_LIVE_SHA=$(sha256sum /opt/cliproxyapi/plugins/workbuddy-provider.so | cut -d' ' -f1)
[ "$PLUGIN_LIVE_SHA" = 'e01843c740fd7c1c3efd1c988e1e3e7593a441486122791bc84780b807a894ed' ] || { log "PLUGIN_LIVE_SHA_UNEXPECTED $PLUGIN_LIVE_SHA"; exit 20; }
log CLEANUP_DONE
df -h / | tail -1
docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep 'v8.1.16' || true
echo PROVENANCE_OK
'@
$command = $command.Replace('__IMAGEID__', $ImageId.Trim()).Replace('__BINARY__', $BinarySha256.Trim())
if ($command -match '__[A-Z_]{3,}__') { throw 'Unfilled placeholder.' }
Invoke-LauncherRemoteCommand -Python $python -ProjectRoot $repoRoot -Config $config -Profile bwg -Command $command -IdleTimeoutSeconds 120 -HardTimeoutSeconds 300
