#!/usr/bin/env bash
# Aliyun isolated load check for the LF-built Trae plugin against the production
# image, together with the live WorkBuddy plugin (the production plugin set).
# No network, no credentials, read-only mounts, temp container only; the
# production container is not touched. Cleanup runs on every exit path.
set -Eeuo pipefail
STAGE=/var/tmp/trae-lf-isolated-aliyun-20261215
PROD=/opt/cliproxyapi-cn/plugins
CAND_TR=/root/cpa-trae-lf-20261215/traework-provider.so
WB_SHA=5594365b1616bc62e457cdae3b9d0284dadce53789d6ee2c3996f804dd8cd6f6
NEW_TR=8bf89183172aeacbde27d027839f0673b161a2d6297e9e9baa17db880b9099dd
IMG=cli-proxy-api-fork:v8.1.24-daily-cap-overload-retry-hold-bound
NAME=trae-lf-isolated-check
sha() { sha256sum "$1" | cut -d' ' -f1; }
cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  rm -rf --one-file-system "$STAGE"
  echo "LEFTOVER_CONTAINERS=$(docker ps -a --filter name="$NAME" -q | wc -l)"
}
trap cleanup EXIT
[ "$(sha "$CAND_TR")" = "$NEW_TR" ] || { echo CANDIDATE_TR_SHA_MISMATCH; exit 20; }
[ "$(sha "$PROD/workbuddy-provider.so")" = "$WB_SHA" ] || { echo LIVE_WB_SHA_UNEXPECTED; exit 20; }
docker image inspect "$IMG" >/dev/null || { echo IMAGE_MISSING; exit 20; }
rm -rf "$STAGE"; mkdir -m 700 -p "$STAGE/plugins" "$STAGE/auth" "$STAGE/data"
install -m 755 "$PROD/workbuddy-provider.so" "$STAGE/plugins/workbuddy-provider.so"
install -m 755 "$CAND_TR" "$STAGE/plugins/traework-provider.so"
echo "STAGED_PLUGINS workbuddy=$(sha "$STAGE/plugins/workbuddy-provider.so" | cut -c1-16) traework=$(sha "$STAGE/plugins/traework-provider.so" | cut -c1-16) traework_bytes=$(stat -c %s "$STAGE/plugins/traework-provider.so")"
cat >"$STAGE/config.yaml" <<'YAML'
config-version: 8
server:
  host: "127.0.0.1"
  port: 8317
management:
  allow-remote: false
  disable-control-panel: true
access:
  api-keys:
    - "isolated-check-placeholder"
oauth:
  auth-dir: "/root/.cli-proxy-api"
plugins:
  enabled: true
  configs:
    workbuddy-provider:
      enabled: true
      scheduler_mode: "session"
      retry_on_4xx: 0
      checkin_auto: false
      growth_auto: false
      lifecycle_auto: false
      token_keepalive: false
      rotation_enabled: false
    traework-provider:
      enabled: true
      scheduler_mode: "session"
      retry_on_4xx: 0
      checkin_auto: false
      token_keepalive: false
observability:
  logs:
    logging-to-file: false
  usage:
    usage-statistics-enabled: false
YAML
docker run -d --network none --name "$NAME" \
  -v "$STAGE/config.yaml":/CLIProxyAPI/config.yaml:ro \
  -v "$STAGE/plugins":/CLIProxyAPI/plugins:ro \
  -v "$STAGE/auth":/root/.cli-proxy-api \
  -v "$STAGE/data":/CLIProxyAPI/data \
  "$IMG" >/dev/null
WB=0; TR=0
for _ in $(seq 1 45); do
  LOG=$(docker logs "$NAME" 2>&1 || true)
  printf '%s\n' "$LOG" | grep -Eq "plugin registered plugin_id=workbuddy-provider .*version=1\.2\.0-hardened\.2" && WB=1
  printf '%s\n' "$LOG" | grep -Eq "plugin registered plugin_id=traework-provider .*version=1\.0\.6-hardened\.1" && TR=1
  [ "$WB" = 1 ] && [ "$TR" = 1 ] && break
  sleep 2
done
docker logs "$NAME" >"$STAGE/start.log" 2>&1 || true
docker inspect --format 'ISOLATED_CONTAINER {{.State.Status}} restarts={{.RestartCount}} oom={{.State.OOMKilled}}' "$NAME" || true
echo "=== pluginhost lines ($(wc -l <"$STAGE/start.log") total log lines) ==="
grep -iE 'pluginhost|panic|fatal error|failed to load|exec format' "$STAGE/start.log" | sed -E 's/(token|key|secret|sid)[=:][^ ,]+/\1=<redacted>/Ig' | cut -c1-220 | head -12 || true
[ "$WB" = 1 ] && echo ISOLATED_WB_REGISTRATION_OK || echo ISOLATED_WB_REGISTRATION_MISSING
[ "$TR" = 1 ] && echo ISOLATED_TRAE_REGISTRATION_OK || echo ISOLATED_TRAE_REGISTRATION_MISSING
echo "FAULT_LINES=$(grep -ciE 'panic:|fatal error|failed to load|exec format error' "$STAGE/start.log" || true)"
echo "PLUGIN_ERROR_LINES=$(grep -ciE '\[(workbuddy|traework)\].*(error|fatal)' "$STAGE/start.log" || true)"
grep -iE '\[(workbuddy|traework)\].*(error|fatal)' "$STAGE/start.log" | sed -E 's/(token|key|secret|sid)[=:][^ ,]+/\1=<redacted>/Ig' | cut -c1-200 | head -5 || true
[ "$WB" = 1 ] && [ "$TR" = 1 ]
echo ISOLATED_CHECK_DONE
