#!/usr/bin/env bash
# Aliyun isolated load check for BOTH hardened plugin candidates against the
# production image. No network, no credentials, read-only mounts, temp container
# only; the production container is not touched.
set -Eeuo pipefail
STAGE=/var/tmp/plugins-isolated-aliyun-20261214
PROD=/opt/cliproxyapi-cn/plugins
CAND_WB=/root/cpa-plugins-20261214/workbuddy-provider.so
CAND_TR=/root/cpa-plugins-20261214/traework-provider.so
NEW_WB=5594365b1616bc62e457cdae3b9d0284dadce53789d6ee2c3996f804dd8cd6f6
NEW_TR=25239f84755562170896e4f89ff2882487e1881c1e7f1368bdc7e63af84f31f9
IMG=cli-proxy-api-fork:v8.1.24-daily-cap-overload-retry-hold-bound
NAME=plugins-isolated-check
sha() { sha256sum "$1" | cut -d' ' -f1; }
[ "$(sha "$CAND_WB")" = "$NEW_WB" ] || { echo CANDIDATE_WB_SHA_MISMATCH; exit 20; }
[ "$(sha "$CAND_TR")" = "$NEW_TR" ] || { echo CANDIDATE_TR_SHA_MISMATCH; exit 20; }
docker image inspect "$IMG" >/dev/null || { echo IMAGE_MISSING; exit 20; }
docker rm -f "$NAME" >/dev/null 2>&1 || true
rm -rf "$STAGE"; mkdir -m 700 -p "$STAGE/plugins" "$STAGE/auth" "$STAGE/data"
install -m 755 "$CAND_WB" "$STAGE/plugins/workbuddy-provider.so"
install -m 755 "$CAND_TR" "$STAGE/plugins/traework-provider.so"
echo "STAGED_PLUGINS workbuddy=$(sha "$STAGE/plugins/workbuddy-provider.so" | cut -c1-16) traework=$(sha "$STAGE/plugins/traework-provider.so" | cut -c1-16)"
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
docker rm -f "$NAME" >/dev/null 2>&1 || true
echo "=== pluginhost lines ($(wc -l <"$STAGE/start.log") total log lines) ==="
grep -iE 'pluginhost|panic|fatal error|failed to load|exec format' "$STAGE/start.log" | sed -E 's/(token|key|secret|sid)[=:][^ ,]+/\1=<redacted>/Ig' | cut -c1-220 | head -12
[ "$WB" = 1 ] && echo ISOLATED_WB_REGISTRATION_OK || echo ISOLATED_WB_REGISTRATION_MISSING
[ "$TR" = 1 ] && echo ISOLATED_TRAE_REGISTRATION_OK || echo ISOLATED_TRAE_REGISTRATION_MISSING
echo "FAULT_LINES=$(grep -ciE 'panic:|fatal error|failed to load|exec format error' "$STAGE/start.log" || true)"
echo "PLUGIN_ERROR_LINES=$(grep -ciE '\[(workbuddy|traework)\].*(error|fatal)' "$STAGE/start.log" || true)"
grep -iE '\[(workbuddy|traework)\].*(error|fatal)' "$STAGE/start.log" | sed -E 's/(token|key|secret|sid)[=:][^ ,]+/\1=<redacted>/Ig' | cut -c1-200 | head -5
rm -rf --one-file-system "$STAGE"
echo "LEFTOVER_CONTAINERS=$(docker ps -a --filter name="$NAME" -q | wc -l)"
echo ISOLATED_CHECK_DONE
