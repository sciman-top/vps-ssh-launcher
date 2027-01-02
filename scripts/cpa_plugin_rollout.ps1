#requires -Version 7
# Parameterized CPA plugin rollout for the Aliyun host (the only host that
# carries plugins; BWG keeps them delegated/disabled).
#
# Versioned form of the per-generation outputs/ scripts
# (plugins-*-20261214, trae-lf-*-20261215). One invocation drives the three
# stages in order:
#
#   Stage         verify candidate bytes locally, stream them to a validated
#                 stage dir on the host, verify remote SHA-256 (bytes only; no
#                 service, config or live plugin directory is touched)
#   IsolatedCheck load the candidates in a throwaway --network none container
#                 on the production image and assert the exact registration
#                 versions; the production container is never touched
#   Swap          maintenance lock -> live/candidate identity asserts -> idle
#                 check -> preview (default) or, with -Apply: admission drain
#                 lock -> backup -> atomic install -> one container recreate ->
#                 registration/fault/image/config asserts with automatic
#                 restore of every library on any failed check
#
# The plugin set comes from a JSON plan file so one swap can replace several
# libraries under a single container recreate (2026-12-14: swapping both
# plugins in one recreate halved the drain windows). Plan entry:
#   { "name": "workbuddy-provider", "candidate_path": "D:\\...\\x.so",
#     "candidate_sha256": "<64hex>", "old_sha256": "<64hex>",
#     "version": "1.2.0-hardened.2", "remote_name": "workbuddy-provider.so" }
# (remote_name defaults to "<name>.so".)
#
# Default is preview for Swap; -Apply mutates the host.
param(
  [Parameter(Mandatory = $true)]
  [string]$Plan,

  [ValidateSet('aliyun')]
  [string]$Profile = 'aliyun',

  [Parameter(Mandatory = $true)]
  [ValidatePattern("^/(?:root|var/tmp)/[A-Za-z0-9._-]+$")]
  [string]$StageDir,

  # Production image ref for the isolated load check (the currently live fork
  # image; the swap itself asserts the running image stays untouched).
  [Parameter(Mandatory = $true)]
  [ValidatePattern("^[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9._-]+$")]
  [string]$IsolatedImage,

  # Backup dir suffix so generations stay identifiable.
  [ValidatePattern("^[A-Za-z0-9._-]+$")]
  [string]$Label = 'plugins-parameterized',

  # Optional local YAML embedded verbatim as the isolated container's config
  # (defaults to the minimal loading contract: plugins enabled + per-plugin
  # enabled:true, which is what the registration assertion needs).
  [string]$IsolatedConfigPath = '',

  [Parameter(Mandatory = $false)]
  [ValidateSet('Stage', 'IsolatedCheck', 'Swap')]
  [string[]]$Action = @('Stage', 'IsolatedCheck', 'Swap'),

  [switch]$Apply
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $repoRoot 'scripts/lib/project_environment.ps1')
Initialize-WindowsProcessEnvironment
$py = Resolve-ProjectPython -ProjectRoot $repoRoot -AllowPyLauncher
$config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot

$allowedNames = @('workbuddy-provider', 'traework-provider')
$planPath = if ([IO.Path]::IsPathRooted($Plan)) { $Plan } else { Join-Path $repoRoot $Plan }
$entries = @(Get-Content -LiteralPath $planPath -Raw | ConvertFrom-Json)
if ($entries.Count -lt 1) { throw 'REFUSE plan must contain at least one entry.' }
$seen = @{}
foreach ($entry in $entries) {
  if ($allowedNames -notcontains $entry.name) {
    throw "REFUSE plan entry name '$($entry.name)' is not in [$($allowedNames -join ', ')]."
  }
  if ($seen.ContainsKey($entry.name)) { throw "REFUSE duplicate plan entry '$($entry.name)'." }
  $seen[$entry.name] = $true
  foreach ($shaField in @('candidate_sha256', 'old_sha256')) {
    if ("$($entry.$shaField)" -notmatch '^[0-9a-f]{64}$') {
      throw "REFUSE plan entry '$($entry.name)': $shaField must be 64 hex."
    }
  }
  if ("$($entry.version)" -notmatch '^[A-Za-z0-9._-]+$') {
    throw "REFUSE plan entry '$($entry.name)': version must be [A-Za-z0-9._-]+."
  }
  if (-not $entry.PSObject.Properties['remote_name']) {
    $entry | Add-Member -NotePropertyName remote_name -NotePropertyValue "$($entry.name).so" -Force
  } elseif ("$($entry.remote_name)" -notmatch '^[A-Za-z0-9._-]+$') {
    throw "REFUSE plan entry '$($entry.name)': remote_name must be [A-Za-z0-9._-]+."
  }
  $candidate = "$($entry.candidate_path)"
  if (-not [IO.Path]::IsPathRooted($candidate)) { $candidate = Join-Path $repoRoot $candidate }
  if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) {
    throw "REFUSE candidate missing: $candidate"
  }
  $localSha = (Get-FileHash -Algorithm SHA256 -LiteralPath $candidate).Hash.ToLowerInvariant()
  if ($localSha -ne $entry.candidate_sha256) {
    throw "REFUSE local candidate hash mismatch for ${candidate}: $localSha"
  }
  $entry | Add-Member -NotePropertyName candidate_resolved -NotePropertyValue $candidate -Force
  Write-Host ("==> plan: {0} {1}..->{2}.. version={3}" -f $entry.name, $entry.old_sha256.Substring(0, 8), $entry.candidate_sha256.Substring(0, 8), $entry.version)
}

function New-PluginSpecBlock {
  # Remote-side per-plugin arrays plus the count. Single-quoted PS fragments
  # keep every bash `$var` literal; only repo-side values are interpolated.
  $lines = [System.Collections.Generic.List[string]]::new()
  $lines.Add('PLUGIN_COUNT=' + $entries.Count)
  foreach ($entry in $entries) {
    $escaped = [regex]::Escape("$($entry.version)")
    $lines.Add('NAMES+=(''' + "$($entry.remote_name)" + ''')')
    $lines.Add('WANT_SHAS+=(''' + "$($entry.candidate_sha256)" + ''')')
    $lines.Add('LIVE_SHAS+=(''' + "$($entry.old_sha256)" + ''')')
    $lines.Add('PATTERNS+=(''plugin registered plugin_id=' + "$($entry.name)" + ' .*version=' + "$escaped" + ''')')
  }
  return ($lines -join "`n")
}

if ($Action -contains 'Stage') {
  foreach ($entry in $entries) {
    $remoteName = "$($entry.remote_name)"
    # Gzip-compress locally before streaming over SSH/jump (~60-65% smaller
    # for Go .so binaries), verify both compressed and decompressed SHA-256
    # on the host, then atomically rename into place.
    $gzTemp = Join-Path ([IO.Path]::GetTempPath()) ("cpa-plugin-stage-" + [guid]::NewGuid().ToString('N') + ".so.gz")
    try {
      $inStream = [IO.File]::OpenRead($entry.candidate_resolved)
      try {
        $outStream = [IO.File]::Create($gzTemp)
        try {
          $gzipStream = [IO.Compression.GZipStream]::new($outStream, [IO.Compression.CompressionLevel]::Optimal, $false)
          try {
            $inStream.CopyTo($gzipStream)
          } finally {
            $gzipStream.Dispose()
          }
        } finally {
          $outStream.Dispose()
        }
      } finally {
        $inStream.Dispose()
      }
      $gzSha = (Get-FileHash -Algorithm SHA256 -LiteralPath $gzTemp).Hash.ToLowerInvariant()
      $gzMb = [Math]::Round(((Get-Item -LiteralPath $gzTemp).Length / 1MB), 2)
      Write-Host ("==> stage gzip: {0} gz_mb={1} gz_sha={2}.." -f $remoteName, $gzMb, $gzSha.Substring(0, 8))
      $stageCmd = @(
        'set -Eeuo pipefail'
        'umask 077'
        'd=__STAGE_BASH_DIR__'
        'mkdir -p "$d" && chmod 700 "$d"'
        'cat > "$d/.__REMOTE__.part.gz"'
        'echo "__GZ_SHA__  $d/.__REMOTE__.part.gz" | sha256sum -c - >/dev/null'
        'gunzip -c "$d/.__REMOTE__.part.gz" > "$d/.__REMOTE__.part"'
        'rm -f "$d/.__REMOTE__.part.gz"'
        'echo "__SHA__  $d/.__REMOTE__.part" | sha256sum -c - >/dev/null && mv -f "$d/.__REMOTE__.part" "$d/__REMOTE__" && echo "STAGED name=__REMOTE__ bytes=$(stat -c %s "$d/__REMOTE__") sha=$(sha256sum "$d/__REMOTE__" | cut -c1-64)"'
      ) -join "`n"
      $stageCmd = $stageCmd.
        Replace('__STAGE_BASH_DIR__', $StageDir).
        Replace('__REMOTE__', $remoteName).
        Replace('__GZ_SHA__', $gzSha).
        Replace('__SHA__', "$($entry.candidate_sha256)")
      # Invoke-LauncherPython streams the remote output and returns the exit
      # code; --stdin-file streams the compressed bytes binary-safely.
      $rc = Invoke-LauncherPython -Python $py -ProjectRoot $repoRoot -LauncherArgs @(
        '--profile', $Profile, 'run', '--command', $stageCmd, '--stdin-file', $gzTemp,
        '--command-timeout', '0', '--command-hard-timeout', '600'
      )
      if ($rc -ne 0) { throw "staging failed for $($entry.candidate_resolved) (exit $rc)" }
    } finally {
      Remove-Item -LiteralPath $gzTemp -Force -ErrorAction SilentlyContinue
    }
  }
}

if ($Action -contains 'IsolatedCheck') {
  if ([string]::IsNullOrWhiteSpace($IsolatedConfigPath)) {
    $configLines = [System.Collections.Generic.List[string]]::new()
    $configLines.Add('config-version: 8')
    $configLines.Add('server:')
    $configLines.Add('  host: "127.0.0.1"')
    $configLines.Add('  port: 8317')
    $configLines.Add('management:')
    $configLines.Add('  allow-remote: false')
    $configLines.Add('  disable-control-panel: true')
    $configLines.Add('access:')
    $configLines.Add('  api-keys:')
    $configLines.Add('    - "isolated-check-placeholder"')
    $configLines.Add('oauth:')
    $configLines.Add('  auth-dir: "/root/.cli-proxy-api"')
    $configLines.Add('plugins:')
    $configLines.Add('  enabled: true')
    $configLines.Add('  configs:')
    foreach ($entry in $entries) {
      $configLines.Add("    $($entry.name):")
      $configLines.Add('      enabled: true')
    }
    $configLines.Add('observability:')
    $configLines.Add('  logs:')
    $configLines.Add('    logging-to-file: false')
    $configLines.Add('  usage:')
    $configLines.Add('    usage-statistics-enabled: false')
    $isolatedConfig = $configLines -join "`n"
  } else {
    $isolatedConfigPathFull = if ([IO.Path]::IsPathRooted($IsolatedConfigPath)) { $IsolatedConfigPath } else { Join-Path $repoRoot $IsolatedConfigPath }
    $isolatedConfig = (Get-Content -LiteralPath $isolatedConfigPathFull -Raw).Replace("`r`n", "`n").TrimEnd("`n")
  }

  $isolatedPayload = @'
set -Eeuo pipefail
STAGE=/var/tmp/plugins-isolated-parameterized
IMG='__IMAGE__'
STAGE_DIR='__STAGE_DIR__'
NAME=plugins-isolated-check
__PLUGIN_SPECS__
sha() { sha256sum "$1" | cut -d' ' -f1; }
docker image inspect "$IMG" >/dev/null || { echo IMAGE_MISSING; exit 20; }
docker rm -f "$NAME" >/dev/null 2>&1 || true
rm -rf "$STAGE"; mkdir -m 700 -p "$STAGE/plugins" "$STAGE/auth" "$STAGE/data"
i=0
for name in "${NAMES[@]}"; do
  [ "$(sha "$STAGE_DIR/${name}")" = "${WANT_SHAS[$i]}" ] || { echo "CANDIDATE_SHA_MISMATCH name=$name"; exit 20; }
  install -m 755 "$STAGE_DIR/$name" "$STAGE/plugins/$name"
  i=$((i + 1))
done
cat >"$STAGE/config.yaml" <<'YAML'
__ISOLATED_CONFIG__
YAML
docker run -d --network none --name "$NAME" \
  -v "$STAGE/config.yaml":/CLIProxyAPI/config.yaml:ro \
  -v "$STAGE/plugins":/CLIProxyAPI/plugins:ro \
  -v "$STAGE/auth":/root/.cli-proxy-api \
  -v "$STAGE/data":/CLIProxyAPI/data \
  "$IMG" >/dev/null
for _ in $(seq 1 45); do
  LOG=$(docker logs "$NAME" 2>&1 || true)
  matched=0
  for pat in "${PATTERNS[@]}"; do
    printf '%s\n' "$LOG" | grep -Eq -- "$pat" && matched=$((matched + 1))
  done
  [ "$matched" = "$PLUGIN_COUNT" ] && break
  sleep 2
done
docker logs "$NAME" >"$STAGE/start.log" 2>&1 || true
docker inspect --format 'ISOLATED_CONTAINER {{.State.Status}} restarts={{.RestartCount}} oom={{.State.OOMKilled}}' "$NAME" || true
docker rm -f "$NAME" >/dev/null 2>&1 || true
echo "=== pluginhost lines ($(wc -l <"$STAGE/start.log") total log lines) ==="
grep -iE 'pluginhost|panic|fatal error|failed to load|exec format' "$STAGE/start.log" | sed -E 's/(token|key|secret|sid)[=:][^ ,]+/\1=<redacted>/Ig' | cut -c1-220 | head -12
registered=0
for pat in "${PATTERNS[@]}"; do
  grep -Eq -- "$pat" "$STAGE/start.log" && registered=$((registered + 1))
done
echo "REGISTRATIONS_MATCHED=$registered/$PLUGIN_COUNT"
echo "FAULT_LINES=$(grep -ciE 'panic:|fatal error|failed to load|exec format error' "$STAGE/start.log" || true)"
echo "PLUGIN_ERROR_LINES=$(grep -ciE '\[(workbuddy|traework)\].*(error|fatal)' "$STAGE/start.log" || true)"
# Diagnostic echo of the (usually empty) plugin error lines: grep exits 1 on
# zero matches, and pipefail turns that into a script exit on the success
# path (first hit 2026-12-21 after the dead-session quieting emptied the log).
grep -iE '\[(workbuddy|traework)\].*(error|fatal)' "$STAGE/start.log" | sed -E 's/(token|key|secret|sid)[=:][^ ,]+/\1=<redacted>/Ig' | cut -c1-200 | head -5 || true
echo "LEFTOVER_CONTAINERS=$(docker ps -a --filter name="$NAME" -q | wc -l)"
# All start.log consumers must run BEFORE the stage cleanup below: the
# deleted-file grep reads as "" under `|| true` and would misreport
# ISOLATED_FAULT_LINES_PRESENT on the success path (2026-12-21).
[ "$registered" = "$PLUGIN_COUNT" ] || { echo ISOLATED_REGISTRATION_INCOMPLETE; exit 20; }
[ "$(grep -ciE 'panic:|fatal error|failed to load|exec format error' "$STAGE/start.log" || true)" = 0 ] || { echo ISOLATED_FAULT_LINES_PRESENT; exit 20; }
rm -rf --one-file-system "$STAGE"
echo ISOLATED_CHECK_DONE
'@
  $isolatedPayload = $isolatedPayload.
    Replace('__IMAGE__', $IsolatedImage).
    Replace('__STAGE_DIR__', $StageDir).
    Replace('__PLUGIN_SPECS__', (New-PluginSpecBlock)).
    Replace('__ISOLATED_CONFIG__', $isolatedConfig)
  if ($isolatedPayload -match '__[A-Z0-9_]{3,}__') {
    throw 'Unfilled placeholder in isolated-check payload.'
  }
  Invoke-LauncherRemoteCommand -Python $py -ProjectRoot $repoRoot -Config $config -Profile $Profile -Command $isolatedPayload -IdleTimeoutSeconds 300 -HardTimeoutSeconds 600
}

if ($Action -contains 'Swap') {
  $applyFlag = if ($Apply) { '1' } else { '0' }
  $swapPayload = @'
set -Eeuo pipefail
umask 077
apply=__APPLY__
dir=/opt/cliproxyapi-cn
container=cli-proxy-api-cn
stage='__STAGE_DIR__'
label='__LABEL__'
__PLUGIN_SPECS__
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
i=0
for name in "${NAMES[@]}"; do
  [ "$(sha "$stage/$name")" = "${WANT_SHAS[$i]}" ] || { echo "STAGED_SHA_MISMATCH name=$name"; exit 20; }
  [ "$(sha "$dir/plugins/$name")" = "${LIVE_SHAS[$i]}" ] || { echo "LIVE_SHA_MISMATCH name=$name"; exit 20; }
  i=$((i + 1))
done
image=$(docker inspect "$container" --format '{{.Image}}')
config_sha=$(sha "$dir/config.yaml")
idle
summary=""
i=0
for name in "${NAMES[@]}"; do
  summary="$summary $name=${LIVE_SHAS[$i]}->${WANT_SHAS[$i]}"
  i=$((i + 1))
done
echo "PLUGIN_SWAP_PREVIEW$summary image=$image"
[ "$apply" = 1 ] || { echo DRY_RUN_OK; exit 0; }
exec 8</run/cpa-admission/requests.lock
flock -w 120 -x 8 || exit 75
idle
bk="$dir/backups/$(date -u +%Y%m%dT%H%M%S.%NZ)-$label"
mkdir -m 700 "$bk"
for name in "${NAMES[@]}"; do
  cp -a "$dir/plugins/$name" "$bk/$name"
done
i=0
for name in "${NAMES[@]}"; do
  [ "$(sha "$bk/$name")" = "${LIVE_SHAS[$i]}" ] || { echo "BACKUP_SHA_MISMATCH name=$name"; exit 20; }
  i=$((i + 1))
done
mutated=0
rollback() {
  rc=$?
  trap - EXIT HUP INT TERM
  if [ "$mutated" = 1 ]; then
    for name in "${NAMES[@]}"; do
      cp "$bk/$name" "$dir/plugins/.$name.rollback"
      mv -f "$dir/plugins/.$name.rollback" "$dir/plugins/$name"
    done
    docker compose -f "$dir/compose.yml" up -d --force-recreate --pull never
    echo "ROLLBACK_RESTORED backup=$bk"
  fi
  exit "$rc"
}
trap rollback EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
for name in "${NAMES[@]}"; do
  install -m 755 "$stage/$name" "$dir/plugins/.$name.new"
done
mutated=1
for name in "${NAMES[@]}"; do
  mv -f "$dir/plugins/.$name.new" "$dir/plugins/$name"
done
pre=$(date -u -d '2 seconds ago' +%FT%TZ)
docker compose -f "$dir/compose.yml" up -d --force-recreate --pull never
ready
log=''
for _ in $(seq 1 45); do
  log=$(docker logs --since "$pre" "$container" 2>&1 || true)
  matched=0
  for pat in "${PATTERNS[@]}"; do
    grep -Eq -- "$pat" <<< "$log" && matched=$((matched + 1)) || true
  done
  [ "$matched" = "$PLUGIN_COUNT" ] && break
  sleep 1
done
for pat in "${PATTERNS[@]}"; do
  grep -Eq -- "$pat" <<< "$log" || { echo "REGISTRATION_MISSING pat=$pat"; exit 10; }
done
if grep -Eiq 'panic:|fatal error|failed to load|exec format error' <<< "$log"; then
  echo START_LOG_FAULT_PATTERN
  exit 10
fi
[ "$(docker inspect "$container" --format '{{.Image}}')" = "$image" ]
[ "$(sha "$dir/config.yaml")" = "$config_sha" ]
i=0
for name in "${NAMES[@]}"; do
  [ "$(sha "$dir/plugins/$name")" = "${WANT_SHAS[$i]}" ] || { echo "POST_SWAP_SHA_MISMATCH name=$name"; exit 10; }
  i=$((i + 1))
done
mutated=0
trap - EXIT
echo "PLUGINS_PARAMETERIZED_DEPLOYED$summary backup=$bk config_unchanged=1 image_unchanged=1"
'@
  $swapPayload = $swapPayload.
    Replace('__APPLY__', $applyFlag).
    Replace('__STAGE_DIR__', $StageDir).
    Replace('__LABEL__', $Label).
    Replace('__PLUGIN_SPECS__', (New-PluginSpecBlock))
  if ($swapPayload -match '__[A-Z0-9_]{3,}__') {
    throw 'Unfilled placeholder in swap payload.'
  }
  Invoke-LauncherRemoteCommand -Python $py -ProjectRoot $repoRoot -Config $config -Profile $Profile -Command $swapPayload -IdleTimeoutSeconds 180 -HardTimeoutSeconds 300
}
