#requires -Version 7
# 2026-12-06 post-swap acceptance for the v8.1.16 fork generation. Sequential
# loopback single-shots through admission (127.0.0.1:8318), each gated on lane
# health before and after; a 429/5xx or unexpected signal stops the probe with
# no automatic retry. Keys and tokens are never echoed.
param()
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. (Join-Path $repoRoot 'scripts/lib/project_environment.ps1')
$python = Resolve-ProjectPython -ProjectRoot $repoRoot
$config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot
$command = @'
set -u
set -o pipefail
umask 077
ROOT=$(mktemp -d /root/v8116-accept-XXXXXXXX)
trap 'rm -rf --one-file-system -- "$ROOT"' EXIT
API_KEY=$(python3 -c 'import yaml,pathlib;print(yaml.safe_load(pathlib.Path("/opt/cliproxyapi/config.yaml").read_text())["access"]["api-keys"][0])')
lanes_healthy() {
  python3 - "$1" <<'PY'
import json, sys, urllib.request
lane_name = sys.argv[1]
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open("http://127.0.0.1:8318/healthz", timeout=5) as response:
    d = json.load(response)
st = (d.get("lanes", {}).get(lane_name) or {}).get("state", {})
if st.get("hold_reason") is not None or st.get("cooldown_active"):
    print("LANE_BLOCKED %s hold=%r cooldown=%s" % (lane_name, st.get("hold_reason"), st.get("cooldown_active")))
    raise SystemExit(4)
if st.get("inflight", 0) or st.get("pending", 0):
    print("LANE_BUSY %s inflight=%s pending=%s" % (lane_name, st.get("inflight"), st.get("pending")))
    raise SystemExit(5)
print("LANE_IDLE %s" % lane_name)
PY
}
gate() {
  rc=0
  lanes_healthy "$2" || rc=$?
  [ "$rc" = 0 ] && return 0
  if [ "$rc" != 5 ]; then echo "ABORT=$1 rc=$rc"; exit 4; fi
  waited=0
  while [ "$waited" -lt 90 ]; do
    sleep 10; waited=$((waited + 10))
    rc=0
    lanes_healthy "$2" || rc=$?
    [ "$rc" = 0 ] && return 0
    [ "$rc" = 5 ] || { echo "ABORT=$1 rc=$rc"; exit 4; }
  done
  echo "ABORT=$1 lane_still_busy"
  exit 4
}
chat_single() {
  model="$1"; body="$2"; out="$ROOT/$model.body"
  st=$(curl --silent --show-error --max-time 180 --output "$out" --write-out "%{http_code} %{time_starttransfer} %{time_total}" \
    -H "Authorization: Bearer $API_KEY" -H "Content-Type: application/json" \
    --data "$body" http://127.0.0.1:8318/v1/chat/completions)
  tag=$(echo "$model" | tr '.-' '__' | tr 'a-z' 'A-Z')
  echo "${tag}_HTTP=$st"
  python3 - "$out" "$model" "$st" <<'PY'
import json, sys
path, model, status = sys.argv[1], sys.argv[2], sys.argv[3]
tag = model.upper().replace(".", "_").replace("-", "_")
text = open(path, encoding="utf-8", errors="replace").read()
code = status.split()[0]
if code != "200":
    print("%s_NON_200_BODY=%r" % (tag, text[:240]))
    raise SystemExit(0)
parts, terminal, served = [], False, set()
for line in text.splitlines():
    if not line.startswith("data: "):
        continue
    payload = line[6:].strip()
    if payload == "[DONE]":
        terminal = True
        continue
    try:
        ev = json.loads(payload)
    except ValueError:
        continue
    if ev.get("model"):
        served.add(str(ev["model"]))
    if ev.get("usage"):
        u = ev["usage"]
        print("%s_USAGE in=%s cached=%s out=%s" % (tag, u.get("prompt_tokens"), (u.get("prompt_tokens_details") or {}).get("cached_tokens"), u.get("completion_tokens")))
    for choice in ev.get("choices") or []:
        parts.append(str((choice.get("delta") or {}).get("content") or ""))
print("%s_TERMINAL=%s TEXT=%r" % (tag, str(terminal).lower(), "".join(parts).strip()[:80]))
print("%s_SERVED_MODEL=%s" % (tag, ", ".join(sorted(served)) or "unknown"))
for marker in ("VALIDATION_REQUIRED", "PERMISSION_DENIED", "operator_review_required", "TOS_VIOLATION", "server_is_overloaded", "repeat_rejected", "account_restricted"):
    if marker in text:
        print("%s_SIGNAL=%s" % (tag, marker))
PY
}
responses_single() {
  model="$1"; input="$2"; extra="$3"; out="$ROOT/$model.rbody"
  st=$(curl --silent --show-error --max-time 180 --output "$out" --write-out "%{http_code} %{time_starttransfer} %{time_total}" \
    -H "Authorization: Bearer $API_KEY" -H "Content-Type: application/json" \
    --data "{\"model\":\"$model\",\"stream\":false,\"store\":false,\"max_output_tokens\":256,\"input\":$input$extra}" \
    http://127.0.0.1:8318/v1/responses)
  tag=$(echo "$model" | tr '.-' '__' | tr 'a-z' 'A-Z')
  echo "${tag}_HTTP=$st"
  python3 - "$out" "$model" "$st" <<'PY'
import json, sys
path, model, status = sys.argv[1], sys.argv[2], sys.argv[3]
tag = model.upper().replace(".", "_").replace("-", "_")
text = open(path, encoding="utf-8", errors="replace").read()
try:
    d = json.loads(text)
except ValueError:
    print("%s_NON_JSON=%r" % (tag, text[:240]))
    raise SystemExit(0)
if status.split()[0] != "200" or d.get("error"):
    err = d.get("error") or {}
    print("%s_ERROR type=%r code=%r message=%r" % (tag, err.get("type"), err.get("code"), str(err.get("message"))[:200]))
    raise SystemExit(0)
out_text = "".join(
    part.get("text", "")
    for item in d.get("output") or [] if isinstance(item, dict) and item.get("type") == "message"
    for part in item.get("content") or [] if isinstance(part, dict))
usage = d.get("usage") or {}
print("%s_STATUS=%s MODEL=%r TEXT=%r IN=%s CACHED=%s OUT=%s" % (
    tag, d.get("status"), d.get("model"), out_text.strip()[:60], usage.get("input_tokens"),
    (usage.get("input_tokens_details") or {}).get("cached_tokens"), usage.get("output_tokens")))
for marker in ("VALIDATION_REQUIRED", "PERMISSION_DENIED", "operator_review_required", "TOS_VIOLATION", "server_is_overloaded", "repeat_rejected", "11128", "account_restricted"):
    if marker in text:
        print("%s_SIGNAL=%s" % (tag, marker))
PY
}
step() { echo "== $1"; }

step "runtime"
docker inspect cli-proxy-api --format 'IMAGE={{.Config.Image}} IMAGE_ID={{.Image}} STARTED={{.State.StartedAt}} RESTARTS={{.RestartCount}}'
docker exec cli-proxy-api sha256sum /CLIProxyAPI/CLIProxyAPI | cut -c1-64 | sed 's/^/RUNTIME_BINARY_SHA=/'
docker logs cli-proxy-api 2>&1 | grep -o 'plugin registered plugin_id=[a-z0-9-]* .*version=[0-9.]*' | sort -u || true
docker logs cli-proxy-api 2>&1 | grep -m1 -o 'CLIProxyAPI Version: [^ ]*.*' || true

gate lanes_before_hydrogen antigravity-oauth
step "probe 1/5: gemini-4-hydrogen-xhigh (antigravity lane, chat stream)"
chat_single "gemini-4-hydrogen-xhigh" '{"model":"gemini-4-hydrogen-xhigh","stream":true,"messages":[{"role":"user","content":"Return the word PONG only."}]}'
gate lanes_after_hydrogen antigravity-oauth

gate lanes_before_deepseek workbuddy-oauth
step "probe 2/5: deepseek-v4.1-flash (workbuddy lane, plugin 1.0.2)"
chat_single "deepseek-v4.1-flash" '{"model":"deepseek-v4.1-flash","stream":true,"messages":[{"role":"user","content":"Return the word PONG only."}]}'
gate lanes_after_deepseek workbuddy-oauth

gate lanes_before_glm54 zhipu-coding-plan
step "probe 3/5: glm-5.4 (zhipu coding plan, responses wire with developer item)"
responses_single "glm-5.4" '[{"type":"message","role":"developer","content":[{"type":"input_text","text":"You are a terse assistant. Follow the user instruction exactly."}]},{"type":"message","role":"user","content":[{"type":"input_text","text":"Reply with exactly: GLM54_OK"}]}]' ''
gate lanes_after_glm54 zhipu-coding-plan

gate lanes_before_sol chatgpt-oauth
step "probe 4/5: gpt-6.2-sol (chatgpt lane, responses wire)"
responses_single "gpt-6.2-sol" '[{"type":"message","role":"user","content":[{"type":"input_text","text":"Reply with exactly: GPT62_OK"}]}]' ',"reasoning":{"effort":"low"}'

gate lanes_before_glm53start zcode-start-plan
step "probe 5/5: glm-5.3-flash-start (zcode-start-plan, responses wire)"
responses_single "glm-5.3-flash-start" '[{"type":"message","role":"user","content":[{"type":"input_text","text":"Reply with exactly: ZCODE_OK"}]}]' ''

step "cache-canary"
python3 /opt/cliproxyapi/cpa-health.py cache-canary || echo CANARY_RC=$?

step "management config readback (v8)"
python3 - <<'PY'
import json, pathlib, urllib.request
key = pathlib.Path("/root/.cpa-management-key").read_text(encoding="utf-8").strip()
req = urllib.request.Request(
    "http://127.0.0.1:8317/v8/management/config",
    headers={"Authorization": f"Bearer {key}"},
)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open(req, timeout=10) as resp:
    cfg = json.load(resp)
srv = cfg.get("server") or {}
kv = srv.get("kv-store") or {}
routing = cfg.get("routing") or {}
ag = ((cfg.get("oauth") or {}).get("providers") or {}).get("antigravity") or {}
print("MGMT_READBACK_OK", json.dumps({
    "shutdown_timeout": srv.get("shutdown-timeout"),
    "kv_store": {
        "disabled": kv.get("disabled"),
        "sync_mode": kv.get("sync-mode"),
        "ttl_refresh_threshold": kv.get("ttl-refresh-threshold"),
        "thought_signature_ttl": kv.get("thought-signature-ttl"),
    },
    "routing_strategy": routing.get("strategy"),
    "session_affinity": routing.get("session-affinity"),
    "session_affinity_ttl": routing.get("session-affinity-ttl"),
    "session_affinity_rebind_on": routing.get("session-affinity-rebind-on"),
    "antigravity_daily_cap": ag.get("per-credential-daily-cap"),
    "antigravity_tos_pause": ag.get("tos-pause-window"),
    "antigravity_conn_pool": ag.get("connection-pool"),
    "antigravity_sensitive_patterns_count": len(ag.get("sensitive-patterns-replace") or []),
}, sort_keys=True))
PY

step "final lane states"
for lane in antigravity-oauth workbuddy-oauth chatgpt-oauth zhipu-coding-plan zcode-start-plan; do lanes_healthy "$lane" || true; done

step "container log fault scan (last 10m)"
echo -n "PANIC_FATAL_COUNT="
docker logs --since 10m cli-proxy-api 2>&1 | grep -ciE "panic:|fatal error:" || true
echo -n "LEVEL_ERROR_COUNT="
docker logs --since 10m cli-proxy-api 2>&1 | grep -icE " level=error " || true

echo ACCEPTANCE_DONE
'@
Invoke-LauncherRemoteCommand -Python $python -ProjectRoot $repoRoot -Config $config -Profile bwg -Command $command -IdleTimeoutSeconds 300 -HardTimeoutSeconds 1200
