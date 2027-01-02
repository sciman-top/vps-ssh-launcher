set -u
DIAGNOSTIC_DIR=$(mktemp -d /tmp/cpa-doctor.XXXXXXXXXX) || exit 1
trap 'rm -rf -- "$DIAGNOSTIC_DIR"' EXIT
chmod 700 -- "$DIAGNOSTIC_DIR" || {
  echo "doctor_diagnostic_dir=PRIVATE_MODE_FAILED"
  exit 1
}
VERIFY_TLS="$DIAGNOSTIC_DIR/verify_tls.py"
cat >"$VERIFY_TLS" <<'PY'
__VERIFIED_TLS_HELPER__
PY
chmod 600 -- "$VERIFY_TLS" || {
  echo "doctor_tls_helper=PRIVATE_MODE_FAILED"
  exit 1
}
tls_curl_args() {
  python3 - "$VERIFY_TLS" "$DIAGNOSTIC_DIR/tls" "$1" "$2" <<'PY'
import importlib.util
import os
import sys

helper_path, verify_root, host, port = sys.argv[1:]
spec = importlib.util.spec_from_file_location("cpa_doctor_verify_tls", helper_path)
if spec is None or spec.loader is None:
    raise RuntimeError("cannot load local TLS verification helper")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
os.makedirs(verify_root, mode=0o700, exist_ok=True)
os.chmod(verify_root, 0o700)
os.environ["VPS_LOCAL_TLS_VERIFY_DIR"] = verify_root
curl_args = module.verified_live_tls_curl_args(host, port)
if (
    len(curl_args) != 2
    or curl_args[0] != "--cacert"
    or not isinstance(curl_args[1], str)
    or not os.path.isabs(curl_args[1])
    or any(char in curl_args[1] for char in "\r\n")
):
    raise RuntimeError("unexpected local TLS curl arguments")
# Bash command substitution removes NUL bytes. Emit one inspected argument
# per line and read it into an array without shell evaluation.
print("\n".join(curl_args))
PY
}
STRICT=1
DOCTOR_FAILED=0
DIR=/opt/cliproxyapi
ADMISSION_INTEGRITY_CHECK=/usr/local/libexec/cpa-admission-integrity-check
ADMISSION_INTEGRITY_DROPIN=/etc/systemd/system/cpa-admission.service.d/10-integrity.conf
ADMISSION_INTEGRITY_PIN=/etc/vps-ssh-launcher/cpa-admission.sha256
WORKBUDDY_VERSION_CHECK=$(printf %s '__CPA_WORKBUDDY_VERSION_CHECK_B64__' | base64 -d)
# 2026-11-20: the CN lane keeps every INTL credential disabled. The
# workbuddy-ai-provider plugin is closed dark (it must not register), so a
# disabled INTL auth file cannot be routed; the plugin still reads the files on
# its periodic credit sweep and a bare 429 is what a sweep over an exhausted
# balance returns. Only `disabled` flips: refresh material and loginPlatform
# stay untouched so a still-valid INTL token is not invalidated by this change.
# CPA_DIR is absolute, so the auth directory needs no container path mapping.
WORKBUDDY_INTL_PREFIX=workbuddyai-

mark_fail() {
  echo "$1=FAIL"
  DOCTOR_FAILED=1
}

echo "==cpa-doctor=="
date -u +%FT%TZ
hostname
oauth_egress_override=0
oauth_egress_proxy=0
while IFS= read -r proxy_line; do
  proxy_key=${proxy_line%%=*}
  proxy_value=${proxy_line#*=}
  case "$proxy_key" in
    HTTPS_PROXY|https_proxy|HTTP_PROXY|http_proxy|ALL_PROXY|all_proxy)
      proxy_host=${proxy_value##*@}
      proxy_host=${proxy_host#*://}
      proxy_host=${proxy_host%%[/:]*}
      proxy_host=${proxy_host%%:*}
      proxy_host=${proxy_host,,}
      case ",${NO_PROXY:-${no_proxy:-}}," in
        *",$proxy_host,"*) continue ;;
      esac
      # A generic proxy pointed at an OAuth host is an override of that
      # host. It must not match a generic proxy pointed elsewhere.
      case "$proxy_host" in
        *googleapis.com|accounts.google.com|*openai.com|*chatgpt.com|*anthropic.com)
          oauth_egress_proxy=1
          echo "oauth_egress_proxy_var=$proxy_key"
          ;;
      esac
      ;;
    NO_PROXY|no_proxy) continue ;;
    *)
      oauth_egress_override_var=0
      case "$proxy_key" in
        OAI_OAUTH_BASE_URL|OAI_OAUTH_API_BASE|OAI_OAUTH_ENDPOINT|OAI_OAUTH_PROXY|OAI_AUTH_BASE_URL|OAI_AUTH_API_BASE|OAI_AUTH_ENDPOINT|OAI_AUTH_PROXY|OPENAI_OAUTH_BASE_URL|OPENAI_OAUTH_API_BASE|OPENAI_OAUTH_ENDPOINT|OPENAI_OAUTH_PROXY|OPENAI_AUTH_BASE_URL|OPENAI_AUTH_API_BASE|OPENAI_AUTH_ENDPOINT|OPENAI_AUTH_PROXY|CHATGPT_OAUTH_BASE_URL|CHATGPT_OAUTH_API_BASE|CHATGPT_OAUTH_ENDPOINT|CHATGPT_OAUTH_PROXY|CHATGPT_AUTH_BASE_URL|CHATGPT_AUTH_API_BASE|CHATGPT_AUTH_ENDPOINT|CHATGPT_AUTH_PROXY|CODEX_OAUTH_BASE_URL|CODEX_OAUTH_API_BASE|CODEX_OAUTH_ENDPOINT|CODEX_OAUTH_PROXY|CODEX_AUTH_BASE_URL|CODEX_AUTH_API_BASE|CODEX_AUTH_ENDPOINT|CODEX_AUTH_PROXY|OAI_BASE_URL|OAI_API_BASE|OAI_ENDPOINT|OAI_PROXY|OPENAI_BASE_URL|OPENAI_API_BASE|OPENAI_ENDPOINT|OPENAI_PROXY|CHATGPT_BASE_URL|CHATGPT_API_BASE|CHATGPT_ENDPOINT|CHATGPT_PROXY|CODEX_BASE_URL|CODEX_API_BASE|CODEX_ENDPOINT|CODEX_PROXY)
          oauth_egress_override_var=1
          ;;
      esac
      if [ "$oauth_egress_override_var" = 1 ]; then
        oauth_egress_override=1
        case "$proxy_key" in
          OAI_OAUTH_*|OAI_AUTH_*|OPENAI_OAUTH_*|OPENAI_AUTH_*|CHATGPT_OAUTH_*|CHATGPT_AUTH_*|CODEX_OAUTH_*|CODEX_AUTH_*)
            oauth_egress_override_kind=OAUTH_AUTHENTICATION
            ;;
          OAI_BASE_*|OPENAI_BASE_*|CHATGPT_BASE_*|CODEX_BASE_*)
            oauth_egress_override_kind=HOSTED_BASE
            ;;
          *)
            oauth_egress_override_kind=PROVIDER_ROUTE
            ;;
        esac
        echo "oauth_egress_override_kind=$oauth_egress_override_kind"
      fi
      ;;
  esac
done < <(env)
if [ "$oauth_egress_override" = 1 ] || [ "$oauth_egress_proxy" = 1 ]; then
  echo "oauth_upstream_egress_override=PRESENT"
  mark_fail oauth-upstream-egress
else
  echo "oauth_upstream_egress=no_explicit_upstream_override"
fi
echo "==container=="
if summary="$(docker inspect --format "status={{.State.Status}} restart={{.RestartCount}} started={{.State.StartedAt}} image={{.Config.Image}}" cli-proxy-api 2>/dev/null)"; then
  # Truncate the image reference to its final path segment, matching the
  # model-substitution section below: a private-registry reference can
  # carry registry host or userinfo, which has no business in doctor
  # output while the repo digest check keeps the full reference usable.
  printf '%s image=%s\n' "${summary% image=*}" "${summary##*image=}"
else
  mark_fail container
fi
RUNNING_IMAGE=$(docker inspect --format "{{.Config.Image}}" cli-proxy-api 2>/dev/null || true)
if [ -n "$RUNNING_IMAGE" ] && docker image inspect --format "repo_digests={{json .RepoDigests}}" "$RUNNING_IMAGE" 2>/dev/null; then
  echo image-available=OK
else
  mark_fail image-available
fi
if docker inspect --format '{{.HostConfig.LogConfig.Config}}' cli-proxy-api 2>/dev/null | grep -Fq 'max-size:32m'; then
  echo container-log-rotation=OK
else
  mark_fail container-log-rotation
fi
if grep -Fq 'umask 077' "$DIR/compose.yml" &&
   grep -Fq 'exec ./CLIProxyAPI' "$DIR/compose.yml"; then
  echo compose-umask=OK
else
  mark_fail compose-umask
fi
echo "==runtime-binary=="
# What the container actually executes must be the ledgered fork build, in
# either deployment shape. 2026-11-08 exit-126 proved the entrypoint binary
# is load-bearing and that an image tag alone says nothing about which binary
# serves requests; the fork-image derivation
# (docs/runbooks/cpa-fork-image-derivation-rfc.md) makes the image carry the
# binary, but a rollback legitimately restores the bind-mount shape. So the
# source is reported and only "executes something the ledger does not
# describe" fails. The ledger is injected from the repo at stream time; the
# rebuild transaction that swaps the binary must update
# scripts/remote/fork-binary.sha256 in the same commit.
FORK_SHA_EXPECT="__CPA_FORK_BINARY_SHA_VALUE__"
case "$FORK_SHA_EXPECT" in
  [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]*) : ;;
  *)
    echo "runtime_binary_ledger=INVALID_OR_MISSING"
    mark_fail runtime-binary-ledger
    FORK_SHA_EXPECT=""
    ;;
esac
FORK_MOUNTS=$(docker inspect cli-proxy-api --format '{{range .Mounts}}{{.Destination}} {{end}}' 2>/dev/null || true)
case " $FORK_MOUNTS " in
  *" /CLIProxyAPI/CLIProxyAPI "*) FORK_SRC=bind_mount ;;
  "") FORK_SRC=unknown ;;
  *) FORK_SRC=image ;;
esac
echo "runtime_binary_source=$FORK_SRC"
if [ "$FORK_SRC" = "unknown" ]; then
  mark_fail runtime-binary-source
fi
if [ -n "$FORK_SHA_EXPECT" ]; then
  FORK_SHA_GOT=$(docker exec cli-proxy-api sha256sum /CLIProxyAPI/CLIProxyAPI 2>/dev/null | awk '{print $1}')
  if [ "$FORK_SHA_GOT" = "$FORK_SHA_EXPECT" ]; then
    echo "runtime_binary_hash=MATCH"
  else
    echo "runtime_binary_hash=MISMATCH got=${FORK_SHA_GOT:-unavailable}"
    mark_fail runtime-binary-hash
  fi
fi
echo "==listeners=="
if ss -ltnp | grep -E ":(8317|8318|8443)\b"; then
  :
else
  mark_fail listeners
fi
echo "==admission-integrity=="
# Clear any log an earlier run left behind: a check that fails before it ever
# reaches the checker must not print a stale success line as its reason.
rm -f "$DIAGNOSTIC_DIR/cpa-admission-integrity.log"
# The unit ships no ExecStartPre of its own, so a value there can only come
# from the drop-in having been loaded: a file on disk is not a loaded unit.
# ExecStartPre then runs as the unit's own User=, so a checker or pin that
# only root can read would pass a root-only probe here and still block every
# future start of the service. If systemd cannot answer, do NOT fall back to
# root: that is exactly the false green this block exists to prevent.
ADMISSION_SERVICE_USER=$(systemctl show cpa-admission.service -p User --value 2>/dev/null) || ADMISSION_SERVICE_USER=""
if [ -z "$ADMISSION_SERVICE_USER" ]; then
  mark_fail admission-integrity
  echo admission-integrity=UNREADABLE
  echo "admission_integrity_service_user=<unknown: systemctl unavailable>"
elif [ -x "$ADMISSION_INTEGRITY_CHECK" ] &&
   [ -f "$ADMISSION_INTEGRITY_DROPIN" ] &&
   grep -Fq 'ExecStartPre=/usr/local/libexec/cpa-admission-integrity-check' "$ADMISSION_INTEGRITY_DROPIN" &&
   systemctl show cpa-admission.service -p ExecStartPre --value |
     grep -Fq "$ADMISSION_INTEGRITY_CHECK" &&
   [ -f "$ADMISSION_INTEGRITY_PIN" ] &&
   [ "$(awk 'NF {print $1; exit}' "$ADMISSION_INTEGRITY_PIN")" = "__CPA_ADMISSION_PIN_VALUE__" ] &&
   runuser -u "$ADMISSION_SERVICE_USER" -- "$ADMISSION_INTEGRITY_CHECK" >"$DIAGNOSTIC_DIR/cpa-admission-integrity.log" 2>&1; then
  echo admission-integrity=OK
else
  mark_fail admission-integrity
  echo "admission_integrity_service_user=$ADMISSION_SERVICE_USER"
  tail -n 3 "$DIAGNOSTIC_DIR/cpa-admission-integrity.log" 2>/dev/null || true
fi
rm -f "$DIAGNOSTIC_DIR/cpa-admission-integrity.log"
echo "==nginx-guardrails=="
if grep -Eq '^[[:space:]]*listen[[:space:]]+8443[[:space:]]+ssl;' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo public-listen=OK
else
  mark_fail public-listen
fi
if grep -Eq 'location[[:space:]]+~[[:space:]]+\^/[0-9a-f]{16}/v1/' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo random-path=OK
else
  mark_fail random-path
fi
if grep -Fq 'access_log /var/log/nginx/cpa_gateway.access.log cpa_safe;' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo safe-access-log=OK
else
  mark_fail safe-access-log
fi
if grep -Fq 'time=[$time_local]' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo safe-log-timestamp=OK
else
  mark_fail safe-log-timestamp
fi
if grep -Fq 'map $uri $cpa_route_class {' /etc/nginx/conf.d/cpa-gateway.conf &&
   grep -Fq 'route=$cpa_route_class' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo safe-route-class=OK
else
  echo safe-route-class=LEGACY_UNPROJECTED
fi
if grep -Fq 'limit_req=$limit_req_status limit_conn=$limit_conn_status' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo safe-limit-status=OK
else
  mark_fail safe-limit-status
fi
if grep -Fq 'retry_after=$cpa_retry_after_class' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo safe-retry-after=OK
else
  mark_fail safe-retry-after
fi
# A 429 without Retry-After tells a well-behaved client nothing about how long to
# wait. The map keeps the header off every response the local limiters did not
# reject, so this asserts both halves of the contract: the header exists AND it
# is scoped by the throttle-status map rather than applied unconditionally.
if grep -Fq 'add_header Retry-After $cpa_throttle_retry_after always;' /etc/nginx/conf.d/cpa-gateway.conf &&
   grep -Fq 'map "$limit_req_status:$limit_conn_status" $cpa_throttle_retry_after {' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo safe-throttle-retry-after=OK
else
  mark_fail safe-throttle-retry-after
fi
if grep -Fq 'client_max_body_size 32m;' /etc/nginx/conf.d/cpa-gateway.conf &&
   grep -Fq 'proxy_buffering off;' /etc/nginx/conf.d/cpa-gateway.conf &&
   grep -Fq 'proxy_read_timeout 300s;' /etc/nginx/conf.d/cpa-gateway.conf &&
   grep -Fq 'proxy_send_timeout 300s;' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo gateway-transport=OK
else
  mark_fail gateway-transport
fi
if fail2ban-client get cpa-gateway logpath 2>/dev/null | grep -Fq '/var/log/nginx/cpa_gateway.access.log'; then
  echo fail2ban-file-monitor=OK
else
  mark_fail fail2ban-file-monitor
fi
if grep -Fq 'auth_request /_cpa_auth;' /etc/nginx/conf.d/cpa-gateway.conf &&
   grep -Fq 'auth_status=(401|403)' /etc/fail2ban/filter.d/cpa-gateway.conf; then
  echo client-auth-classification=OK
else
  mark_fail client-auth-classification
fi
# Assert the regex BEHAVIOUR, not its literal text. A pinned literal only
# proves the file was not edited; it cannot prove the expression still matches
# the log the running nginx actually writes. Measured on bwg 2026-11-09: the
# deployed regex was byte-identical to the pinned literal and matched 0 of 1702
# live lines, because cpa_safe had since appended route= and
# upstream_header_time= between auth_status= and the \s*$ anchor. The old check
# reported OK throughout. A doctor that greps its own source for a string it
# itself projected can never report this class of drift.
# Keep both one-shot temp files inside DIAGNOSTIC_DIR so the EXIT trap
# removes them even when a signal interrupts before the explicit rm.
FAIL2BAN_DOCTOR_PROBE="$(mktemp "$DIAGNOSTIC_DIR/fail2ban-probe.XXXXXX")"
cat >"$FAIL2BAN_DOCTOR_PROBE" <<'PROBE'
8.163.41.198 method=POST route=chat status=401 request_time=0.161 upstream_status=- upstream_time=- bytes=172 limit_req=PASSED limit_conn=PASSED retry_after=absent time=[09/Nov/2026:13:11:25 +0000] auth_status=401 upstream_header_time=-
8.163.41.198 method=GET route=models status=403 request_time=0.001 upstream_status=- upstream_time=- bytes=172 limit_req=PASSED limit_conn=PASSED retry_after=absent time=[09/Nov/2026:13:11:25 +0000] auth_status=403 upstream_header_time=-
PROBE
FAIL2BAN_MATCHED="$(fail2ban-regex "$FAIL2BAN_DOCTOR_PROBE" /etc/fail2ban/filter.d/cpa-gateway.conf 2>/dev/null \
  | sed -n 's/^Lines:.* \([0-9][0-9]*\) matched.*/\1/p' | head -n 1)"
rm -f "$FAIL2BAN_DOCTOR_PROBE"
echo "fail2ban-regex-probe-matched=${FAIL2BAN_MATCHED:-unreadable}"
if [ "${FAIL2BAN_MATCHED:-0}" = "2" ]; then
  echo fail2ban-regex-behaviour=OK
else
  # Zero matches means the jail is inert: credential stuffing is never banned.
  # Do not downgrade this to a warning -- the whole point of the jail is that
  # this match cannot rot.
  mark_fail fail2ban-regex-behaviour
fi
if grep -Fq 'backend = polling' /etc/fail2ban/jail.d/cpa-gateway.conf &&
   grep -Fq 'logpath = /var/log/nginx/cpa_gateway.access.log tail' /etc/fail2ban/jail.d/cpa-gateway.conf; then
  echo fail2ban-contract=OK
else
  mark_fail fail2ban-contract
fi
# The jail must keep loopback out of its own ban list. nginx reaches CPA over
# 127.0.0.1:8317, so banning 127.0.0.1 for the 401s that this doctor itself
# generates on the public route would cut the gateway off from its upstream and
# take the whole service down. The thresholds are asserted too: they are the
# documented contract in the incident-response runbook, and a silent drift here
# changes both the self-ban window and the brute-force tolerance.
if grep -Fq 'ignoreip = 127.0.0.1/8 ::1' /etc/fail2ban/jail.d/cpa-gateway.conf &&
   grep -Fq 'maxretry = 20' /etc/fail2ban/jail.d/cpa-gateway.conf &&
   grep -Fq 'findtime = 600' /etc/fail2ban/jail.d/cpa-gateway.conf &&
   grep -Fq 'bantime = 3600' /etc/fail2ban/jail.d/cpa-gateway.conf &&
   grep -Fq 'bantime.increment = true' /etc/fail2ban/jail.d/cpa-gateway.conf &&
   grep -Fq 'bantime.factor = 2' /etc/fail2ban/jail.d/cpa-gateway.conf &&
   grep -Fq 'bantime.maxtime = 604800' /etc/fail2ban/jail.d/cpa-gateway.conf; then
  echo fail2ban-ban-scope=loopback_exempt_incremental
else
  mark_fail fail2ban-ban-scope
fi
# 20 = the sum of the three admission lanes' held-connection budgets:
# OAuth (2+4=6), GLM (3+4=7), and DeepSeek (3+4=7). The earlier values 6 and
# 12 were both reached by four concurrent desktop sessions because each session
# also opens auxiliary response/model connections; nginx answered 429 before
# admission ever saw the request. Raised 2026-10-02 after a second rejection
# at exactly 12 active connections; see
# docs/change-evidence/20261002-bwg-gateway-connection-budget.md.
if grep -Fq 'limit_conn cpa_cc 20;' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo gateway-per-ip-concurrency=20
else
  mark_fail gateway-per-ip-concurrency
fi
# The request limiter directive itself, not just its zone declaration or the
# log-format variable, must survive on the deployed file: a dropped
# `limit_req` silently removes per-IP rate limiting while every log field
# still reports the (never-triggered) status variable.
if grep -Fq 'limit_req zone=cpa_rl burst=10;' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo gateway-per-ip-rate-limit=OK
else
  mark_fail gateway-per-ip-rate-limit
fi
# Local throttling must answer 429, not nginx's default 503: a 503 makes a
# self-inflicted limit indistinguishable from upstream overload and gives
# clients no back-off signal. Set 2026-09-09; asserted here since 2026-09-26.
if grep -Fq 'limit_req_status 429;' /etc/nginx/conf.d/cpa-gateway.conf &&
   grep -Fq 'limit_conn_status 429;' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo gateway-throttle-status=429
else
  mark_fail gateway-throttle-status
fi
# The 2026-09-30 443-fallback lane (00-cpa-443-http.conf + subscribe.conf on
# port 33387) is the entry path the ChatGPT desktop actually takes:
# fq.sciman.top:443 -> xray dokodemo-door -> VLESS REALITY -> target
# fq.sciman.top:33387 -> that server block. Its local limiters must stay
# equivalent to the canonical lane on the properties that were found drifted:
# the per-IP connection budget (a stale 6 let a single caller hold the whole
# desktop lane), the 429 rejection status (nginx's default 503 makes a
# self-inflicted rejection look like upstream overload and carries no back-off
# signal), and the request-body/SSE transport shape (a body above the buffer
# is written to a temporary file, and a missing proxy_buffering off or a
# default 60s read timeout truncates or stalls a stream). Every value is
# compared against the canonical lane's own directive instead of a pinned
# literal so the two cannot drift apart again. Lane presence is signalled by
# the private log_format marker; when the lane is absent the canonical
# expectations elsewhere stay at 1 and this block reports ABSENT, so no new
# fail-closed requirement is introduced for an unprojected state.
LANE443_CONF=/etc/nginx/conf.d/00-cpa-443-http.conf
LANE443_SERVER=/etc/nginx/conf.d/subscribe.conf
if [ -f "$LANE443_CONF" ] && grep -Fq 'log_format cpa_safe443' "$LANE443_CONF"; then
  canonical_conn_budget=$(grep -oE 'limit_conn cpa_cc [0-9]+;' /etc/nginx/conf.d/cpa-gateway.conf | head -n 1 | awk '{print $3}' | tr -d ';')
  lane443_conn_budget=$(grep -oE 'limit_conn cpa_cc443 [0-9]+;' "$LANE443_SERVER" 2>/dev/null | head -n 1 | awk '{print $3}' | tr -d ';')
  canonical_body_buffer=$(grep -oE 'client_body_buffer_size [0-9]+[a-z]?;' /etc/nginx/conf.d/cpa-gateway.conf | head -n 1 | awk '{print $2}' | tr -d ';')
  lane443_body_buffer=$(grep -oE 'client_body_buffer_size [0-9]+[a-z]?;' "$LANE443_SERVER" 2>/dev/null | head -n 1 | awk '{print $2}' | tr -d ';')
  if [ -n "$canonical_conn_budget" ] && [ "$lane443_conn_budget" = "$canonical_conn_budget" ] &&
     [ -n "$canonical_body_buffer" ] && [ "$lane443_body_buffer" = "$canonical_body_buffer" ] &&
     grep -Fq 'limit_req zone=cpa_rl443 burst=10;' "$LANE443_SERVER" &&
     grep -Fq 'limit_req_status 429;' "$LANE443_SERVER" &&
     grep -Fq 'limit_conn_status 429;' "$LANE443_SERVER" &&
     grep -Fq 'add_header Retry-After $cpa_throttle_retry_after443 always;' "$LANE443_SERVER" &&
     grep -Fq 'proxy_buffering off;' "$LANE443_SERVER" &&
     grep -Fq 'proxy_read_timeout 300s;' "$LANE443_SERVER" &&
     grep -Fq 'proxy_send_timeout 300s;' "$LANE443_SERVER" &&
     grep -Fq 'limit_req_zone $binary_remote_addr zone=cpa_rl443:1m rate=10r/s;' "$LANE443_CONF" &&
     grep -Fq 'limit_conn_zone $binary_remote_addr zone=cpa_cc443:1m;' "$LANE443_CONF"; then
    echo "gateway-443-lane=OK conn-budget=$lane443_conn_budget body-buffer=$lane443_body_buffer"
  else
    mark_fail gateway-443-lane
    echo "gateway_443_conn_budget=canonical:${canonical_conn_budget:-absent} lane:${lane443_conn_budget:-absent}"
    echo "gateway_443_body_buffer=canonical:${canonical_body_buffer:-absent} lane:${lane443_body_buffer:-absent}"
  fi
  # Same route contract as the canonical lane, probed over the desktop entry
  # itself: the capability prefix is the only way in, a bare /v1 path must not
  # reach CPA, and the auth_request must still gate the valid prefix. Probes go
  # to 127.0.0.1 so they land in the fail2ban ignoreip set and consume no
  # upstream quota (no key, and the 401 comes from the auth subrequest).
  lane443_prefix=$(grep -oE '/[0-9a-f]{16}/v1/' "$LANE443_SERVER" | head -n 1 | cut -d/ -f2)
  lane443_server=$(awk '/^[[:space:]]*server_name[[:space:]]/{gsub(";", "", $2); print $2; exit}' "$LANE443_SERVER")
  if [ -n "$lane443_prefix" ] && [ -n "$lane443_server" ]; then
    lane443_base="https://$lane443_server:33387"
    if ! tls_verify_output="$(tls_curl_args "$lane443_server" 33387 2>"$DIAGNOSTIC_DIR/tls-443.err")"; then
      mark_fail gateway-443-lane-route-tls
      tail -n 1 "$DIAGNOSTIC_DIR/tls-443.err" 2>/dev/null || true
      tls_verify_failed=1
    else
      tls_verify_failed=0
      mapfile -t lane443_curl_args <<<"$tls_verify_output"
      if [ "${#lane443_curl_args[@]}" -ne 2 ] || [ "${lane443_curl_args[0]}" != "--cacert" ]; then
        mark_fail gateway-443-lane-route-tls
        echo gateway-443-lane-route-tls=INVALID_ARGUMENTS
        tls_verify_failed=1
      fi
    fi
    if [ "$tls_verify_failed" = 0 ]; then
      lane443_valid=$(curl --noproxy '*' -sS "${lane443_curl_args[@]}" --connect-timeout 3 --max-time 6 -o /dev/null -w '%{http_code}' --resolve "$lane443_server:33387:127.0.0.1" "$lane443_base/$lane443_prefix/v1/models" 2>/dev/null || echo 000)
      lane443_bare=$(curl --noproxy '*' -sS "${lane443_curl_args[@]}" --connect-timeout 3 --max-time 6 -o /dev/null -w '%{http_code}' --resolve "$lane443_server:33387:127.0.0.1" "$lane443_base/v1/models" 2>/dev/null || echo 000)
      lane443_wrong=$(curl --noproxy '*' -sS "${lane443_curl_args[@]}" --connect-timeout 3 --max-time 6 -o /dev/null -w '%{http_code}' --resolve "$lane443_server:33387:127.0.0.1" "$lane443_base/0000000000000000/v1/models" 2>/dev/null || echo 000)
    fi
    if [ "$lane443_valid" = "401" ] && [ "$lane443_bare" = "404" ] && [ "$lane443_wrong" = "404" ]; then
      echo gateway-443-lane-route=OK
    else
      mark_fail gateway-443-lane-route
      echo "gateway_443_route_status=valid:$lane443_valid bare:$lane443_bare wrong:$lane443_wrong"
    fi
  else
    mark_fail gateway-443-lane-route-unguessable
  fi
else
  echo gateway-443-lane=ABSENT
fi
if grep -Eq '^[[:space:]]*error-logs-max-files:[[:space:]]*5[[:space:]]*$' "$DIR/config.yaml"; then
  echo error-logs-max-files=5
else
  mark_fail error-logs-max-files
fi
if grep -Eq '^[[:space:]]*logs-max-total-size-mb:[[:space:]]*32[[:space:]]*$' "$DIR/config.yaml"; then
  echo logs-max-total-size-mb=32
else
  mark_fail logs-max-total-size-mb
fi
if grep -Fq 'client_body_buffer_size 2m;' /etc/nginx/conf.d/cpa-gateway.conf; then
  echo client-body-buffer=OK
else
  mark_fail client-body-buffer
fi
if test -f /etc/logrotate.d/nginx && grep -Fq '/var/log/nginx/*.log' /etc/logrotate.d/nginx; then
  echo nginx-logrotate=OK
else
  mark_fail nginx-logrotate
fi
if test -e /etc/logrotate.d/cpa-gateway; then
  mark_fail duplicate-cpa-logrotate
else
  echo duplicate-cpa-logrotate=ABSENT
fi
if ss -ltn | grep -Eq '127\.0\.0\.1:8317[[:space:]]'; then
  echo cpa-loopback=OK
else
  mark_fail cpa-loopback
fi
if ss -ltn | grep -Eq '127\.0\.0\.1:8318[[:space:]]'; then
  echo admission-loopback=OK
else
  mark_fail admission-loopback
fi
if ss -ltn | grep -Eq '0\.0\.0\.0:8443[[:space:]]'; then
  echo nginx-public-socket=OK
else
  mark_fail nginx-public-socket
fi
if ss -ltn | grep -Eq '\[::\]:8443[[:space:]]|:::8443[[:space:]]'; then
  mark_fail nginx-public-ipv6-socket
else
  echo nginx-public-ipv6-socket=ABSENT
fi
if ss -ltn | grep -Eq '\[::\]:8317[[:space:]]|:::8317[[:space:]]'; then
  mark_fail cpa-ipv6-socket
else
  echo cpa-ipv6-socket=ABSENT
fi
if ss -ltn | grep -Eq '\[::\]:8318[[:space:]]|:::8318[[:space:]]'; then
  mark_fail admission-ipv6-socket
else
  echo admission-ipv6-socket=ABSENT
fi
if systemctl is-enabled --quiet cpa-admission.service &&
   systemctl is-active --quiet cpa-admission.service; then
  echo admission-service=enabled-active
else
  mark_fail admission-service
fi
if systemctl is-active --quiet cpa-luna-admission.service 2>/dev/null ||
   systemctl is-enabled --quiet cpa-luna-admission.service 2>/dev/null ||
   [ -e /etc/systemd/system/cpa-luna-admission.service ] ||
   [ -e "$DIR/cpa-luna-admission.py" ] ||
   [ -e "$DIR/cpa-luna-admission.json" ]; then
  mark_fail legacy-admission-residue
else
  echo legacy-admission=absent
fi
# zcode-start-plan is the only lane whose upstream is a host sidecar
# (zcode-proxy on the Docker bridge gateway). The admission table below
# checks the lane limits, but nothing else on this surface observes the
# sidecar itself: on 2026-11-26T15:09Z its only natural request failed
# (502 after 8 s) while every gate stayed green. The sidecar must be a
# running enabled unit bound to the bridge gateway only.
if [ -f /etc/cliproxyapi-aliyun-cn.env ]; then
  echo zcode-sidecar-service=delegated-to-aliyun
  echo zcode-sidecar-listener=delegated-to-aliyun
else
  if systemctl is-enabled --quiet zcode-start-plan.service &&
     systemctl is-active --quiet zcode-start-plan.service; then
    echo zcode-sidecar-service=enabled-active
  else
    mark_fail zcode-sidecar-service
  fi
  if ss -ltnp 2>/dev/null | grep -E '(^|[[:space:]])172\.17\.0\.1:18082[[:space:]]' |
     grep -Fq 'zcode-proxy'; then
    echo zcode-sidecar-listener=OK
  else
    mark_fail zcode-sidecar-listener
  fi
fi
if ss -ltn | grep -Eq '(0\.0\.0\.0|\[::\]|\*:)[[:space:]]*:?18082[[:space:]]'; then
  mark_fail zcode-sidecar-public-socket
else
  echo zcode-sidecar-public-socket=ABSENT
fi
zcode_cred_age_days="$(
  python3 -c '
import os, sys, time
try:
    print(int((time.time() - os.stat(sys.argv[1]).st_mtime) // 86400))
except OSError:
    print("unknown")
' /opt/zcode-start-plan/auth/.zcode-proxy/credentials.json 2>/dev/null
)"
echo "zcode-sidecar-credential-age-days=$zcode_cred_age_days observation_only"
if curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:8318/healthz |
   python3 -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    raise SystemExit(1)
if data.get("status") != "ok":
    raise SystemExit(1)
if data.get("traffic_guard") != "/run/cpa-admission/requests.lock":
    raise SystemExit(1)
if data.get("retry_after_max_seconds") != 86400:
    raise SystemExit(1)
lanes = data.get("lanes")
if not isinstance(lanes, dict):
    raise SystemExit(1)
expected = {
    "chatgpt-oauth": [
        "gpt-6-luna",
        "gpt-6.1-sol",
        "gpt-6.1-terra",
        "gpt-6.2-sol",
        "gpt-6.3-astra",
    ],
    "zhipu-coding-plan": ["glm-5.3-flash"],
    "zcode-start-plan": [
    ],
    "antigravity-oauth": [
    ],
    "workbuddy-oauth": [
        "deepseek-v4.1-flash-wb",
        "glm-5.3-flash-wb",
        "kimi-k3.2-flash-wb",
        "minimax-m3.1-flash-wb",
    ],
    "traework-oauth": [
        "deepseek-v4.1-flash-trae",
        "glm-5.3-flash-trae",
        "kimi-k3.2-flash-trae",
        "minimax-m3.1-flash-trae",
    ],
}

expected_max_inflight = {
    "chatgpt-oauth": 2,
    "zhipu-coding-plan": 3,
    "zcode-start-plan": 1,
    "antigravity-oauth": 2,
    "workbuddy-oauth": 1,
    "traework-oauth": 1,
}
expected_rpm = {
    "chatgpt-oauth": 24,
    "zhipu-coding-plan": 30,
    "zcode-start-plan": 20,
    "antigravity-oauth": 12,
    "workbuddy-oauth": 10,
    "traework-oauth": 10,
}
if set(lanes) != set(expected):
    raise SystemExit(1)
for name, models in expected.items():
    state = lanes.get(name)
    if (
        not isinstance(state, dict)
        or state.get("models") != models
        or state.get("max_inflight") != expected_max_inflight[name]
        or state.get("max_pending") != 4
        or state.get("queue_timeout_seconds") != 120
        or state.get("requests_per_minute") != expected_rpm[name]
    ):
        raise SystemExit(1)
    # The deployed generation must expose the per-model breaker. A snapshot
    # without it is an admission build that parks the whole lane when the
    # upstream names one capped model, so the siblings of that model on the
    # same credential are refused too (measured 2026-10-10).
    snapshot = state.get("state")
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("cooldown_scope") not in {"lane", "model", "none"}
        or not isinstance(snapshot.get("model_cooldowns"), dict)
    ):
        raise SystemExit(1)
    if name in {"antigravity-oauth", "workbuddy-oauth", "traework-oauth"} and (
        snapshot.get("strict_backoff") is not True
        or snapshot.get("state_persisted") is not True
        or snapshot.get("state_write_failed") is not False
    ):
        raise SystemExit(1)
    if name in {"chatgpt-oauth", "zcode-start-plan"} and (
        snapshot.get("state_persisted") is not True
        or snapshot.get("state_write_failed") is not False
    ):
        raise SystemExit(1)
    if name in {
        "antigravity-oauth",
        "workbuddy-oauth",
        "traework-oauth",
        "chatgpt-oauth",
        "zcode-start-plan",
    }:
        # Report the running breaker, not the write-ahead disk marker which
        # legitimately says unverified_request while a request is in flight.
        reason = snapshot.get("hold_reason")
        known_reasons = {
            "authentication_required", "account_restricted",
            "retry_window_review_required", "unverified_request",
            "state_write_failed",
        }
        safe_reason = reason if reason in known_reasons else "unknown"
        posture = "OPERATOR_REVIEW_REQUIRED" if reason else (
            "WAIT_UPSTREAM_WINDOW"
            if snapshot.get("cooldown_active") or snapshot.get("model_cooldowns")
            else "OPEN"
        )
        safe_reason = safe_reason if reason else "none"
        print(f"oauth_lane={name} posture={posture} hold_reason={safe_reason}")
'; then
  echo admission-health=OK
else
  mark_fail admission-health
fi
if python3 - <<'PY'
import grp, pathlib, pwd
p = pathlib.Path('/var/lib/cpa-admission/antigravity-risk.json')
uid = pwd.getpwnam('nobody').pw_uid
gid = grp.getgrnam('nogroup').gr_gid
assert not p.is_symlink() and p.is_file()
assert p.stat().st_uid == uid and p.stat().st_gid == gid and p.stat().st_mode & 0o777 == 0o600
assert p.parent.stat().st_uid == uid and p.parent.stat().st_gid == gid and p.parent.stat().st_mode & 0o777 == 0o700
PY
then
  echo antigravity-risk-state-permissions=OK
else
  mark_fail antigravity-risk-state-permissions
fi
if python3 - <<'PY'
import grp, pathlib, pwd
p = pathlib.Path('/var/lib/cpa-admission/claude-risk.json')
uid = pwd.getpwnam('nobody').pw_uid
gid = grp.getgrnam('nogroup').gr_gid
assert not p.is_symlink()
# The claude-oauth lane retired 2026-10-20: the persisted risk file is dead
# residue, so absence is the healthy end state and only a present file is
# permission-checked.
if not p.is_file():
    print("claude-risk-state-permissions=ABSENT lane retired")
    raise SystemExit(0)
assert p.stat().st_uid == uid and p.stat().st_gid == gid and p.stat().st_mode & 0o777 == 0o600
assert p.parent.stat().st_uid == uid and p.parent.stat().st_gid == gid and p.parent.stat().st_mode & 0o777 == 0o700
PY
then
  echo claude-risk-state-permissions=OK
else
  mark_fail claude-risk-state-permissions
fi
if python3 - <<'PY'
import grp, pathlib, pwd
p = pathlib.Path('/var/lib/cpa-admission/chatgpt-risk.json')
uid = pwd.getpwnam('nobody').pw_uid
gid = grp.getgrnam('nogroup').gr_gid
assert not p.is_symlink() and p.is_file()
assert p.stat().st_uid == uid and p.stat().st_gid == gid and p.stat().st_mode & 0o777 == 0o600
assert p.parent.stat().st_uid == uid and p.parent.stat().st_gid == gid and p.parent.stat().st_mode & 0o777 == 0o700
PY
then
  echo chatgpt-risk-state-permissions=OK
else
  mark_fail chatgpt-risk-state-permissions
fi
if python3 - <<'PY'
import grp, pathlib, pwd
p = pathlib.Path('/var/lib/cpa-admission/workbuddy-risk.json')
uid = pwd.getpwnam('nobody').pw_uid
gid = grp.getgrnam('nogroup').gr_gid
assert not p.is_symlink() and p.is_file()
assert p.stat().st_uid == uid and p.stat().st_gid == gid and p.stat().st_mode & 0o777 == 0o600
assert p.parent.stat().st_uid == uid and p.parent.stat().st_gid == gid and p.parent.stat().st_mode & 0o777 == 0o700
PY
then
  echo workbuddy-risk-state-permissions=OK
else
  mark_fail workbuddy-risk-state-permissions
fi
if python3 - <<'PY'
import grp, pathlib, pwd
p = pathlib.Path('/var/lib/cpa-admission/zcode-start-plan-risk.json')
uid = pwd.getpwnam('nobody').pw_uid
gid = grp.getgrnam('nogroup').gr_gid
assert not p.is_symlink() and p.is_file()
assert p.stat().st_uid == uid and p.stat().st_gid == gid and p.stat().st_mode & 0o777 == 0o600
assert p.parent.stat().st_uid == uid and p.parent.stat().st_gid == gid and p.parent.stat().st_mode & 0o777 == 0o700
PY
then
  echo zcode-start-plan-risk-state-permissions=OK
else
  mark_fail zcode-start-plan-risk-state-permissions
fi
if python3 - <<'PY'
import grp, pathlib, pwd
p = pathlib.Path('/var/lib/cpa-admission/traework-risk.json')
uid = pwd.getpwnam('nobody').pw_uid
gid = grp.getgrnam('nogroup').gr_gid
assert not p.is_symlink() and p.is_file()
assert p.stat().st_uid == uid and p.stat().st_gid == gid and p.stat().st_mode & 0o777 == 0o600
assert p.parent.stat().st_uid == uid and p.parent.stat().st_gid == gid and p.parent.stat().st_mode & 0o777 == 0o700
PY
then
  echo traework-risk-state-permissions=OK
else
  mark_fail traework-risk-state-permissions
fi
if [ -e /var/lib/cpa-admission/workbuddy-intl-risk.json ] || [ -L /var/lib/cpa-admission/workbuddy-intl-risk.json ]; then
  mark_fail workbuddy-intl-risk-state-retired
else
  echo workbuddy-intl-risk-state=ABSENT
fi
MGMT_ALLOW=$(grep -E '^[[:space:]]*allow-remote:' "$DIR/config.yaml" | head -1 | sed 's/.*:[[:space:]]*//')
MGMT_KEY=$(grep -A3 '^management:' "$DIR/config.yaml" | grep 'secret-key:' | sed 's/.*secret-key:[[:space:]]*//;s/"//g')
# Two acceptable states: fully disabled, or keyed management behind the
# loopback-only 8317 binding (docker-proxy forwards non-loopback source IPs,
# so tunnel/panel access needs allow-remote=true with a strong key; the
# binding assertion below keeps it off the public network either way).
if [ "$MGMT_ALLOW" = "false" ]; then
  echo management-remote=DISABLED
elif [ "$MGMT_ALLOW" = "true" ] && [ "${#MGMT_KEY}" -ge 32 ]; then
  echo management-remote=LOOPBACK_KEYED
else
  mark_fail management-remote
fi
if grep -qi 'management' /etc/nginx/conf.d/cpa-gateway.conf; then
  mark_fail nginx-no-management-route
else
  echo nginx-no-management-route=OK
fi
if python3 - "$DIR/config.yaml" "$DIR/auth" <<'PY'
import json
import sys
from pathlib import Path
import yaml

def contains_enabled(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).replace('_', '-') == 'identity-confuse' and child is True:
                return True
            if contains_enabled(child):
                return True
    elif isinstance(value, list):
        return any(contains_enabled(child) for child in value)
    return False

config = yaml.safe_load(Path(sys.argv[1]).read_text(encoding='utf-8'))
if contains_enabled(config):
    raise SystemExit(1)
for path in Path(sys.argv[2]).glob('*.json'):
    if contains_enabled(json.loads(path.read_text(encoding='utf-8'))):
        raise SystemExit(1)
PY
then
  echo identity-confuse=ABSENT
else
  mark_fail identity-confuse
fi
if [ -f "$DIR/cpa_policy.py" ] && python3 "$DIR/cpa_policy.py" "$DIR/config.yaml"; then
  echo semantic-policy=OK
else
  mark_fail semantic-policy
fi
# Probe liveness (2026-11-08). cpa_policy is imported on demand only, so its
# runtime byte budget is no longer measurable from this doctor's own
# interpreter: doctor is a one-shot process that exits immediately. What *is*
# verifiable here is that the on-demand path still runs end to end - the
# bounded child validates and lints the very source the probe imports, and it
# is this command's exit code (not a hand-maintained rule string) that the
# probe owner must write down. A projected cpa_policy from before the on-demand
# rework has no `check` verb; that is history, not drift, so it reports
# SUPERSEDED instead of failing the gate.
if [ -f "$DIR/cpa_policy.py" ]; then
  POLICY_PROBE_OUTPUT=$(python3 "$DIR/cpa_policy.py" check "$DIR/cpa_policy.py" 2>&1)
  POLICY_PROBE_RC=$?
  if [ "$POLICY_PROBE_RC" = 0 ]; then
    echo "policy-probe=OK $(printf '%s\n' "$POLICY_PROBE_OUTPUT" | grep -oE 'peak_rss_bytes=[0-9]+' | tail -1)"
  elif [ "$POLICY_PROBE_RC" = 2 ] &&
       printf '%s\n' "$POLICY_PROBE_OUTPUT" | grep -Fq 'usage:'; then
    echo policy-probe=SUPERSEDED reason=projected_policy_has_no_check_verb
  else
    printf '%s\n' "$POLICY_PROBE_OUTPUT" | grep -E '^POLICY_(FAILED|PROBE_FAILED)' | head -3
    mark_fail policy-probe
  fi
fi
if python3 - "$DIR/auth" <<'PY'
import stat
import sys
from pathlib import Path

auth = Path(sys.argv[1])
if not auth.is_dir() or stat.S_IMODE(auth.stat().st_mode) != 0o700:
    raise SystemExit(1)
for path in auth.iterdir():
    if path.is_file() and path.suffix in {'.json', '.cds'}:
        if stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise SystemExit(1)
PY
then
  echo auth-permissions=OK
else
  mark_fail auth-permissions
fi
if python3 - "$DIR/config.yaml" <<'PY'
import stat
import sys
from pathlib import Path

# config.yaml carries every provider API key in cleartext, so owner-only is the
# invariant -Apply enforces. It was previously only printed by `stat` and never
# gated, letting a permission drift leak credentials while the doctor passed.
mode = stat.S_IMODE(Path(sys.argv[1]).stat().st_mode)
raise SystemExit(0 if mode & 0o077 == 0 else 1)
PY
then
  echo config-permissions=owner-only
else
  mark_fail config-permissions
fi
echo "==oauth-monitor=="
if python3 - "$DIR/auth" "$DIR/auth/logs" <<'PY'
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

auth_dir = Path(sys.argv[1])
logs_dir = Path(sys.argv[2])
now = dt.datetime.now(dt.timezone.utc)
expiry_keys = {
    "expired",
    "expires",
    "expiry",
    "expires_at",
    "expiresat",
    "access_token_expires",
    "access_token_expires_at",
}
refresh_keys = {
    "last_refresh",
    "last_refresh_at",
    "last_refreshed",
    "refreshed_at",
}


def parse_time(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            seconds = value / 1000 if value > 10_000_000_000 else value
            return dt.datetime.fromtimestamp(seconds, dt.timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)


def values_for_keys(value, wanted):
    found = []
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).lower().replace("-", "_")
            if normalized in wanted:
                found.append(child)
            found.extend(values_for_keys(child, wanted))
    elif isinstance(value, list):
        for child in value:
            found.extend(values_for_keys(child, wanted))
    return found


def refresh_time_for_record(provider_name, record):
    refresh = next(
        (
            parsed
            for value in values_for_keys(record, refresh_keys)
            if (parsed := parse_time(value))
        ),
        None,
    )
    if refresh is None and provider_name == "antigravity":
        # Antigravity auth files persist top-level `timestamp` (Unix ms) on
        # token refresh instead of `last_refresh` (antigravity_executor_auth.go).
        # Restrict fallback to the top-level field so nested payloads never
        # shadow refresh visibility.
        refresh = parse_time(record.get("timestamp"))
    return refresh


active = []
active_providers = set()
provider_records = {"claude": [], "antigravity": []}
provider_file_labels = {"claude": [], "antigravity": []}
for path in sorted(auth_dir.glob("*.json")):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        continue
    if not isinstance(data, dict):
        continue
    provider = str(data.get("type", "")).lower()
    if data.get("disabled") is not True:
        active_providers.add(provider)
    if provider in provider_records and data.get("disabled") is not True:
        provider_records[provider].append(data)
        provider_file_labels[provider].append(
            hashlib.sha256(path.name.encode()).hexdigest()[:8]
        )
    keys = {str(key).lower() for key in data}
    if (
        str(data.get("type", "")).lower() == "codex"
        and data.get("disabled") is not True
        and {"access_token", "refresh_token"} & keys
    ):
        active.append(data)

# Only provider-labelled refresh diagnostics establish ownership. Error text
# may contain identifiers, so emit counts and never raw lines or auth IDs.
provider_refresh_signals = {name: 0 for name in ("codex", "claude", "antigravity")}
unattributed_container_signals = 0
container_coverage = "unavailable"
try:
    completed = subprocess.run(
        ["docker", "logs", "--since", "168h", "--tail", "20000", "cli-proxy-api"],
        capture_output=True, text=True, timeout=10, check=False,
    )
    if completed.returncode == 0:
        container_coverage = "retained_container_tail_only_incomplete"
        for line in (completed.stdout + "\n" + completed.stderr).splitlines():
            labelled = re.search(
                r"credential refresh (?:before fallback )?failed for (codex|claude|antigravity) \(",
                line, re.IGNORECASE,
            )
            if labelled:
                provider_refresh_signals[labelled[1].lower()] += 1
            elif re.search(r"credential refresh failed|invalid_grant|refresh_token_reused", line, re.IGNORECASE):
                unattributed_container_signals += 1
except (OSError, subprocess.TimeoutExpired):
    pass
print(f"oauth_refresh_unattributed_container_signals_7d={unattributed_container_signals}")
print(f"oauth_refresh_container_coverage={container_coverage}")

# Short-lived access-token expiry is a refresh requirement, not a ban verdict.
# Do not infer provider acceptance or attribute generic log errors to an account.
for provider, records in provider_records.items():
    prefix = f"oauth_{provider}"
    print(f"{prefix}_files={len(records)}")
    print(f"{prefix}_refresh_failure_coverage=provider_labelled_container_only; dumps_unattributed")
    print(f"{prefix}_refresh_failures_7d={provider_refresh_signals[provider]}")
    if not records:
        status = "ABSENT_OPTIONAL"
    elif len(records) != 1:
        # Multi-credential lanes (antigravity since 2026-10-29) keep per-file
        # refresh visibility: a hot spare that silently stops refreshing must
        # be attributable before failover needs it. Labels hash the auth file
        # name so account emails never reach the doctor output.
        refresh_epoch_seconds = []
        for label, record in zip(provider_file_labels[provider], records):
            expiry = next(
                (parsed for value in values_for_keys(record, expiry_keys)
                 if (parsed := parse_time(value))), None,
            )
            refresh = refresh_time_for_record(provider, record)
            if refresh is not None:
                refresh_epoch_seconds.append(refresh.timestamp())
            known = "true" if expiry else "false"
            print(f"{prefix}_credential_{label}_expiry_known={known}")
            age = (
                f"{max(0.0, (now - refresh).total_seconds() / 3600):.1f}"
                if refresh else "unknown"
            )
            print(f"{prefix}_credential_{label}_refresh_age_hours={age}")
            cred = (
                "EXPIRY_UNKNOWN" if expiry is None
                else "EXPIRED_REFRESH_REQUIRED" if expiry <= now
                else "METADATA_OK"
            )
            print(f"{prefix}_credential_{label}_status={cred}")
        refresh_epoch_seconds.sort()
        cluster_max_10s = 0
        left = 0
        for right, ts_val in enumerate(refresh_epoch_seconds):
            while ts_val - refresh_epoch_seconds[left] > 10.0:
                left += 1
            cluster_max_10s = max(cluster_max_10s, right - left + 1)
        print(f"{prefix}_refresh_cluster_max_10s={cluster_max_10s}")
        status = "WARN_MULTIPLE_ACTIVE_FILES"
    else:
        record = records[0]
        expiry = next(
            (parsed for value in values_for_keys(record, expiry_keys)
             if (parsed := parse_time(value))), None,
        )
        refresh = refresh_time_for_record(provider, record)
        print(f"{prefix}_expiry_known={'true' if expiry else 'false'}")
        print(f"{prefix}_refresh_age_hours=" + (
            f"{max(0.0, (now - refresh).total_seconds() / 3600):.1f}"
            if refresh else "unknown"
        ))
        status = (
            "WARN_EXPIRY_UNKNOWN" if expiry is None
            else "WARN_ACCESS_TOKEN_EXPIRED_REFRESH_REQUIRED" if expiry <= now
            else "METADATA_OK_NOT_PROVIDER_ACCEPTANCE"
        )
        if provider_refresh_signals[provider]:
            status = "WARN_REFRESH_SIGNAL_REVIEW_REQUIRED"
    print(f"{prefix}_monitor={status}")

print(f"oauth_codex_files={len(active)}")
print("oauth_monitor_scope=codex_only; other_providers_have_separate_status")
if not active:
    print("oauth_codex=absent")
    print("oauth_refresh_dump_coverage=not_scanned_without_codex")
    print("oauth_monitor=ABSENT_OPTIONAL")
    raise SystemExit(0)
if len(active) != 1:
    print("oauth_codex=ambiguous")
    print("oauth_monitor=FAIL_MULTIPLE_ACTIVE_FILES")
    raise SystemExit(1)

record = active[0]
expiry = next(
    (parsed for value in values_for_keys(record, expiry_keys) if (parsed := parse_time(value))),
    None,
)
explicit_expired = next(
    (value for value in values_for_keys(record, {"expired"}) if isinstance(value, bool)),
    None,
)
if expiry is not None:
    expired = expiry <= now
    days_left = int((expiry - now).total_seconds() // 86400)
    print(f"oauth_expired={'true' if expired else 'false'}")
    print(f"oauth_days_left={days_left}")
    print(f"oauth_hours_left={(expiry - now).total_seconds() / 3600:.1f}")
    print("oauth_refresh_policy=lead24h_grace2h")
else:
    expired = explicit_expired
    print(
        "oauth_expired="
        + ("true" if expired is True else "false" if expired is False else "unknown")
    )
    print("oauth_days_left=unknown")

refresh = next(
    (parsed for value in values_for_keys(record, refresh_keys) if (parsed := parse_time(value))),
    None,
)
if refresh is None:
    print("oauth_refresh_age_hours=unknown")
else:
    age_hours = max(0.0, (now - refresh).total_seconds() / 3600)
    print(f"oauth_refresh_age_hours={age_hours:.1f}")

# Request bodies are untrusted client text: a failed request whose prompt
# merely mentions oauth failure keywords must never count as a credential
# failure (2026-09-21 false positive). Only response-side dump sections
# (API ERROR RESPONSE / API RESPONSE / RESPONSE) carry upstream error
# evidence; one matching file is one event, never one per regex hit.
refresh_signal_re = re.compile(
    r"invalid_grant|refresh_token_reused|refresh[_ ]token[^\n]{0,80}expired|oauth[^\n]{0,80}\b401\b",
    re.IGNORECASE,
)
error_section_markers = {
    "=== api error response ===",
    "=== api response ===",
    "=== response ===",
}


def dump_error_evidence(path):
    # Split a CLIProxyAPI error dump into (timestamp, error-section text).
    # REQUEST INFO/HEADERS/REQUEST BODY/API REQUEST sections are dropped:
    # headers are masked by CPA, but request bodies are plaintext client
    # payloads and the single source of the 2026-09-21 contamination.
    timestamp = None
    error_lines = []
    in_error_section = False
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return None, ""
    for line in text.splitlines():
        marker = line.strip().lower()
        if marker.startswith("=== ") and marker.endswith(" ==="):
            in_error_section = marker in error_section_markers
            continue
        if in_error_section:
            error_lines.append(line)
        elif timestamp is None and line.startswith("Timestamp:"):
            timestamp = line.split(":", 1)[1].strip()
    return timestamp, "\n".join(error_lines)


def parse_dump_time(value, fallback_ts):
    # Dump timestamps carry nanosecond fractions that fromisoformat rejects.
    if value:
        trimmed = re.sub(r"(\.\d{6})\d+", r"\1", value).replace("Z", "+00:00")
        try:
            parsed = dt.datetime.fromisoformat(trimmed)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            pass
    return dt.datetime.fromtimestamp(fallback_ts, dt.timezone.utc)


dump_signals = 0
unattributed_dump_signals = 0
newest_signal_time = None
cutoff = now.timestamp() - 7 * 86400
for path in logs_dir.glob("error-*.log"):
    try:
        stat = path.stat()
    except OSError:
        continue
    if stat.st_mtime < cutoff or stat.st_size > 20_000_000:
        continue
    timestamp, error_text = dump_error_evidence(path)
    if not error_text or not refresh_signal_re.search(error_text):
        continue
    # Dumps have no trustworthy credential/provider ownership field. With
    # mixed OAuth credentials do not blame Codex for another provider error.
    if active_providers != {"codex"}:
        unattributed_dump_signals += 1
        continue
    dump_signals += 1
    event_time = parse_dump_time(timestamp, stat.st_mtime)
    if newest_signal_time is None or event_time > newest_signal_time:
        newest_signal_time = event_time

container_signals = provider_refresh_signals["codex"]
if active_providers == {"codex"}:
    container_signals += unattributed_container_signals
print(f"oauth_refresh_unattributed_dump_signals_7d={unattributed_dump_signals}")

signals = dump_signals + container_signals
# A successful refresh after the newest retained signal means the failure
# was transient and already recovered: report it, but do not keep blocking
# until the dump ages out of the bounded retention window.
resolved = (
    signals > 0
    and container_signals == 0
    and refresh is not None
    and newest_signal_time is not None
    and refresh > newest_signal_time
)
print(f"oauth_refresh_failures_7d={signals}")
if resolved:
    print("oauth_refresh_signals_resolved=true")
print("oauth_refresh_coverage=retained_error_dumps_and_container_log_only; incomplete_bounded_sample")
if signals and not resolved:
    print("oauth_monitor=FAIL_REFRESH_SIGNAL")
    raise SystemExit(1)
if expired is True:
    print("oauth_monitor=FAIL_EXPIRED")
    raise SystemExit(1)
if expiry is None:
    print("oauth_monitor=FAIL_EXPIRY_UNKNOWN")
    raise SystemExit(1)
hours_left = (expiry - now).total_seconds() / 3600
# CLIProxyAPI refreshes codex OAuth at expiry-24h (sdk/auth RefreshLead). Its
# expiry-aware scheduler bounds timer waits to 30s and uses a 5m failure
# backoff. Grade on exact remaining hours, not floored days: integer-day
# thresholds still block up to ~24h before the refresh point. Blocking starts
# only after the refresh window is entered AND a 2h scheduling grace has
# passed without the expiry rolling; 72h out is a non-blocking renewal notice.
if hours_left <= 22:
    print("oauth_monitor=ACTION_REQUIRED_REENROLL_OR_VERIFY_REFRESH")
    raise SystemExit(1)
if hours_left <= 72:
    print("oauth_monitor=WARN_RENEWAL_WINDOW")
else:
    print("oauth_monitor=OK")
PY
then
  :
else
  mark_fail oauth-monitor
fi
echo "==oauth-quarantine=="
if python3 - "$DIR" <<'PY'
import json
import sys
from pathlib import Path

import yaml

root = Path(sys.argv[1])
marker_path = root / "oauth-quarantine.json"
try:
    config = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
except Exception as exc:
    print("oauth_quarantine=UNAVAILABLE exc=" + type(exc).__name__)
    raise SystemExit(0)
oauth_block = config.get("oauth") if isinstance(config, dict) else None
exclusions = oauth_block.get("excluded-models") if isinstance(oauth_block, dict) else None
codex = exclusions.get("codex", []) if isinstance(exclusions, dict) else []
patterns = {
    pattern.strip().lower()
    for pattern in codex
    if isinstance(pattern, str) and pattern.strip()
}
try:
    manifest = json.loads(
        (root / "cpa_provider_routes.json").read_text(encoding="utf-8")
    )
    oauth_aliases = sorted(
        {
            model["alias"].lower()
            for route in manifest.get("oauth_routes", [])
            if isinstance(route, dict)
            and route.get("name") == "chatgpt-plus-oauth"
            for model in route.get("models", [])
            if isinstance(model, dict) and isinstance(model.get("alias"), str)
        }
    )
except Exception:
    oauth_aliases = []
blocked = sorted(alias for alias in oauth_aliases if alias in patterns)
if not marker_path.exists():
    # A blocked OAuth route without the operator marker is an unreviewed lane
    # change; the semantic policy also fails closed on it, and the doctor must
    # not read the state as a clean "no quarantine" contract.
    if blocked:
        print("oauth_quarantine=UNMARKED_OAUTH_BLOCK blocked=" + ",".join(blocked))
        raise SystemExit(1)
    print("oauth_quarantine=none")
    raise SystemExit(0)
try:
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
except Exception as exc:
    print("oauth_quarantine=INVALID_MARKER exc=" + type(exc).__name__)
    raise SystemExit(1)
if (
    not isinstance(marker, dict)
    or marker.get("version") != 1
    or marker.get("state") != "quarantined"
):
    print("oauth_quarantine=INVALID_MARKER")
    raise SystemExit(1)
aliases_value = marker.get("aliases")
declared = []
if isinstance(aliases_value, list):
    declared = sorted(
        {
            alias.strip().lower()
            for alias in aliases_value
            if isinstance(alias, str) and alias.strip()
        }
    )
if not declared or not set(declared) <= set(oauth_aliases):
    print("oauth_quarantine=INVALID_MARKER")
    raise SystemExit(1)
print("oauth_quarantine=active aliases=" + ",".join(declared))
print("oauth_quarantine_since=" + str(marker.get("since", "unknown")))
print("oauth_quarantine_reason=" + str(marker.get("reason", "unknown")))
if declared != blocked:
    print(
        "oauth_quarantine=INCONSISTENT declared="
        + ",".join(declared)
        + " blocked="
        + ",".join(blocked)
    )
    raise SystemExit(1)
print(
    "oauth_quarantine_note=credential_retained; background_refresh_continues; "
    "not_a_reset_mechanism"
)
raise SystemExit(0)
PY
then
  :
else
  mark_fail oauth-quarantine
fi
echo "==antigravity-lane=="
# The Antigravity (Google AI Pro) shared lane must stay pinned to the aliases
# declared in its route: the deployed provider-level exclusion list has to
# match the manifest exactly and must never block a declared alias. Drift here
# means the lane silently widened (missing exclusion) or narrowed to nothing
# (blocked alias).
python3 - "$DIR/config.yaml" "$DIR/cpa_provider_routes.json" <<'PY'
import json
import sys
from pathlib import Path

import yaml

root = Path(sys.argv[1]).parent
try:
    config = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
    manifest = json.loads(open(sys.argv[2], encoding="utf-8").read())
except Exception as exc:
    print("antigravity_lane=UNAVAILABLE exc=" + type(exc).__name__)
    raise SystemExit(1)
oauth_block = config.get("oauth") if isinstance(config, dict) else None
exclusions = (
    oauth_block.get("excluded-models") if isinstance(oauth_block, dict) else None
)
entries = exclusions.get("antigravity") if isinstance(exclusions, dict) else None
if entries is None:
    entries = []
if not isinstance(entries, list) or not all(
    isinstance(pattern, str) and pattern.strip() for pattern in entries
):
    print("antigravity_lane=INVALID_TYPE")
    raise SystemExit(1)
actual = {
    pattern.strip().lower()
    for pattern in entries
    if isinstance(pattern, str) and pattern.strip()
}
route = next(
    (
        item
        for item in manifest.get("oauth_routes", [])
        if isinstance(item, dict) and item.get("name") == "antigravity-oauth"
    ),
    None,
)
allowed = {
    model["alias"].strip().lower()
    for model in (route or {}).get("models", [])
    if isinstance(model, dict) and isinstance(model.get("alias"), str)
}
expected = {
    pattern.strip().lower()
    for pattern in manifest.get("antigravity_oauth_exclusions", [])
    if isinstance(pattern, str) and pattern.strip()
}
sys.path.insert(0, str(root))
from cpa_policy import load_quarantine_aliases

quarantined, quarantine_issues = load_quarantine_aliases(provider="antigravity")
if quarantine_issues:
    print("antigravity_lane=INVALID_QUARANTINE_MARKER")
    raise SystemExit(1)
expected.update(quarantined)
if actual != expected:
    print(
        "antigravity_lane=EXCLUSION_DRIFT"
        + " want=" + (",".join(sorted(expected)) or "none")
        + " got=" + (",".join(sorted(actual)) or "none")
    )
    raise SystemExit(1)
if not allowed:
    print(
        "antigravity_lane=CLOSED"
        + " allowed=none"
        + " excluded=" + (",".join(sorted(actual)) or "none")
    )
    raise SystemExit(0)
if actual & (allowed - quarantined):
    print("antigravity_lane=BLOCKED_DECLARED_ALIAS aliases=" + ",".join(sorted(actual & allowed)))
    raise SystemExit(1)
print(
    "antigravity_lane=" + ("QUARANTINED" if quarantined else "OK")
    + " allowed=" + (",".join(sorted(allowed - quarantined)) or "none")
    + " excluded=" + (",".join(sorted(actual)) or "none")
)
raise SystemExit(0)
PY
ANTIGRAVITY_LANE_STATUS=$?
if [ "$ANTIGRAVITY_LANE_STATUS" -eq 0 ]; then
  :
else
  mark_fail antigravity-lane
fi
unset ANTIGRAVITY_LANE_STATUS
echo "==claude-lane=="
# The claude-oauth lane retired 2026-10-20 (account suspended by Anthropic,
# credential removed by the operator). The route must stay out of the
# manifest: a resurrection without a reviewed re-attach transaction fails
# here instead of silently re-advertising the models.
python3 - "$DIR/cpa_provider_routes.json" <<'PY'
import json
import sys

manifest = json.loads(open(sys.argv[1], encoding="utf-8").read())
route = next(
    (
        item
        for item in manifest.get("oauth_routes", [])
        if isinstance(item, dict) and item.get("name") == "claude-oauth"
    ),
    None,
)
if route is not None:
    print("claude_lane=RESURRECTED route must be removed or re-attached via a reviewed transaction")
    raise SystemExit(1)
print("claude_lane=RETIRED no_oauth_route")
raise SystemExit(0)
PY
CLAUDE_LANE_STATUS=$?
if [ "$CLAUDE_LANE_STATUS" -eq 0 ]; then
  :
else
  mark_fail claude-lane
fi
unset CLAUDE_LANE_STATUS
PORT_JSON=$(docker inspect --format '{{json .HostConfig.PortBindings}}' cli-proxy-api 2>/dev/null || true)
if [ -n "$PORT_JSON" ] && python3 - "$PORT_JSON" <<'PY'
import json
import sys

try:
    bindings = json.loads(sys.argv[1])
except (IndexError, json.JSONDecodeError):
    raise SystemExit(1)
expected = {"8317/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8317"}]}
if bindings != expected:
    raise SystemExit(1)
PY
then
  echo cpa-port-binding=exact-loopback-only
else
  mark_fail cpa-port-binding
fi
echo "==nginx-merged-contract=="
NGINX_DUMP=$(mktemp "$DIAGNOSTIC_DIR/nginx-dump.XXXXXX")
if nginx -T >"$NGINX_DUMP" 2>&1; then
  echo merged-config=OK
  # The 2026-09-30 443-fallback lane (00-cpa-443-http.conf + subscribe.conf)
  # mirrors the canonical 8443 location/proxy shapes with private 443 names.
  # Its log_format marker is the presence signal: every mirrored-shape count
  # is expected once for the canonical lane plus once per fallback lane.
  lane_count=$(grep -Ec 'log_format[[:space:]]+cpa_safe443' "$NGINX_DUMP")
  expected_routes=$((1 + lane_count))
  echo "gateway-443-fallback-lane=$lane_count"
  listen_count=$(grep -Ec '^[[:space:]]*listen[[:space:]]+8443[[:space:]]+ssl;' "$NGINX_DUMP")
  ipv6_listen_count=$(grep -Ec '^[[:space:]]*listen[[:space:]]+\[::\]:8443[[:space:]]+ssl;' "$NGINX_DUMP")
  route_count=$(grep -Ec 'location[[:space:]]+~[[:space:]]+\^/[0-9a-f]{16}/v1/\(\.\*\)\$' "$NGINX_DUMP")
  proxy_count=$(grep -Ec 'proxy_pass[[:space:]]+http://127\.0\.0\.1:8318/v1/\$1\$is_args\$args;' "$NGINX_DUMP")
  auth_proxy_count=$(grep -Ec 'proxy_pass[[:space:]]+http://127\.0\.0\.1:8317/v1/models\$is_args\$args;' "$NGINX_DUMP")
  fallback_count=$(grep -Ec 'location[[:space:]]*/[[:space:]]*\{|return[[:space:]]+404;' "$NGINX_DUMP")
  if [ "$listen_count" -eq 1 ]; then echo public-listen-count=1; else mark_fail public-listen-count; fi
  if [ "$ipv6_listen_count" -eq 0 ]; then echo public-ipv6-listen=ABSENT; else mark_fail public-ipv6-listen; fi
  if [ "$route_count" -eq "$expected_routes" ]; then echo random-route-count="$route_count"; else mark_fail random-route-count; fi
  if [ "$proxy_count" -eq "$expected_routes" ]; then echo shared-admission-proxy-count="$proxy_count"; else mark_fail shared-admission-proxy-count; fi
  if [ "$fallback_count" -ge 2 ]; then echo fallback-404=present; else mark_fail fallback-404; fi
  retry_after_map_count=$(grep -Ec 'map[[:space:]]+\$upstream_http_retry_after[[:space:]]+\$cpa_retry_after_class[[:space:]]+\{' "$NGINX_DUMP")
  if [ "$retry_after_map_count" -eq 1 ]; then echo retry-after-map-count=1; else mark_fail retry-after-map-count; fi
  throttle_map_count=$(grep -Ec 'map[[:space:]]+"\$limit_req_status:\$limit_conn_status"[[:space:]]+\$cpa_throttle_retry_after' "$NGINX_DUMP")
  if [ "$throttle_map_count" -eq "$expected_routes" ]; then echo throttle-retry-after-map-count="$throttle_map_count"; else mark_fail throttle-retry-after-map-count; fi
  if [ "$proxy_count" -eq "$expected_routes" ] && [ "$auth_proxy_count" -eq "$expected_routes" ]; then
    echo "shared-admission-proxy=$proxy_count auth-proxy=$auth_proxy_count"
  else
    mark_fail shared-account-admission-proxy-contract
  fi
  if grep -Eq 'limit_conn_zone[[:space:]].*cpa_total|limit_conn[[:space:]]+cpa_total[[:space:]]+[0-9]+' "$NGINX_DUMP"; then
    mark_fail unexpected-global-account-concurrency
  else
    echo global-account-concurrency=ABSENT
  fi
else
  mark_fail merged-config
fi
rm -f "$NGINX_DUMP"
echo "==public-route-contract=="
SERVER_NAME=$(awk '/^[[:space:]]*server_name[[:space:]]/{gsub(";", "", $2); print $2; exit}' /etc/nginx/conf.d/cpa-gateway.conf)
PREFIX=$(grep -oE '/[0-9a-f]{16}/v1/' /etc/nginx/conf.d/cpa-gateway.conf | head -n 1 | cut -d/ -f2)
if [ -n "$SERVER_NAME" ] && [ -n "$PREFIX" ]; then
  PUBLIC_BASE="https://$SERVER_NAME:8443"
  if ! tls_verify_output="$(tls_curl_args "$SERVER_NAME" 8443 2>"$DIAGNOSTIC_DIR/tls-8443.err")"; then
    mark_fail public-route-tls
    tail -n 1 "$DIAGNOSTIC_DIR/tls-8443.err" 2>/dev/null || true
    valid_status=000
    bare_status=000
    wrong_status=000
  else
    mapfile -t public_curl_args <<<"$tls_verify_output"
    if [ "${#public_curl_args[@]}" -ne 2 ] || [ "${public_curl_args[0]}" != "--cacert" ]; then
      mark_fail public-route-tls
      echo public-route-tls=INVALID_ARGUMENTS
      valid_status=000
      bare_status=000
      wrong_status=000
    else
    valid_status=$(curl --noproxy '*' -sS "${public_curl_args[@]}" --connect-timeout 5 --max-time 10 --resolve "$SERVER_NAME:8443:127.0.0.1" -o /dev/null -w '%{http_code}' "$PUBLIC_BASE/$PREFIX/v1/models" 2>/dev/null || echo 000)
    bare_status=$(curl --noproxy '*' -sS "${public_curl_args[@]}" --connect-timeout 5 --max-time 10 --resolve "$SERVER_NAME:8443:127.0.0.1" -o /dev/null -w '%{http_code}' "$PUBLIC_BASE/v1/models" 2>/dev/null || echo 000)
    WRONG_PREFIX=0000000000000000
    if [ "$WRONG_PREFIX" = "$PREFIX" ]; then WRONG_PREFIX=ffffffffffffffff; fi
    wrong_status=$(curl --noproxy '*' -sS "${public_curl_args[@]}" --connect-timeout 5 --max-time 10 --resolve "$SERVER_NAME:8443:127.0.0.1" -o /dev/null -w '%{http_code}' "$PUBLIC_BASE/$WRONG_PREFIX/v1/models" 2>/dev/null || echo 000)
    fi
  fi
  echo "valid_path_unauth=$valid_status"
  echo "bare_path=$bare_status"
  echo "wrong_path=$wrong_status"
  if [ "$valid_status" = "401" ]; then :; else mark_fail valid-path; fi
  if [ "$bare_status" = "404" ]; then :; else mark_fail bare-path; fi
  if [ "$wrong_status" = "404" ]; then :; else mark_fail wrong-path; fi
else
  mark_fail public-route-inputs
fi
echo "==cpa-policy=="
# The structure grep prints key lines only; the sed strips any value that a
# foreign re-serialization may have folded onto the same line as an api-keys
# key, so a credential cannot reach doctor output ahead of the fail-closed
# catalog check below.
grep -nE "^(server:|  host:|  port:|management:|  allow-remote:|access:|  api-keys:|routing:|  strategy:|  session-affinity:|  session-affinity-ttl:|  session-affinity-rebind-on:|  session-affinity-subagents:|  force-model-prefix:|  retry:|    request-retry:|    max-retry-credentials:|  cooldown:|    disable-cooling:|    save-cooldown-status:|    transient-error-cooldown-seconds:|upstream:|  codex:|    disable-codex-cloaking:|    model-level-cooling:|    stream-bootstrap-buffering:|    stream-bootstrap-timeout:|    overload-retry:|oauth:|  auth-dir:|  excluded-models:|  request-scoped-errors:|  settings:|    max-context-length:|observability:|  logs:|  usage:|api-keys:|  openai-compatibility:|  claude:|claude-header-defaults:|  stabilize-device-profile:|config-version:)" "$DIR/config.yaml" | sed -E 's/^([0-9]+:[[:space:]]*api-keys:).*/\1 <redacted>/' || true
# Remind operator of any HTTP (cleartext) provider slots from the deployed
# route manifest. The slot-3 http://35.213.82.91:8003 is a user-authorised
# exception; no mark_fail, but the reminder prevents relying on memory alone.
python3 - "$DIR/cpa_provider_routes.json" <<'PY'
import json, sys
from pathlib import Path
try:
    manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    http_slots = [
        f"slot={p['slot']} host={p['host']} port={p.get('port','')}"
        for p in manifest.get("providers", [])
        if isinstance(p, dict) and p.get("scheme") == "http"
    ]
    if http_slots:
        print("insecure_http_providers=" + "; ".join(http_slots))
    else:
        print("insecure_http_providers=none")
except Exception as exc:
    print("insecure_http_providers=UNAVAILABLE exc=" + type(exc).__name__)
PY
echo "==models-configured=="
grep -nE "^[[:space:]]+(name|prefix|alias|input-modalities):" "$DIR/config.yaml" || true
if python3 - "$DIR/config.yaml" "$DIR/cpa_provider_routes.json" <<'PY'
import json
import sys
import yaml

try:
    config = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
    manifest = json.load(open(sys.argv[2], encoding="utf-8"))
    # On bwg the WorkBuddy CN models and the zhipu-plan / zcode-start-plan slots are
    # delegated to the Aliyun CPA through one compatibility slot, aliyun-cn-cpa. The
    # projector appends that slot outside the manifest's providers list and removes the
    # two delegated slots from the config, while the policy validates the delegation slot
    # on its own (host, single key, exact model set). So the manifest-managed slots on
    # this host are the manifest's providers minus the delegated ones, and only those
    # take part in an equality check against the config. Comparing every slot, or the
    # whole manifest, failed this check from the 2026-12-06 CN migration on, whatever
    # the config held.
    delegated_slots = {"zhipu-plan", "zcode-start-plan"}
    expected = {
        model["alias"]: model.get("input-modalities")
        for provider in manifest.get("providers", [])
        if provider.get("name") not in delegated_slots
        for model in provider.get("models", [])
    }
    providers = config.get("api-keys", {}).get("openai-compatibility", [])
    providers = [
        provider
        for provider in providers
        if not (isinstance(provider, dict) and provider.get("name") == "aliyun-cn-cpa")
    ]
    configured = {
        model["alias"]: model.get("input-modalities")
        for provider in providers
        for model in provider.get("models", [])
    }
    if configured != expected:
        raise SystemExit(1)
except Exception:
    raise SystemExit(1)
PY
then
  echo "model-input-modalities=OK"
else
  mark_fail model-input-modalities
fi
echo "==models-max-context=="
if python3 - "$DIR/config.yaml" "$DIR/cpa_provider_routes.json" <<'PY'
import json
import sys

import yaml

try:
    config = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
    manifest = json.load(open(sys.argv[2], encoding="utf-8"))
    # Same as model-input-modalities above: the delegated zhipu-plan and
    # zcode-start-plan slots live in the aliyun-cn-cpa delegation slot on this host, which
    # the policy validates separately, so neither side of the comparison includes them.
    delegated_slots = {"zhipu-plan", "zcode-start-plan"}
    expected = {
        model["alias"]: model.get("max-context-length")
        for provider in manifest.get("providers", [])
        if isinstance(provider, dict) and provider.get("name") not in delegated_slots
        for model in provider.get("models", [])
        if isinstance(model, dict)
    }
    providers = config.get("api-keys", {}).get("openai-compatibility", [])
    providers = [
        provider
        for provider in providers
        if not (isinstance(provider, dict) and provider.get("name") == "aliyun-cn-cpa")
    ]
    configured = {
        model["alias"]: model.get("max-context-length")
        for provider in providers
        for model in provider.get("models", [])
        if isinstance(model, dict)
    }
    if configured != expected:
        print(
            "MODEL_CONTEXT_PROVIDER_DRIFT expected="
            + json.dumps(expected, sort_keys=True, separators=(",", ":"))
            + " configured="
            + json.dumps(configured, sort_keys=True, separators=(",", ":"))
        )
        raise SystemExit(1)
    expected_oauth = {
        channel: entries
        for channel, entries in manifest.get("oauth_settings", {}).items()
    }
    configured_oauth = config.get("oauth", {}).get("settings", {})
    for channel, entries in expected_oauth.items():
        configured_entries = configured_oauth.get(channel)
        normalized_entries = [
            {
                key: value
                for key, value in entry.items()
                if key in {"name", "alias", "max-context-length"}
                and value not in (None, "")
            }
            for entry in entries
            if isinstance(entry, dict)
        ]
        normalized_configured = (
            [
                {
                    key: value
                    for key, value in entry.items()
                    if key in {"name", "alias", "max-context-length"}
                    and value not in (None, "")
                }
                for entry in configured_entries
                if isinstance(entry, dict)
            ]
            if isinstance(configured_entries, list)
            else configured_entries
        )
        if normalized_configured != normalized_entries:
            print(
                "MODEL_CONTEXT_OAUTH_DRIFT channel="
                + channel
                + " expected="
                + json.dumps(entries, sort_keys=True, separators=(",", ":"))
                + " configured="
                + json.dumps(
                    configured_oauth.get(channel),
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
            raise SystemExit(1)
    expected_aliases = manifest.get("oauth_model_aliases", {})
    if expected_aliases:
        configured_aliases = config.get("oauth", {}).get("model-alias", {})
        if configured_aliases != expected_aliases:
            print(
                "MODEL_ALIAS_CONFIG_DRIFT expected="
                + json.dumps(expected_aliases, sort_keys=True, separators=(",", ":"))
                + " configured="
                + json.dumps(
                    configured_aliases, sort_keys=True, separators=(",", ":")
                )
            )
            raise SystemExit(1)
        print(
            "MODEL_ALIAS_CONFIG=OK "
            + ",".join(
                f"{channel}:{entry['name']}->{entry['alias']}"
                for channel, entries in sorted(expected_aliases.items())
                for entry in entries
                if isinstance(entry, dict)
            )
        )
    print(
        "MODEL_CONTEXT_CONFIG=OK provider_models="
        + str(len(expected))
        + " oauth_channels="
        + str(len(expected_oauth))
    )
except Exception:
    raise SystemExit(1)
PY
then
  :
else
  mark_fail model-max-context-length
fi
echo "==deepseek-route-order=="
if python3 - "$DIR/config.yaml" "$DIR/cpa_provider_routes.json" "$DIR/auth" <<'PY'
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

import yaml

failed = False
try:
    config = yaml.safe_load(Path(sys.argv[1]).read_text(encoding="utf-8"))
    manifest = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
except Exception as exc:
    print("deepseek-route-order=UNREADABLE exc=" + type(exc).__name__)
    raise SystemExit(1)

routes = manifest.get("providers", []) if isinstance(manifest, dict) else []
opencode_routes = [
    route
    for route in routes
    if isinstance(route, dict) and route.get("host") == "opencode.ai"
]
# 2026-11-20: the user cancelled the OpenCode Go subscription and directed
# the slot retired. A live opencode route is drift; restoring it after a
# renewal is a revert of the retirement commit plus -Apply (the
# providers.env BASE_URL_2/API_KEY_2 mapping stays unused meanwhile).
if opencode_routes:
    print("deepseek-manifest-opencode-models=DRIFT expected=removed")
    failed = True
else:
    print("deepseek-manifest-opencode-models=removed")

compatibility = (
    config.get("api-keys", {}).get("openai-compatibility", [])
    if isinstance(config, dict)
    else []
)
live_opencode = []
for provider in compatibility if isinstance(compatibility, list) else []:
    if not isinstance(provider, dict):
        continue
    try:
        host = urlparse(str(provider.get("base-url", ""))).hostname
    except ValueError:
        host = None
    if host == "opencode.ai":
        live_opencode.append(provider)
live_opencode_pairs = [
    (model.get("name"), model.get("alias"))
    for provider in live_opencode
    if isinstance(provider.get("models"), list)
    for model in provider["models"]
    if isinstance(model, dict)
]
if live_opencode:
    print("deepseek-live-opencode-models=DRIFT expected=removed")
    failed = True
else:
    print("deepseek-live-opencode-models=removed")

auth_dir = Path(sys.argv[3])
# 2026-11-17 luode0320 cutover: INTL auth files carry the workbuddyai-
# prefix (the workbuddy-ai-provider plugin's own naming rule); CN files keep
# workbuddy-<uid>.json. A leftover workbuddy-intl- file means the rename
# half of the credential migration did not complete.
cn = sorted(
    path.name
    for path in auth_dir.glob("workbuddy-*.json")
    if path.is_file()
)
intl = sorted(
    path.name
    for path in auth_dir.glob("workbuddyai-*.json")
    if path.is_file()
)
legacy = sorted(
    path.name
    for path in auth_dir.glob("workbuddy-intl-*.json")
    if path.is_file()
)
cn = [name for name in cn if not name.startswith("workbuddy-intl-")]
print(f"workbuddy-realm-counts=cn:{len(cn)},intl:{len(intl)},legacy:{len(legacy)}")
if legacy:
    print("workbuddy-realm-rename=DRIFT note=workbuddy_intl_files_remaining")
    failed = True
else:
    print("workbuddy-realm-rename=COMPLETE")
# The old CN_THEN_INTL lexicographic order gate pinned the single-plugin
# shared candidate chain (INTL shared-bucket quota drain). Each realm now
# runs its own plugin scheduler, so the cross-pool order has no consumer.
print("workbuddy-realm-order=PLUGIN_LOCAL note=each_realm_has_its_own_scheduler")

if not failed:
    print("deepseek-provider-order=WORKBUDDY_ONLY")
raise SystemExit(1 if failed else 0)
PY
then
  :
else
  mark_fail deepseek-route-order
fi
echo "==client-model-catalog=="
KEY=$(python3 - "$DIR/config.yaml" <<'PY'
import sys
import yaml

config = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
access = config.get("access") if isinstance(config, dict) else None
keys = access.get("api-keys") if isinstance(access, dict) else None
if not isinstance(keys, list) or not keys or not isinstance(keys[0], str) or not keys[0]:
    raise SystemExit(1)
print(keys[0])
PY
)
MODEL_CATALOG=$(curl --noproxy '*' -fsS --max-time 20 \
  -H "Authorization: Bearer $KEY" http://127.0.0.1:8317/v1/models || true)
if [ -n "$MODEL_CATALOG" ]; then
  # Fail closed on any model ID the checked-in route manifest does not declare.
  # The doctor previously only printed MODEL_IDS and left the manifest
  # comparison to the reader, so a catalog that grew an unregistered (or
  # resurrected retired) alias still exited zero. A legitimate credential
  # cooldown only removes IDs, so an unknown-ID check cannot false-positive.
  if printf '%s' "$MODEL_CATALOG" | python3 -c '
import json, sys
from pathlib import Path
try:
    manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    catalog = json.load(sys.stdin)
except (OSError, ValueError):
    raise SystemExit(1)
allowed = {
    model["alias"]
    for provider in manifest.get("providers", [])
    if isinstance(provider, dict)
    for model in provider.get("models", [])
    if isinstance(model, dict) and isinstance(model.get("alias"), str)
} | {
    model["alias"]
    for route in manifest.get("oauth_routes", [])
    if isinstance(route, dict)
    for model in route.get("models", [])
    if isinstance(model, dict) and isinstance(model.get("alias"), str)
} | {
    model["alias"]
    for route in manifest.get("codex_api_key_routes", [])
    if isinstance(route, dict)
    for model in route.get("models", [])
    if isinstance(model, dict) and isinstance(model.get("alias"), str)
} | {
    model["alias"]
    for route in manifest.get("claude_api_key_routes", [])
    if isinstance(route, dict)
    for model in route["models"]
    if isinstance(model, dict) and isinstance(model.get("alias"), str)
} | {
    # Plugin credentials (e.g. the workbuddy plugin) advertise the models
     # pinned in their plugin config; the manifest carries that list so the
     # catalog contract can allow their contribution.
    model_name
    for route in manifest.get("plugin_routes", [])
    if isinstance(route, dict)
    for model_name in route.get("models", [])
    if isinstance(model_name, str)
 } | {
     # A forked plugin client alias is a separate admission entry point. It
     # is allowed only when its source is pinned by that provider INTL
     # plugin realm; the policy checker validates the ownership and fork flag.
     entry["alias"]
     for provider, entries in manifest.get("oauth_model_aliases", {}).items()
     if isinstance(provider, str) and isinstance(entries, list)
     for entry in entries
     if isinstance(entry, dict) and isinstance(entry.get("alias"), str)
     and any(
         isinstance(route, dict)
         and route.get("provider") == provider
         and isinstance(route.get("models"), list)
         and entry.get("name") in route.get("models", [])
         for route in manifest.get("plugin_routes", [])
     )
}
if not allowed:
    raise SystemExit(1)
if not isinstance(catalog, dict) or not isinstance(catalog.get("data"), list):
    raise SystemExit(1)
ids = sorted({item["id"] for item in catalog["data"] if isinstance(item, dict) and isinstance(item.get("id"), str)})
print("MODEL_IDS=" + ",".join(ids))
unknown = sorted(set(ids) - allowed)
print("MODEL_IDS_UNKNOWN=" + (",".join(unknown) if unknown else "none"))
claude_aliases = {
    model["alias"].lower()
    for route in manifest.get("oauth_routes", [])
    if isinstance(route, dict) and route.get("name") == "claude-oauth"
    for model in route.get("models", [])
    if isinstance(model, dict) and isinstance(model.get("alias"), str)
}
if (Path(sys.argv[1]).parent / "claude-oauth-quarantine.json").exists():
    leaked = sorted(set(ids) & claude_aliases)
    print("CLAUDE_OAUTH_CATALOG=" + ("leak" if leaked else "blocked"))
    if leaked:
        raise SystemExit(1)
raise SystemExit(1 if unknown else 0)
' "$DIR/cpa_provider_routes.json"; then
    :
  else
    mark_fail client-model-catalog-contract
  fi
else
  mark_fail client-model-catalog
fi
unset MODEL_CATALOG
echo "==client-model-context=="
CLIENT_MODEL_CATALOG=$(curl --noproxy '*' -fsS --max-time 20 \
  -H "Authorization: Bearer $KEY" \
  "http://127.0.0.1:8317/v1/models?client_version=0.180.0" || true)
if [ -n "$CLIENT_MODEL_CATALOG" ]; then
  if printf '%s' "$CLIENT_MODEL_CATALOG" | python3 -c '
import json
import sys

try:
    manifest = json.load(open(sys.argv[1], encoding="utf-8"))
    catalog = json.load(sys.stdin)
except Exception as exc:
    print("MODEL_CONTEXT_CHECK_ERROR=" + type(exc).__name__)
    raise SystemExit(1)

expected = {
    model["alias"]: model.get("max-context-length")
    for provider in manifest.get("providers", [])
    if isinstance(provider, dict)
    for model in provider.get("models", [])
    if isinstance(model, dict)
}
for channel, entries in manifest.get("oauth_settings", {}).items():
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        public_id = entry.get("alias") or entry.get("name")
        if isinstance(public_id, str) and public_id:
            expected[public_id] = entry.get("max-context-length")

# Provider aliases marked optional may disappear from the client context
# catalog while their upstream channel is cooling or unavailable. OAuth and
# plugin aliases follow the same optional availability contract used by
# cpa-health.py; their absence is reported for operators but must not turn a
# healthy gateway into a local contract failure. A present model with missing
# or drifted context metadata remains a hard failure.
optional = {
    model_name
    for provider in manifest.get("providers", [])
    if isinstance(provider, dict)
    for model_name in provider.get("optional_models", [])
    if isinstance(model_name, str)
}
optional.update(
    model["alias"]
    for route in manifest.get("oauth_routes", [])
    if isinstance(route, dict)
    for model in route.get("models", [])
    if isinstance(model, dict) and isinstance(model.get("alias"), str)
)
optional.update(
    model_name
    for route in manifest.get("plugin_routes", [])
    if isinstance(route, dict)
    for model_name in route.get("models", [])
    if isinstance(model_name, str)
)

if not expected or not isinstance(catalog, dict):
    raise SystemExit(1)
items = catalog.get("models")
if not isinstance(items, list):
    items = catalog.get("data")
if not isinstance(items, list):
    raise SystemExit(1)

present: dict[str, int] = {}
drift: list[str] = []
missing_context: list[str] = []
for item in items:
    if not isinstance(item, dict):
        continue
    model_id = item.get("slug") or item.get("id")
    if model_id not in expected:
        continue
    want = expected[model_id]
    got = item.get("context_window")
    got_max = item.get("max_context_window")
    if not (type(got) is int and type(got_max) is int):
        missing_context.append(str(model_id))
        continue
    present[model_id] = got
    if got != want or got_max != want:
        drift.append(
            f"{model_id}:want={want}:context={got}:max={got_max}"
        )

missing = sorted(set(expected) - set(present) - set(missing_context))
optional_missing = sorted(set(missing) & optional)
missing = sorted(set(missing) - optional)
print(
    "MODEL_CONTEXT_CATALOG="
    + (",".join(f"{key}:{present[key]}" for key in sorted(present)) or "none")
)
print("MODEL_CONTEXT_DRIFT=" + (",".join(drift) or "none"))
print("MODEL_CONTEXT_OPTIONAL_MISSING=" + (",".join(optional_missing) or "none"))
print("MODEL_CONTEXT_MISSING=" + (",".join(missing) or "none"))
print(
    "MODEL_CONTEXT_UNREADABLE="
    + (",".join(sorted(missing_context)) or "none")
)
raise SystemExit(1 if drift or missing_context else 0)
' "$DIR/cpa_provider_routes.json"
  then
    :
  else
    mark_fail model-context-catalog
  fi
else
  mark_fail client-model-context-catalog
fi
unset CLIENT_MODEL_CATALOG
unset KEY
echo "==files=="
stat -c "%a %U %G %s %n" "$DIR/config.yaml" "$DIR/compose.yml" "$DIR/auto-update.sh" "$DIR/cpa-health.py" "$DIR/cpa_health_runtime.py" "$DIR/cpa_policy.py" "$DIR/cpa_provider_routes.json" "$DIR/cpa-admission.py" "$DIR/cpa-admission.json" /etc/systemd/system/cpa-admission.service /etc/nginx/conf.d/cpa-gateway.conf
sha256sum "$DIR/config.yaml" "$DIR/compose.yml" "$DIR/auto-update.sh" "$DIR/cpa-health.py" "$DIR/cpa_health_runtime.py" "$DIR/cpa_policy.py" "$DIR/cpa_provider_routes.json" "$DIR/cpa-admission.py" "$DIR/cpa-admission.json" /etc/systemd/system/cpa-admission.service /etc/nginx/conf.d/cpa-gateway.conf
echo "==projection-drift=="
# The pair list is injected from the repo at invocation time (same bytes the
# -Apply projector writes), so any mismatch means the repo moved ahead of or
# behind the last -Apply projection and one of the two must be reconciled.
for pair in __CPA_PROJECTION_HASH_PAIRS__; do
  drift_path="${pair%%=*}"
  drift_want="${pair##*=}"
  drift_name=$(basename "$drift_path")
  if [ ! -f "$drift_path" ]; then
    echo "drift=$drift_name LIVE_MISSING want=$drift_want"
    mark_fail "projection-drift-$drift_name"
    continue
  fi
  drift_got=$(sha256sum "$drift_path" | awk '{print $1}')
  if [ "$drift_got" = "$drift_want" ]; then
    echo "drift=$drift_name MATCH"
  else
    echo "drift=$drift_name MISMATCH want=$drift_want got=$drift_got"
    mark_fail "projection-drift-$drift_name"
  fi
done
# Orphaned copies of a projected payload are worse than a mismatch: they are
# never read (the doctor is streamed inline, not executed from disk) yet they
# keep a full historical copy of the guard pipeline on the host, and nothing
# ever reports them. 2026-11-08: a 2026-10-08 modularization left
# /opt/cliproxyapi/cpa-guardrail-doctor.sh byte-identical to nothing current and
# no check noticed for a month. Warn instead of failing: the copy is inert, and
# a hard gate here would fail every projection for a stale file that changes
# nothing at runtime.
for orphan in /opt/cliproxyapi/cpa-guardrail-doctor.sh \
              /opt/cliproxyapi/cpa-guardrail-apply.sh \
              /opt/cliproxyapi/cpa-guardrail-quarantine-oauth-luna.sh \
              /opt/cliproxyapi/cpa-guardrail-deactivate-oauth-luna.sh \
              /opt/cliproxyapi/cpa-guardrail-rotate-path.sh; do
  if [ -f "$orphan" ]; then
    echo "projection-copy-orphan=$(basename "$orphan") size=$(stat -c %s "$orphan") mtime=$(stat -c %y "$orphan" | cut -c1-10)"
  fi
done
echo "projection-copy-coverage=streamed_inline_not_read_from_disk; an orphan line above means a historical copy of a projected payload is still on the host and is not executing; remove it with a backed-up transaction, never by overwriting it with a newer copy, because nothing reads it"
echo "==updater-schedule=="
# Projected-then-reloaded, never "pre-check": the doctor runs BEFORE -Apply, so
# by definition it would fail on every projection change and block the very
# transaction that installs the split. Strict semantics apply to the
# projection-drift hashes instead (a live timer diverging from the committed
# unit is a drift failure); this section is the decision readout an operator
# needs to see whether the last reload actually took effect.
UPDATER_SCHEDULE_CHECK=$(printf %s '__CPA_UPDATER_SCHEDULE_CHECK_B64__' | base64 -d)
# The daily updater, the monthly maintenance wrapper and the two kernel
# wrappers share one flock and all start inside the 04:0x-04:3x UTC window.
# The updater takes the lock with `flock -n`, so a start that lands on another
# transaction's slot is a silently skipped update (measured 2026-11-19). The
# readout names the anchors, the jitter and the start budget it observed.
if UPDATER_SCHEDULE_OUTPUT=$(sh -c "$UPDATER_SCHEDULE_CHECK --status" 2>&1); then
  printf '%s\n' "$UPDATER_SCHEDULE_OUTPUT"
else
  printf '%s\n' "$UPDATER_SCHEDULE_OUTPUT"
  echo "updater-schedule=UNVERIFIED reason=readout_failed"
fi
echo "==timer=="
systemctl is-enabled cliproxyapi-update.timer || true
systemctl is-active cliproxyapi-update.timer || true
systemctl show cliproxyapi-update.timer -p NextElapseUSecRealtime --value || true
# Read-only schedule readout, not a gate. The unit is host state, so a value
# that proves a slot-split or retimed projection is visible here next to the
# trigger age instead of leaving the operator to read systemctl list-timers.
TIMER_CALENDAR=$(systemctl show cliproxyapi-update.timer -p TimersCalendar --value 2>/dev/null || true)
case "$TIMER_CALENDAR" in
  ''|*[![:print:]]*) echo "timer_on_calendar=UNKNOWN" ;;
  *) echo "timer_on_calendar=$TIMER_CALENDAR" ;;
esac
doctor_duration_seconds() {
  [ -n "${1:-}" ] || { printf '\n'; return 0; }
  total=0
  for token in $1; do
    case "$token" in
      ''|infinity|*infinity) printf '\n'; return 0 ;;
    esac
    matched=0
    for suffix in ms us min h s; do
      case "$token" in
        *"$suffix")
          value=${token%"$suffix"}
          case "$value" in
            ''|*[!0-9]*) printf '\n'; return 0 ;;
          esac
          case "$suffix" in
            ms) total=$((total + value / 1000)) ;;
            us) total=$((total + value / 1000000)) ;;
            min) total=$((total + value * 60)) ;;
            h) total=$((total + value * 3600)) ;;
            s) total=$((total + value)) ;;
          esac
          matched=1
          break
          ;;
      esac
    done
    if [ "$matched" -eq 0 ]; then
      case "$token" in
        *[!0-9]*) printf '\n'; return 0 ;;
        # Bare integer: systemd's raw microsecond format on older builds.
        *) total=$((total + token / 1000000)) ;;
      esac
    fi
  done
  printf '%s\n' "$total"
}
TIMER_RANDOM_DELAY_USEC=$(systemctl show cliproxyapi-update.timer -p RandomizedDelayUSec --value 2>/dev/null || true)
TIMER_RANDOM_DELAY_SEC=$(doctor_duration_seconds "$TIMER_RANDOM_DELAY_USEC")
case "$TIMER_RANDOM_DELAY_SEC" in
  ''|*[!0-9]*) echo "timer_randomized_delay_seconds=UNKNOWN" ;;
  *) echo "timer_randomized_delay_seconds=$TIMER_RANDOM_DELAY_SEC" ;;
esac
# Same value as a duration (an operator reads "5min" faster than "300") plus
# the last four triggers, so a slot split that starts deferring becomes
# visible without opening the journal. Readout only.
case "$TIMER_RANDOM_DELAY_SEC" in
  ''|*[!0-9]*) echo "timer_randomized_delay=UNKNOWN" ;;
  *)
    if [ $(( TIMER_RANDOM_DELAY_SEC % 60 )) -eq 0 ]; then
      echo "timer_randomized_delay=$(( TIMER_RANDOM_DELAY_SEC / 60 ))min"
    else
      echo "timer_randomized_delay=${TIMER_RANDOM_DELAY_SEC}s"
    fi
    ;;
esac
LAST_TRIGGER=$(systemctl show cliproxyapi-update.timer -p LastTriggerUSec --value 2>/dev/null || true)
# cliproxyapi-update.timer is an OnCalendar= (realtime) timer, so
# TimersMonotonic is always empty; read the last four SD_MESSAGE_UNIT_STARTING
# timestamps from journald and fall back to LastTriggerUSec if rotated/absent.
TIMER_LAST_TRIGGERS=$(journalctl _PID=1 MESSAGE_ID=7d4958e842da4a758f6c1cdc7b36dcc5 UNIT=cliproxyapi-update.service --no-pager --output=short-iso -n 4 2>/dev/null | awk '{print $1}' | grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}' | paste -sd ',' - || true)
if [ -z "$TIMER_LAST_TRIGGERS" ]; then
  case "$LAST_TRIGGER" in
    ''|0|no|n/a) TIMER_LAST_TRIGGERS='' ;;
    *) TIMER_LAST_TRIGGERS="$LAST_TRIGGER" ;;
  esac
fi
case "$TIMER_LAST_TRIGGERS" in
  ''|*[![:print:]]*) echo "timer_last_triggers=UNKNOWN" ;;
  *) echo "timer_last_triggers=$TIMER_LAST_TRIGGERS" ;;
esac
case "$LAST_TRIGGER" in
  ''|0|no)
    echo "timer_last_trigger=UNKNOWN"
    ;;
  *)
    # Some systemd builds render this USec property as a human-readable
    # timestamp instead of an integer; accept both shapes and never let a
    # bare word reach arithmetic (set -u turns that into a fatal error).
    trigger_epoch=0
    case "$LAST_TRIGGER" in
      *[!0-9]*)
        trigger_epoch=$(date -d "$LAST_TRIGGER" +%s 2>/dev/null || echo 0)
        ;;
      *)
        trigger_epoch=$(( LAST_TRIGGER / 1000000 ))
        ;;
    esac
    if [ "$trigger_epoch" -gt 0 ]; then
      trigger_age_hours=$(( ($(date +%s) - trigger_epoch) / 3600 ))
      echo "timer_last_trigger_age_hours=$trigger_age_hours"
      if [ "$trigger_age_hours" -ge 72 ]; then
        echo "timer_last_trigger=STALE (daily timer has not fired in >=72h; check systemctl list-timers cliproxyapi-update.timer)"
      fi
    else
      echo "timer_last_trigger=UNKNOWN"
    fi
    ;;
esac
echo "==timer-result=="
updater_timeout=$(systemctl show cliproxyapi-update.service -p TimeoutStartUSec --value 2>/dev/null || true)
updater_stop_timeout=$(systemctl show cliproxyapi-update.service -p TimeoutStopUSec --value 2>/dev/null || true)
echo "updater_timeout=${updater_timeout:-UNKNOWN}"
echo "updater_stop_timeout=${updater_stop_timeout:-UNKNOWN}"
# Threshold, not merely bounded: the updater budgets a bounded 600s pull and
# 180s compose step, plus drain, probes and retention. Its rollback also needs a
# real stop window. The unit's 90s default (a lost drop-in) would kill a real
# update mid-pull, and the former 20-minute budget could split an otherwise
# valid update at the boundary. The projected 40-minute value leaves room for
# those bounded legs without hardening the timer into a hidden ten-minute cap.
systemd_timeout_seconds() {
  case "$1" in
    ''|infinity|0) echo 0 ;;
    *'min '*) printf '%s\n' "$1" | awk '
      { total = 0; for (i = 1; i <= NF; i += 2) {
          value = $i; unit = $(i + 1);
          if (unit ~ /^h/) total += value * 3600;
          else if (unit ~ /^min/) total += value * 60;
          else if (unit ~ /^ms/) total += value / 1000;
          else if (unit ~ /^s/) total += value;
          else exit 1;
        } printf "%.0f\n", total }'
      ;;
    *min) echo $(( ${1%min} * 60 )) ;;
    *ms) echo $(( ${1%ms} / 1000 )) ;;
    *us) echo $(( ${1%us} / 1000000 )) ;;
    *s) echo $(( ${1%s} )) ;;
    *) case "$1" in
         *[!0-9]*) echo 0 ;;
         *) echo $(( $1 / 1000000 )) ;;
       esac ;;
  esac
}
if [ "$(systemd_timeout_seconds "$updater_timeout")" -lt 2400 ] ||
  [ "$(systemd_timeout_seconds "$updater_stop_timeout")" -lt 240 ]; then
  mark_fail updater-timeout
fi
systemctl show cliproxyapi-update.service -p Result --value
systemctl show cliproxyapi-update.service -p ExecMainStatus --value
systemctl show cliproxyapi-update.service -p ExecMainExitTimestamp --value
grep -E '(BACKUP_HEALTH|CANDIDATE|PRUNE|OK:|UNVERIFIED|DEFER|WAIT:|ROLLBACK_VERIFIED|ROLLBACK_FAILED|REFRESH_SIGNALS)' "$DIR/auto-update.log" 2>/dev/null | tail -n 6 || true
echo "==maintenance-heartbeats=="
STATUS_DIR=/var/lib/vps-ssh-launcher/maintenance-status
heartbeat_value() {
  awk -F= -v wanted="$1" '$1 == wanted {print substr($0, index($0, "=") + 1); exit}' "$2" 2>/dev/null || true
}
heartbeat_limit_hours() {
  case "$1" in
    cpa-update) printf '72\n' ;;
    monthly-maintenance) printf '1080\n' ;;
    kernel-xray|kernel-sing-box|v2ray-agent-update) printf '336\n' ;;
    renewtls) printf '72\n' ;;
    *) printf '0\n' ;;
  esac
}
for heartbeat in cpa-update monthly-maintenance kernel-xray kernel-sing-box v2ray-agent-update renewtls; do
  heartbeat_required=0
  case "$heartbeat" in
    cpa-update)
      if systemctl cat cliproxyapi-update.timer >/dev/null 2>&1; then heartbeat_required=1; fi
      ;;
    monthly-maintenance)
      if [ -x /usr/local/sbin/monthly-maintenance.sh ]; then heartbeat_required=1; fi
      ;;
    kernel-xray)
      if [ -x /etc/v2ray-agent/auto_update_xray.sh ]; then heartbeat_required=1; fi
      ;;
    kernel-sing-box)
      if [ -x /etc/v2ray-agent/auto_update_singbox.sh ]; then heartbeat_required=1; fi
      ;;
    v2ray-agent-update)
      if [ -e /etc/cron.d/vps-launcher-v2ray-agent-update ]; then heartbeat_required=1; fi
      ;;
    renewtls)
      if [ -e /etc/cron.d/vps-launcher-v2ray-agent-renewtls ]; then heartbeat_required=1; fi
      ;;
  esac
  heartbeat_file="$STATUS_DIR/$heartbeat.status"
  if [ "$heartbeat_required" -eq 0 ]; then
    echo "heartbeat=$heartbeat status=NOT_REQUIRED required=false"
    continue
  fi
  if [ ! -f "$heartbeat_file" ]; then
    echo "heartbeat=$heartbeat status=MISSING required=true"
    mark_fail "heartbeat-$heartbeat-missing"
    continue
  fi
  heartbeat_result=$(heartbeat_value result "$heartbeat_file")
  heartbeat_code=$(heartbeat_value exit_code "$heartbeat_file")
  heartbeat_finished=$(heartbeat_value finished_at "$heartbeat_file")
  heartbeat_started=$(heartbeat_value started_at "$heartbeat_file")
  heartbeat_stamp="$heartbeat_finished"
  [ -n "$heartbeat_stamp" ] || heartbeat_stamp="$heartbeat_started"
  heartbeat_epoch=$(date -d "$heartbeat_stamp" +%s 2>/dev/null || echo 0)
  now_epoch=$(date +%s)
  heartbeat_invalid=0
  case "$heartbeat_result" in
    success|failed|unverified|busy|deferred|running) ;;
    *) heartbeat_invalid=1 ;;
  esac
  case "$heartbeat_code" in
    ''|*[!0-9]*) heartbeat_invalid=1 ;;
  esac
  case "$heartbeat_result:$heartbeat_code" in
    success:0|running:0|busy:75|unverified:10|deferred:30|deferred:76|deferred:77) ;;
    failed:0|failed:) heartbeat_invalid=1 ;;
    failed:*) ;;
    *) heartbeat_invalid=1 ;;
  esac
  if [ "$heartbeat_invalid" -eq 1 ] ||
     [ "$heartbeat_epoch" -le 0 ] || [ "$heartbeat_epoch" -gt "$now_epoch" ]; then
    echo "heartbeat=$heartbeat status=INVALID required=$heartbeat_required"
    mark_fail "heartbeat-$heartbeat-invalid"
    continue
  fi
  heartbeat_age_hours=$(( (now_epoch - heartbeat_epoch) / 3600 ))
  printf 'heartbeat=%s result=%s exit_code=%s age_hours=%s\n' \
    "$heartbeat" "${heartbeat_result:-UNKNOWN}" "${heartbeat_code:-UNKNOWN}" "$heartbeat_age_hours"
  heartbeat_limit=$(heartbeat_limit_hours "$heartbeat")
  # deferred (updater exit 30/76/77) is the automation making a reviewed
  # skip decision, not broken automation: the validity whitelist above
  # already pins which codes are legitimate, so a fresh deferred heartbeat
  # stays visible without failing the contract. Staleness still applies.
  if [ "$heartbeat_result" = failed ] ||
     [ "$heartbeat_result" = unverified ]; then
    mark_fail "heartbeat-$heartbeat"
  elif [ "$heartbeat_limit" -gt 0 ] && [ "$heartbeat_age_hours" -ge "$heartbeat_limit" ]; then
    echo "heartbeat=$heartbeat status=STALE limit_hours=$heartbeat_limit"
    mark_fail "heartbeat-$heartbeat-stale"
  fi
done
if [ -f "$STATUS_DIR/cpa-update.pending" ]; then
  pending_version=$(awk -F= '$1 == "version" {print $2; exit}' "$STATUS_DIR/cpa-update.pending")
  pending_digest=$(awk -F= '$1 == "digest" {print $2; exit}' "$STATUS_DIR/cpa-update.pending")
  echo "cpa_update_acceptance=UNVERIFIED version=${pending_version:-UNKNOWN} digest=${pending_digest:-UNKNOWN}"
  mark_fail "cpa-update-pending-verification"
fi
echo "==host-hygiene=="
# /run is tmpfs, so the marker's age is how long this boot has been pending a
# reboot. The monthly job deliberately never reboots; without a readout here
# the "patched but not running the patched kernel/libc" state stays invisible.
# It is an operator action item, not a contract failure, so it never marks fail.
if [ -f /run/reboot-required ]; then
  reboot_age_days=$(( ( $(date +%s) - $(stat -c %Y /run/reboot-required) ) / 86400 ))
  echo "reboot_required=present age_days=$reboot_age_days"
  sed 's/^/reboot_required_pkg=/' /run/reboot-required.pkgs 2>/dev/null || true
  if [ "$reboot_age_days" -ge 30 ]; then
    echo "reboot_required_advisory=STALE_REBOOT_PENDING"
  fi
else
  echo "reboot_required=absent"
fi
# Maintenance transactions create one timestamped backup directory each. The
# successful CPA/guardrail/kernel/adapter lanes prune their own backup family
# to a bounded keep-8 window; the doctor still reports counts so failed or
# legacy transactions remain visible instead of silently filling / or /var.
for backup_root in /root /var/backups; do
  backup_count=$(find "$backup_root" -mindepth 1 -maxdepth 1 -type d \( -name 'cpa-guardrails-*' -o -name 'cpa-oauth-quarantine-*' -o -name 'v2ray-agent-*' -o -name 'vps-ssh-launcher-*' -o -name 'google-ipv4-routing-*' \) -printf . 2>/dev/null | wc -c)
  echo "maintenance_backups root=$backup_root count=$backup_count"
done
echo "==inventory=="
df -h / | awk 'NR == 2 {print "root_total="$2" used="$3" avail="$4" use_pct="$5}'
update_backups=$(find "$DIR/backups" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l)
echo "update_backups=$update_backups"
du -sk "$DIR/backups" 2>/dev/null | awk 'NR == 1 {print "update_backups_kib=" $1}'
docker images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null | grep -c '^eceasy/cli-proxy-api:' | awk '{print "cpa_image_tags=" $1}'
# Backup volume is an advisory, not a contract failure. On 2026-11-09 the
# directory had grown to 184 dirs / 1247 MiB because cleanup only ran on days
# with a release that had cleared the 72h soak; it was found by hand, not by
# this doctor. Reporting the thresholds keeps the next occurrence visible while
# letting the operator decide, since a large retained set is legitimate right
# after a migration. Cleanup itself now runs on every updater pass.
update_backups_kib=$(du -sk "$DIR/backups" 2>/dev/null | awk '{print $1}')
update_backups_kib=${update_backups_kib:-0}
if [ "$update_backups" -gt 200 ] || [ "$update_backups_kib" -gt 2097152 ]; then
  echo "update_backups_advisory=LARGE dirs=$update_backups kib=$update_backups_kib thresholds=dirs_gt_200_or_kib_gt_2097152"
elif [ "$update_backups" -gt 150 ] || [ "$update_backups_kib" -gt 1572864 ]; then
  echo "update_backups_advisory=GROWING dirs=$update_backups kib=$update_backups_kib"
else
  echo "update_backups_advisory=OK dirs=$update_backups kib=$update_backups_kib"
fi
echo "==cooldown-state=="
python3 - "$DIR" <<'PY'
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

import yaml

root = Path(sys.argv[1])
auth_dir = root / "auth"
now = dt.datetime.now(dt.timezone.utc)
retry_times = []


def collect_retry_times(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "next_retry_after" and isinstance(child, str):
                try:
                    parsed = dt.datetime.fromisoformat(child.replace("Z", "+00:00"))
                except ValueError:
                    continue
                retry_times.append(
                    parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)
                )
            collect_retry_times(child)
    elif isinstance(value, list):
        for child in value:
            collect_retry_times(child)


for state_file in auth_dir.glob("*.cds"):
    try:
        collect_retry_times(json.loads(state_file.read_text(encoding="utf-8")))
    except (OSError, ValueError, json.JSONDecodeError):
        pass

if not retry_times:
    cooldown_state = "none"
    next_retry_after = "none"
elif any(retry_at > now for retry_at in retry_times):
    cooldown_state = "active"
    next_retry_after = max(retry_times).astimezone(dt.timezone.utc).isoformat()
else:
    cooldown_state = "expired"
    next_retry_after = max(retry_times).astimezone(dt.timezone.utc).isoformat()

catalog_read = "unavailable"
catalog_oauth_present = []
catalog_oauth_missing = []
manifest_oauth_aliases = []
try:
    manifest = json.loads(
        (root / "cpa_provider_routes.json").read_text(encoding="utf-8")
    )
    manifest_oauth_aliases = sorted(
        {
            model["alias"]
            for route in manifest.get("oauth_routes", [])
            if isinstance(route, dict)
            # Luna state tracks the ChatGPT Plus route only; other OAuth
            # routes (antigravity-oauth since 2026-10-14) have their own
            # catalog presence and must not mask or fake Luna availability.
            and route.get("name") == "chatgpt-plus-oauth"
            for model in route.get("models", [])
            if isinstance(model, dict) and isinstance(model.get("alias"), str)
        }
    )
except (OSError, ValueError):
    manifest_oauth_aliases = []

try:
    config = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
    key = config["access"]["api-keys"][0]
    request = urllib.request.Request(
        "http://127.0.0.1:8317/v1/models",
        headers={
            "Authorization": f"Bearer {key}",
            "User-Agent": "cli-proxy-openai-compat",
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=5) as response:
        catalog = json.load(response)
    ids = {item.get("id") for item in catalog.get("data", []) if isinstance(item, dict)}
    catalog_read = "ok"
    catalog_oauth_present = sorted(
        alias for alias in manifest_oauth_aliases if alias in ids
    )
    catalog_oauth_missing = sorted(
        alias for alias in manifest_oauth_aliases if alias not in ids
    )
except Exception:
    pass

# Luna availability is a property of the whole OAuth route, not of one bare
# name. Upstream/account entitlement churn can drop the bare `gpt-6-luna`
# while other OAuth aliases keep serving (the 2026-09-22 incident was keyed
# on the since-retired `gpt-5.6-luna`), so keying the state off a
# single name produced a self-contradictory doctor (MODEL_IDS listing the OAuth
# route while luna_state reported it unavailable). The expected alias set comes
# from the same route manifest the projector and semantic policy use.
if catalog_read != "ok":
    catalog_gpt6_luna = "unknown"
elif "gpt-6-luna" in catalog_oauth_present:
    catalog_gpt6_luna = "present"
else:
    catalog_gpt6_luna = "absent"

if not manifest_oauth_aliases:
    luna_state = "unknown_route_manifest"
elif catalog_read != "ok":
    luna_state = "unknown_catalog_unreadable"
elif not catalog_oauth_missing:
    luna_state = "available"
elif catalog_oauth_present:
    luna_state = "available_partial"
elif cooldown_state == "active":
    luna_state = "active_cooldown"
elif cooldown_state == "expired":
    luna_state = "stale_cooldown_suspected"
else:
    luna_state = "unavailable_unclassified"

print(f"cds_files={len(list(auth_dir.glob('*.cds')))}")
print(f"cooldown_state={cooldown_state}")
print(f"cooldown_next_retry_after={next_retry_after}")
print(f"catalog_gpt6_luna={catalog_gpt6_luna}")
print(
    "catalog_oauth_aliases="
    + (",".join(catalog_oauth_present) if catalog_oauth_present else "none")
)
print(
    "catalog_oauth_missing="
    + (",".join(catalog_oauth_missing) if catalog_oauth_missing else "none")
)
print(f"luna_state={luna_state}")
print("cooldown_state_coverage=local_cooldown_and_catalog_only; not_provider_acceptance")
PY
echo "==auth-modes=="
find "$DIR/auth" -maxdepth 1 -type f -printf "%m\n" | sort | uniq -c
echo "==error-dump-permissions=="
if python3 - "$DIR/auth/logs" <<'PY'
import stat
import sys
from pathlib import Path

logs = Path(sys.argv[1])
if not logs.is_dir() or stat.S_IMODE(logs.stat().st_mode) != 0o700:
    raise SystemExit(1)
for path in logs.glob("error-*.log"):
    if path.is_file() and stat.S_IMODE(path.stat().st_mode) != 0o600:
        raise SystemExit(1)
PY
then
  echo error-dump-permissions=OK
else
  mark_fail error-dump-permissions
fi
echo "==gateway-statuses-current-log-24h=="
# A missing log (logrotate race) must surface as a failed gate, not as a
# silently empty observation section that still reads DOCTOR_CONTRACT_OK.
if python3 - <<'PY'
import collections, datetime, json, re, statistics, time
from pathlib import Path
counts = collections.Counter()
upstream = collections.Counter()
admission_429_shape = collections.Counter()
status_upstream = collections.Counter()
limit_markers = collections.Counter()
retry_after_markers = collections.Counter()
route_classes = collections.Counter()
last_1h = collections.Counter()
five_xx_local_vs_upstream = collections.Counter()
five_xx_by_client = collections.Counter()
auth_subrequest_failures = collections.Counter()
status_by_client_class = collections.Counter()
hourly_statuses = collections.defaultdict(collections.Counter)
client_503_times = collections.defaultdict(list)
client_503_times_by_plane = collections.defaultdict(list)
client_503_maintenance_shape = collections.Counter()
abort_request_times = []
cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=24)
cutoff_1h = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
unparsed = 0
# Bound the worst-case scan latency: only the most recent 64 MiB of the
# access log is analyzed (mirroring the 20 MiB error-dump cap); if the log
# grew past the cap within the 24h window, counts are a lower bound.
scan_cap_bytes = 64 * 1024 * 1024
log_handle = Path('/var/log/nginx/cpa_gateway.access.log').open()
log_total_bytes = log_handle.seek(0, 2)
if log_total_bytes > scan_cap_bytes:
    log_handle.seek(log_total_bytes - scan_cap_bytes)
    log_handle.readline()  # drop the partial line at the truncation boundary
    print('log_scan_truncated total_bytes=%d scanned_bytes=%d' % (log_total_bytes, scan_cap_bytes))
else:
    log_handle.seek(0)
for line in log_handle:
    match = re.search(
        r'^(?P<client>\S+) method=\S+(?: route=(?P<route>\S+))? '
        r'status=(?P<status>\d{3})(?: request_time=(?P<request_time>[0-9.]+))? .*'
        r'upstream_status=(?P<upstream>[^ ]+)'
        r'(?: upstream_time=(?P<upstream_time>[^ ]+) '
        r'bytes=(?P<body_bytes>\d+))? .*limit_req=(?P<limit_req>[^ ]+) '
        r'limit_conn=(?P<limit_conn>[^ ]+)'
        r'(?: retry_after=(?P<retry_after>[^ ]+))? .*time=\[(?P<time>[^]]+)\]',
        line,
    )
    if not match:
        unparsed += 1
        continue
    try:
        stamp = datetime.datetime.strptime(match.group('time'), '%d/%b/%Y:%H:%M:%S %z')
    except ValueError:
        unparsed += 1
        continue
    if stamp < cutoff:
        continue
    status = match.group('status')
    route_classes[match.group('route') or 'legacy_unknown'] += 1
    counts[status] += 1
    # Production vs. test-residue split, and the hour it happened in. The bare
    # 24h total once read as a clean gateway while 20 of its 429s were loopback
    # load-test leftovers and every real-client 429 sat inside a single
    # two-hour window; classifying the client plane and the hour makes that
    # distinction readable in one pass. Client addresses collapse to a class,
    # never an address.
    client_class = (
        'loopback' if match.group('client').startswith('127.') else 'external'
    )
    status_by_client_class[f'{client_class}/{status}'] += 1
    hour_bucket = hourly_statuses[stamp.strftime('%Y-%m-%dT%H')]
    hour_bucket['total'] += 1
    hour_bucket[status] += 1
    if 'REJECTED' in (match.group('limit_req'), match.group('limit_conn')):
        hour_bucket['limit_rejected'] += 1
    upstream[match.group('upstream')] += 1
    status_upstream[f'{status}/{match.group("upstream")}'] += 1
    limit_markers[f'{match.group("limit_req")}/{match.group("limit_conn")}'] += 1
    retry_after_markers[match.group('retry_after') or 'legacy_unknown'] += 1
    if status == '429':
        # Nginx's upstream_status is the admission service for protected
        # routes, not proof that the provider itself returned 429. The current
        # admission JSON is 203 bytes and returns in milliseconds; classify
        # that shape separately while keeping the journal as the authoritative
        # source for the inner rejection reason.
        upstream_time = match.group('upstream_time')
        body_bytes = match.group('body_bytes')
        try:
            fast_upstream = upstream_time is not None and float(upstream_time) < 0.5
        except ValueError:
            fast_upstream = False
        if (
            match.group('upstream') == '429'
            and match.group('limit_req') == 'PASSED'
            and match.group('limit_conn') == 'PASSED'
            and body_bytes == '203'
            and fast_upstream
        ):
            admission_429_shape['likely_admission_fast_203'] += 1
        elif match.group('upstream') == '429':
            admission_429_shape['numeric_upstream_429_other'] += 1
        elif match.group('upstream') in ('-', ''):
            admission_429_shape['local_nginx_429'] += 1
        else:
            admission_429_shape['other'] += 1
    if stamp >= cutoff_1h:
        last_1h[status] += 1
    if status == '499' and match.group('request_time'):
        abort_request_times.append(float(match.group('request_time')))
    if status in ('500', '502', '503'):
        # upstream_status is the primary plane discriminator. A numeric value
        # means the upstream hop returned the status; '-' means the response was
        # generated locally. request_time only refines the plane after that
        # distinction. IPs stay masked to /16 and retry patterns are aggregate
        # gap stats only, never an address.
        request_time = float(match.group('request_time')) if match.group('request_time') else -1.0
        upstream_known = match.group('upstream') not in ('-', '')
        # upstream_time is the admission hop's own service time. request_time is
        # the client-visible total and can exceed it (one 2026-10-23 maintenance
        # refusal took 0.646s wall time for a 0.002s admission reply), so the
        # shape must key on upstream_time.
        upstream_time = match.group('upstream_time')
        try:
            fast_admission = upstream_time is not None and float(upstream_time) < 0.5
        except ValueError:
            fast_admission = False
        # Admission refuses every non-healthz request while the updater holds
        # the traffic lock, answering with the fixed compact body
        # {"error":{"type":"maintenance_in_progress"}} (44 bytes, no upstream
        # call) in ~2ms. That shape is indistinguishable from a CPA credential
        # cooldown fast-fail unless it is named: a 1s client retry across a
        # planned upgrade then reads as a "retry storm". Keep it in its own
        # bucket and out of the retry-cadence stats.
        maintenance_shape = (
            status == '503'
            and upstream_known
            and match.group('body_bytes') == '44'
            and fast_admission
            and match.group('limit_req') == 'PASSED'
            and match.group('limit_conn') == 'PASSED'
        )
        auth_match = re.search(r'\bauth_status=([0-9]{3})(?:\s|$)', line)
        auth_status = auth_match.group(1) if auth_match else None
        auth_failed = not upstream_known and auth_status in {'429', '500', '502', '503', '504'}
        if auth_failed:
            bucket = f'auth_subrequest_{auth_status}'
            auth_subrequest_failures[f'{client_class}/{status}/auth_{auth_status}'] += 1
        elif maintenance_shape:
            bucket = 'admission_maintenance_44B_upstream_lt_0_5s'
        elif upstream_known:
            bucket = ('fast_upstream_lt_0_5s' if 0 <= request_time < 0.5
                      else 'mid_upstream_0_5_to_3s' if request_time < 3
                      else 'slow_upstream_ge_3s')
        else:
            bucket = ('fast_local_lt_0_5s' if 0 <= request_time < 0.5
                      else 'mid_local_0_5_to_3s' if request_time < 3
                      else 'slow_local_ge_3s')
        five_xx_local_vs_upstream[f'{status}/{bucket}'] += 1
        octets = match.group('client').split('.')
        client = '.'.join(octets[:2]) + '.x.x' if len(octets) == 4 else 'masked'
        five_xx_by_client[f'{client}/{status}'] += 1
        if status == '503':
            if maintenance_shape:
                client_503_maintenance_shape[client] += 1
            else:
                client_503_times[client].append(stamp.timestamp())
                plane = 'upstream' if upstream_known else 'local'
                client_503_times_by_plane[f'{client}/{plane}'].append(stamp.timestamp())
abort_request_times.sort()
abort_summary = {'count': len(abort_request_times)}
if abort_request_times:
    abort_summary.update({
        'min_s': abort_request_times[0],
        'p50_s': abort_request_times[len(abort_request_times) // 2],
        'max_s': abort_request_times[-1],
    })
retry_pattern = {}
for client, times in client_503_times.items():
    if len(times) < 5:
        continue
    times.sort()
    gaps = [later - earlier for earlier, later in zip(times, times[1:]) if 0 <= later - earlier < 300]
    if gaps:
        retry_pattern[client] = {
            'n503': len(times),
            'median_gap_s': round(statistics.median(gaps), 1),
        }
retry_pattern_by_plane = {}
for client, times in client_503_times_by_plane.items():
    if len(times) < 5:
        continue
    times.sort()
    gaps = [later - earlier for earlier, later in zip(times, times[1:]) if 0 <= later - earlier < 300]
    if gaps:
        retry_pattern_by_plane[client] = {
            'n503': len(times),
            'median_gap_s': round(statistics.median(gaps), 1),
        }
print(json.dumps({'statuses': dict(counts), 'upstream_statuses': dict(upstream),
                  'status_upstream': dict(status_upstream),
                  'admission_429_shape': dict(admission_429_shape),
                  'limit_markers': dict(limit_markers),
                  'retry_after_classes': dict(retry_after_markers),
                  'route_classes': dict(route_classes),
                  'last_1h_statuses': dict(last_1h),
                  'statuses_by_client_class': dict(status_by_client_class),
                  'statuses_by_hour': {hour: dict(values)
                                       for hour, values in sorted(hourly_statuses.items())},
                  'five_xx_local_vs_upstream': dict(five_xx_local_vs_upstream),
                  'five_xx_by_client_masked': dict(five_xx_by_client),
                  'auth_subrequest_failures': dict(auth_subrequest_failures),
                  'client_503_maintenance_shape_total': sum(client_503_maintenance_shape.values()),
                  'client_503_maintenance_shape_by_client_masked': dict(client_503_maintenance_shape),
                  'client_503_retry_pattern': retry_pattern,
                  'client_503_retry_pattern_by_plane': retry_pattern_by_plane,
                  'client_abort_request_time': abort_summary,
                  'unparsed_legacy_lines': unparsed,
                  'coverage': 'current access log only; rotated logs excluded; '
                              'five_xx_local_vs_upstream separates local cooldown fast-fails '
                              '(<0.5s) from upstream passthrough (>=3s); client IPs masked '
                              'to /16; '
                              'client_abort_request_time covers 499 lines carrying request_time '
                              'admission_429_shape is a bounded log-shape heuristic; '
                              'confirm inner reason in cpa-admission journal '
                              '(a tight cluster, e.g. ~45.0s, proves a fixed client-side total timeout); '
                              'statuses_by_client_class splits loopback (probe/load-test residue) '
                              'from external clients for every status, and statuses_by_hour carries '
                              'per-hour total/status/limit_rejected counts so a burst can be located '
                              'in time; neither field emits an address; '
                              '503/admission_maintenance_44B_upstream_lt_0_5s is the 44-byte, '
                              'upstream_time<0.5s, limiter-passed shape of admission '
                              'maintenance_in_progress and is '
                              'excluded from client_503_retry_pattern so a planned upgrade window '
                              'is not read as a client retry storm; confirm it in the admission '
                              'journal request_guard_refused aggregates; '
                              'auth_subrequest_failures requires no business upstream status '
                              'and an explicit failed auth_status; it is not a model-provider failure; '
                              'local HTML 503 alone does not prove maintenance'}))
error_section_markers = {
    '=== api error response ===',
    '=== api response ===',
    '=== response ===',
}


def dump_error_evidence(raw):
    # Response-side sections only: markers and timestamps taken from
    # REQUEST INFO / error sections never from plaintext request bodies
    # (2026-09-21 prompt-text contamination produced phantom markers and
    # quoted timestamps from earlier doctor output).
    timestamp = None
    error_lines = []
    keep = False
    for line in raw.splitlines():
        marker = line.strip().lower()
        if marker.startswith('=== ') and marker.endswith(' ==='):
            keep = marker in error_section_markers
            continue
        if keep:
            error_lines.append(line)
        elif timestamp is None and line.startswith('Timestamp:'):
            timestamp = line.split(':', 1)[1].strip()
    return timestamp, '\n'.join(error_lines)


events = []
overload_markers = 0
auth_unavailable_files = 0
auth_unavailable_lanes = collections.Counter()
candidates = []
for path in Path('/opt/cliproxyapi/auth/logs').glob('error-*.log'):
    try:
        st = path.stat()
    except OSError:
        continue
    candidates.append((path, st.st_mtime, st.st_size))
candidates.sort(key=lambda item: item[1], reverse=True)
scanned = 0
now_ts = time.time()
for path, mtime, size in candidates:
    # The updater prunes these after 48 hours and CPA itself keeps only the
    # newest error-logs-max-files dumps; the doctor additionally caps the
    # read count so a backlog can never repeat the 2026-09-17 doctor timeout.
    if mtime < now_ts - 7 * 86400 or scanned >= 30:
        break
    if size > 20_000_000:
        continue
    scanned += 1
    timestamp, error_text = dump_error_evidence(path.read_text(errors='replace'))
    if 'server_is_overloaded' in error_text:
        overload_markers += error_text.count('server_is_overloaded')
        events.append({'time_as_logged': timestamp,
                       'oauth_upstream': 'chatgpt.com/backend-api/codex' in error_text})
    if 'auth_unavailable' in error_text:
        auth_unavailable_files += 1
        lane = re.search(r'providers=([a-z0-9._-]+),\s*model=([a-z0-9._-]+)', error_text)
        auth_unavailable_lanes[(lane.group(1) + '/' + lane.group(2)) if lane else 'unclassified'] += 1
print(json.dumps({'retained_overload_request_files': len(events),
                  'overload_markers': overload_markers, 'events': events,
                  'scanned_error_files': scanned,
                  'auth_unavailable_retained_sample_count': auth_unavailable_files,
                  'auth_unavailable_by_lane': dict(auth_unavailable_lanes),
                  'coverage': 'newest retained error dumps only (CPA keeps newest '
                              'error-logs-max-files; updater prunes >24h): incomplete_bounded_error_dumps, '
                              'not full 24h/7d counts; markers/timestamps from response-side sections '
                              'only; not recovery proof'}))
PY
then
  :
else
  mark_fail gateway-status-scan
fi
echo "==admission-journal-24h=="
# Nginx's status/latency shape only identifies the producing hop.  The
# admission journal is the authoritative inner reason, so expose bounded
# aggregates here instead of making operators SSH in and grep raw request
# ids.  This is observation-only and never changes the gate or replays a
# provider request.
python3 - <<'PY'
import collections
import re
import subprocess

try:
    completed = subprocess.run(
        ["journalctl", "-u", "cpa-admission", "--since", "24 hours ago", "--no-pager"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
except (OSError, subprocess.TimeoutExpired):
    print("admission-journal=UNAVAILABLE")
    raise SystemExit(0)

if completed.returncode != 0:
    print("admission-journal=UNAVAILABLE")
    raise SystemExit(0)

text = completed.stdout
reject_reasons = collections.Counter()
reject_lanes = collections.Counter()
capacity_statuses = collections.Counter()
capacity_lanes = collections.Counter()
capacity_models = collections.Counter()
upstream_429_503_details = collections.Counter()
protocol_results = collections.Counter()
protocol_results_by_model = collections.Counter()
protocol_reasons = collections.Counter()
protocol_reasons_by_model = collections.Counter()
request_guard_refusals = collections.Counter()
upstream_results = 0
for line in text.splitlines():
    # The traffic-lock refusal is logged by admission itself, so it is the
    # authoritative inner reason behind a 44-byte maintenance 503. Aggregate by
    # stage/reason only: request ids, paths and exception text stay out.
    match = re.search(
        r"request_guard_refused stage=(?P<stage>[^ ]+) reason=(?P<reason>[^ ]+)",
        line,
    )
    if match:
        request_guard_refusals[f"{match.group('stage')}/{match.group('reason')}"] += 1
        continue
    match = re.search(
        r"lane_reject lane=(?P<lane>[^ ]+) model=(?P<model>[^ ]+) "
        r"reason=(?P<reason>[^ ]+) retry_after=(?P<retry>[^ ]+)",
        line,
    )
    if match:
        reject_reasons[match.group("reason")] += 1
        reject_lanes[match.group("lane")] += 1
        continue
    match = re.search(
        r"upstream_result lane=(?P<lane>[^ ]+) model=(?P<model>[^ ]+) "
        r"status=(?P<status>[0-9]+) capacity=(?P<capacity>true|false) "
        r"retry_after=(?P<retry>[^ ]+) waited_ms=(?P<waited>[0-9]+)",
        line,
    )
    if not match:
        continue
    upstream_results += 1
    status = match.group("status")
    # Older journals did not record protocol completion. Keep those unknown;
    # HTTP 200 alone cannot prove a completed JSON/SSE operation.
    completion = re.search(r"\bsuccessful=(true|false)\b", line[match.end():])
    outcome = (
        "completed" if completion.group(1) == "true" else "not_completed"
    ) if completion else "unknown"
    protocol_results[outcome] += 1
    protocol_results_by_model["/".join((
        match.group("lane"), match.group("model"), f"HTTP{status}", outcome
    ))] += 1
    # Reasons are emitted by admission itself. Older entries stay unknown,
    # never guessed from HTTP 200 or successful=false. Bound the vocabulary
    # so provider text cannot enter an aggregate through an unknown field.
    reason_match = re.search(r"\bprotocol_result=([^ ]+)", line[match.end():])
    reason = reason_match.group(1) if reason_match else "unknown"
    if reason not in {
        "completed", "client_disconnect", "capacity", "upstream_error",
        "malformed_event", "inspection_limit", "missing_terminal", "http_error", "protocol_error",
    }:
        reason = "unknown"
    protocol_reasons[reason] += 1
    protocol_reasons_by_model["/".join((
        match.group("lane"), match.group("model"), f"HTTP{status}", reason
    ))] += 1
    if status in {"429", "503"}:
        detail = "/".join(
            (
                match.group("lane"),
                match.group("model"),
                f"HTTP{status}",
                "capacity" if match.group("capacity") == "true" else "noncapacity",
            )
        )
        upstream_429_503_details[detail] += 1
    if match.group("capacity") == "true":
        capacity_statuses[status] += 1
        capacity_lanes[match.group("lane")] += 1
        capacity_models[match.group("model")] += 1

def compact(counter):
    return ",".join(
        f"{key}:{counter[key]}" for key in sorted(counter)
    ) or "none"

print(f"admission-journal=OK upstream_results={upstream_results}")
print(f"admission_lane_rejects_24h={sum(reject_reasons.values())}")
print(f"admission_lane_reject_reasons={compact(reject_reasons)}")
print(f"admission_lane_reject_lanes={compact(reject_lanes)}")
print(f"admission_request_guard_refusals_24h={sum(request_guard_refusals.values())}")
print(f"admission_request_guard_refusal_reasons={compact(request_guard_refusals)}")
print(f"admission_capacity_events_24h={sum(capacity_statuses.values())}")
print(f"admission_capacity_statuses={compact(capacity_statuses)}")
print(f"admission_capacity_lanes={compact(capacity_lanes)}")
print(f"admission_capacity_models={compact(capacity_models)}")
print(f"admission_upstream_429_503_details={compact(upstream_429_503_details)}")
print(f"admission_protocol_results={compact(protocol_results)}")
print(f"admission_protocol_results_by_model={compact(protocol_results_by_model)}")
print(f"admission_protocol_reasons={compact(protocol_reasons)}")
print(f"admission_protocol_reasons_by_model={compact(protocol_reasons_by_model)}")
print(
    "admission-journal-coverage=journalctl_since_24h; aggregate_counts_only; "
    "request_ids_and_client_text_omitted; 429_503_include_capacity_and_noncapacity; "
    "upstream_result_is_authoritative_for_capacity; "
    "request_guard_refusals_separate_maintenance_busy_from_lock_errors; "
    "older_admission_builds_log_only_the_http_request_line; "
    "protocol_completed_requires_successful_true; missing_successful_is_unknown; "
    "not_completed_is_not_necessarily_capacity; protocol_reasons_are_explicit_only; "
    "missing_or_unrecognized_protocol_result_is_unknown; "
    "older_socket_peek_disconnects_may_be_recorded_as_missing_terminal; "
    "older_malformed_event_may_include_inspection_limit"
)
PY
echo "==admission-latency=="
# The nginx log shape separates hops but cannot see the admission queue or
# the upstream first byte. The journal's upstream_result lines carry
# waited_ms (lease queue wait), upstream_header_ms (upstream response
# headers), upstream_first_byte_ms (first upstream payload, excluding
# the downstream SSE heartbeat comments) and first_text_ms (first non-empty
# user-visible text event). The timing fields are metadata only and read na
# before the corresponding telemetry build is deployed.
# Aggregates only: observation, not a gate, and no request is replayed.
python3 - <<'PY'
import json
import re
import subprocess
from pathlib import Path

try:
    completed = subprocess.run(
        ["journalctl", "-u", "cpa-admission", "--since", "24 hours ago", "--no-pager"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
except (OSError, subprocess.TimeoutExpired):
    print("admission-latency=UNAVAILABLE")
    raise SystemExit(0)

if completed.returncode != 0:
    print("admission-latency=UNAVAILABLE")
    raise SystemExit(0)

fields = ("waited_ms", "upstream_header_ms", "upstream_first_byte_ms", "first_text_ms")
samples = {name: [] for name in fields}
unavailable = {name: 0 for name in fields}
total = 0
groups = {}
try:
    lane_config = json.loads(Path('/opt/cliproxyapi/cpa-admission.json').read_text())
    allowed_models = {model for lane in lane_config['lanes'] for model in lane['models']}
    allowed_lanes = {lane['name'] for lane in lane_config['lanes']}
except (OSError, ValueError, KeyError, TypeError):
    allowed_models, allowed_lanes = set(), set()
allowed_lanes.add('passthrough')
for line in completed.stdout.splitlines():
    if "upstream_result" not in line:
        continue
    total += 1
    def field(name):
        match = re.search(rf" {name}=(\S+)", line)
        return match.group(1) if match else ''

    lane = field('lane')
    model = field('model')
    # Client-supplied model names and unknown protocol text must never be echoed.
    lane = lane if lane in allowed_lanes else 'other'
    model = model if model in allowed_models else 'other'
    result = field('protocol_result')
    result = result if result in {
        'completed', 'capacity', 'client_disconnect', 'http_error',
        'upstream_error', 'missing_terminal', 'inspection_limit', 'malformed_event',
    } else 'unknown'
    group = groups.setdefault((lane, model, result), {name: [] for name in fields})
    for name in fields:
        match = re.search(rf" {name}=(\S+)", line)
        value = match.group(1) if match else ""
        try:
            number = int(value)
            if number < 0:
                raise ValueError('negative timing')
            samples[name].append(number)
            group[name].append(number)
        except ValueError:
            unavailable[name] += 1


def quantile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


print(f"latency_upstream_results={total}")
for name in fields:
    values = samples[name]
    if values:
        print(
            f"{name} n={len(values)} na={unavailable[name]} "
            f"p50={quantile(values, 0.5)} p90={quantile(values, 0.9)}"
            f" max={max(values)}"
        )
    else:
        print(f"{name} n=0 na={unavailable[name]}")

# first_text_ms is structurally absent on most traffic, so its population
# percentile reads as a latency claim it cannot support. Measured 2026-11-08
# over 24h: 9248 results, only 908 (9.8%) carried a first-text sample, because
# non-SSE turns and reasoning-only turns never emit visible text. Reporting one
# p90 across both populations answered "how slow is the first token" with a
# number dominated by turns that never had a first token.
#
# Split the metric by whether the turn was ever able to produce one:
#   text_turns      -- sse_text_finish is a text-bearing terminal (stop,
#                      end_turn, tool_use/tool_call after visible text, pending)
#   no_text_turns   -- na / reasoning_only, i.e. no visible text by construction
no_text_shapes = {
    'reasoning_only', 'tool_call', 'tool_calls', 'function_call', 'tool_use',
    'empty_text',
}
text_samples = []
no_text_turns = 0
unknown_turns = 0
completed_turns = 0
for line in completed.stdout.splitlines():
    if "upstream_result" not in line:
        continue
    match = re.search(r" first_text_ms=(\S+)", line)
    try:
        value = int(match.group(1)) if match else None
    except ValueError:
        value = None
    finish_match = re.search(r" sse_text_finish=(\S+)", line)
    finish = finish_match.group(1) if finish_match else "na"
    inspection_match = re.search(r" sse_inspection_complete=(\S+)", line)
    inspection = inspection_match.group(1) if inspection_match else ""
    successful = re.search(r" successful=(true|false)", line)
    protocol = re.search(r" protocol_result=(\S+)", line)
    if not (
        successful
        and successful.group(1) == "true"
        and protocol
        and protocol.group(1) == "completed"
    ):
        continue
    completed_turns += 1
    if value is not None:
        text_samples.append(value)
    elif finish in no_text_shapes or (inspection_match and inspection == "na"):
        no_text_turns += 1
    else:
        unknown_turns += 1

if text_samples:
    print(
        f"first_text_ms_text_turns n={len(text_samples)} "
        f"p50={quantile(text_samples, 0.5)} p90={quantile(text_samples, 0.9)} "
        f"max={max(text_samples)}"
    )
else:
    print("first_text_ms_text_turns n=0")
print(f"first_text_ms_no_text_turns={no_text_turns}")
print(f"first_text_ms_unknown_turns={unknown_turns}")
measured = len(text_samples)
if completed_turns:
    print(
        "first_text_ms_measurable_share_pct="
        f"{measured * 100 // completed_turns}"
    )
for (lane, model, result), metrics in sorted(groups.items()):
    for name, values in metrics.items():
        if values:
            print(
                f"latency_group lane={lane} model={model} result={result} "
                f"metric={name} n={len(values)} "
                f"p50={quantile(values, 0.5)} p90={quantile(values, 0.9)}"
            )
print(
    "admission-latency-coverage=journalctl_since_24h_aggregates_only; "
    "observation_only_not_a_gate_no_threshold_yet; "
    "timing_fields_read_na_before_their_telemetry_build; "
    "first_byte_ms_excludes_downstream_sse_heartbeat; "
    "first_text_ms_is_first_nonempty_text_event_not_output_tokens_per_second; "
    "first_text_ms_text_turns contains only numeric first-text samples; "
    "first_text_ms_no_text_turns counts tool/reasoning/empty/non-SSE turns "
    "without fabricating a latency sample; first_text_ms_unknown_turns counts "
    "unclassified absence; the split covers only successful completed turns; "
    "first_text_ms_measurable_share_pct states the "
    "support; groups_allowlist_admission_models_other_includes_passthrough"
)
PY
echo "==lane-hold=="
# Durable admission holds live in /var/lib/cpa-admission/*-risk.json, and the
# 2026-10-20 chatgpt unverified_request and workbuddy 14003 latches were both
# discovered from user-reported symptoms because no probe read these files.
# A CONFIGURED lane holding a durable risk fails the strict gate. A retired
# lane's state file (claude-oauth) is reported informationally only: its stale
# hold_reason is an inert tombstone, and deleting it would crash-loop a future
# re-attach because the admission loader has no missing-file guard. not_before
# without hold_reason is the cooldown ladder's persisted mirror, not a hold.
#
# The risk file is a write-ahead marker: admission persists
# `hold_reason=unverified_request` before every upstream request and rewrites it
# to null once the lane drains. Reading the file alone therefore reports HELD
# for ordinary in-flight traffic (observed 2026-10-22: strict doctor failed
# `lane-hold` while /healthz reported hold_reason=null). The running snapshot is
# authoritative for the current process. Since 2026-10-31 the loader clears a
# stale marker at startup into one bounded verification window, so a leftover
# marker only means a request was in flight within the last seconds; genuine
# risk reasons still latch and keep the file authoritative when /healthz is
# unreachable (crash-latch detection must still fail closed).
python3 - "$DIR" "/var/lib/cpa-admission" <<'PY'
import json
import sys
import time
import urllib.request
from pathlib import Path

STATE_FILES = {
    "chatgpt-oauth": "chatgpt-risk.json",
    "workbuddy-oauth": "workbuddy-risk.json",
    "traework-oauth": "traework-risk.json",
    "antigravity-oauth": "antigravity-risk.json",
    "zcode-start-plan": "zcode-start-plan-risk.json",
    "claude-oauth": "claude-risk.json",
}

try:
    config = json.loads(
        (Path(sys.argv[1]) / "cpa-admission.json").read_text(encoding="utf-8")
    )
    configured = {lane.get("name") for lane in config.get("lanes", [])}
except (OSError, ValueError):
    print("lane-hold-config=UNREADABLE")
    raise SystemExit(1)

healthz_url = (
    sys.argv[3] if len(sys.argv) > 3 else "http://127.0.0.1:8318/healthz"
)
running = {}
try:
    with urllib.request.urlopen(healthz_url, timeout=2) as response:
        payload = json.load(response)
    lanes = payload.get("lanes")
    if isinstance(lanes, dict):
        running = lanes
except Exception:
    running = {}

state_dir = Path(sys.argv[2])
held = []
for lane, filename in STATE_FILES.items():
    try:
        state = json.loads((state_dir / filename).read_text(encoding="utf-8"))
        hold = state["hold_reason"]
        not_before = float(state["not_before"])
    except (OSError, ValueError, KeyError, TypeError):
        print(f"lane-hold-{lane}=UNREADABLE")
        if lane in configured:
            held.append(f"{lane}:state-unreadable")
        else:
            print(f"lane-hold-{lane}-note=unconfigured-state-unreadable")
        continue
    entry = running.get(lane)
    live = entry.get("state") if isinstance(entry, dict) else None
    if isinstance(live, dict):
        live_hold = live.get("hold_reason")
        try:
            inflight = int(live.get("inflight") or 0)
        except (TypeError, ValueError):
            inflight = 0
        try:
            remaining = int(live.get("cooldown_remaining") or 0)
        except (TypeError, ValueError):
            remaining = 0
        if live_hold:
            print(f"lane-hold-{lane}=HELD reason={live_hold}")
            if lane in configured:
                held.append(f"{lane}:{live_hold}")
            else:
                print(f"lane-hold-{lane}-note=unconfigured-tombstone-inert")
            continue
        if hold == "unverified_request":
            if inflight > 0:
                print(
                    f"lane-hold-{lane}=OPEN "
                    f"note=write_ahead_inflight={inflight}"
                )
            else:
                print(
                    f"lane-hold-{lane}=OPEN "
                    "note=stale_write_ahead_marker"
                )
            continue
        if hold:
            # Disk carries a durable reason the running process does not hold.
            # That is drift or an out-of-band edit; keep the gate fail-closed.
            print(f"lane-hold-{lane}=HELD reason={hold} note=disk_only")
            if lane in configured:
                held.append(f"{lane}:{hold}")
            else:
                print(f"lane-hold-{lane}-note=unconfigured-tombstone-inert")
            continue
        mirror = f" cooldown_mirror_s={remaining}" if remaining else ""
        print(f"lane-hold-{lane}=OPEN{mirror}")
        continue
    if hold:
        print(f"lane-hold-{lane}=HELD reason={hold}")
        if lane in configured:
            held.append(f"{lane}:{hold}")
        else:
            print(f"lane-hold-{lane}-note=unconfigured-tombstone-inert")
    else:
        remaining = max(0, int(not_before - time.time()))
        mirror = f" cooldown_mirror_s={remaining}" if remaining else ""
        print(f"lane-hold-{lane}=OPEN{mirror}")

if held:
    print("lane-hold=HELD " + ",".join(held))
    raise SystemExit(1)
print("lane-hold=OK")
print(
    "lane-hold-coverage=state_files_cover_all_durable_oauth_lanes; "
    "zhipu-coding-plan_has_no_durable_state; "
    "not_before_without_hold_reason_is_cooldown_mirror_not_a_hold; "
    "running_healthz_is_authoritative_for_live_hold; "
    "disk_unverified_request_is_write_ahead_while_inflight"
)
PY
LANE_HOLD_RC=$?
if [ "$LANE_HOLD_RC" -ne 0 ]; then mark_fail lane-hold; fi
echo "==workbuddy-version=="
# The plugin version is visible only in its runtime registration line. Pin it
# explicitly so a partial plugin swap or a stale .so cannot remain green while
# the host module contract has already moved.
if [ -f /etc/cliproxyapi-aliyun-cn.env ]; then
  echo "workbuddy-version=delegated-to-aliyun"
elif sh -c "$WORKBUDDY_VERSION_CHECK"; then
  :
else
  mark_fail workbuddy-version
fi
echo "==workbuddy-config=="
# The 2026-10-24 panel incident proved that PUT management config calls
# replace a whole plugin section, and the config differ never covers
# plugins.*, so a partial panel form silently drops keys with no change-log
# trace. 2026-11-17 luode0320 cutover: the single mmqz "workbuddy" section
# became workbuddy-provider (CN) + workbuddy-ai-provider (INTL). The client
# surface rides on the host-level fork-alias bridge and the per-provider
# oauth-excluded-models narrowing; the ==client-model-catalog== gate proves
# the actual surface, this gate pins the deployed policy directly: the
# legacy section must be gone, the luode default-on loops stay explicitly
# off, the INTL plugin stays disabled with keepalive off, and the alias
# bridge entries the admission lane entry points depend on must exist.
INTL_DISABLED_EXPECTED=$(python3 "$DIR/cpa_policy.py" count-intl-disabled "$DIR/auth" 2>/dev/null || true)
python3 - "$DIR/config.yaml" "$DIR/auth" "$WORKBUDDY_INTL_PREFIX" "$INTL_DISABLED_EXPECTED" <<'PY'
import glob
import json
import os
import sys
import yaml
from pathlib import Path

try:
    config = yaml.safe_load(Path(sys.argv[1]).read_text(encoding="utf-8"))
except Exception as exc:
    print("workbuddy-config=UNREADABLE exc=" + type(exc).__name__)
    raise SystemExit(1)

# The expected INTL disabled-credential count comes from cpa_policy, the same
# counter the apply uses as its precondition, so a partial projection cannot
# satisfy one and fail the other. Passed in by the caller as argv[4]; an empty
# value means the projected cpa_policy predates the counter, which degrades the
# guard to a readout instead of failing a healthy closed-dark host.
try:
    INTL_DISABLED_EXPECTED = (
        int(sys.argv[4]) if len(sys.argv) > 4 and sys.argv[4] != "" else None
    )
except ValueError:
    INTL_DISABLED_EXPECTED = None
auth_dir_arg = sys.argv[2]


def read_auth_disabled(path):
    """True only for a well-formed auth file that sets disabled: true."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return False
    return isinstance(payload, dict) and payload.get("disabled") is True


plugins = config.get("plugins") if isinstance(config, dict) else None
configs = plugins.get("configs") if isinstance(plugins, dict) else None
if not isinstance(configs, dict):
    print("workbuddy-config=UNREADABLE note=plugins_configs_missing")
    raise SystemExit(1)
if "workbuddy" in configs:
    print("workbuddy-config=DRIFT note=legacy_workbuddy_section_present")
    raise SystemExit(1)
section = configs.get("workbuddy-provider")
intl_section = configs.get("workbuddy-ai-provider")
if not isinstance(section, dict) or not section.get("enabled"):
    print("workbuddy-config=DISABLED note=gate_applies_only_when_enabled")
    raise SystemExit(0)

SWITCHES = (
    ("checkin_auto", True),
    ("growth_auto", False),
    ("lifecycle_auto", False),
    ("token_keepalive", False),
    ("rotation_enabled", False),
)
drift = []
mode = section.get("scheduler_mode")
if mode == "session":
    print("workbuddy-scheduler_mode=session")
else:
    mode_state = "absent" if "scheduler_mode" not in section else "unexpected"
    drift.append(f"scheduler_mode:{mode_state}")
    print(f"workbuddy-scheduler_mode={mode_state.upper()} expected=session")

retry_on_4xx = section.get("retry_on_4xx")
if type(retry_on_4xx) is int and retry_on_4xx == 0:
    print("workbuddy-retry_on_4xx=0")
else:
    retry_state = "absent" if "retry_on_4xx" not in section else "unexpected"
    drift.append(f"retry_on_4xx:{retry_state}")
    print(f"workbuddy-retry_on_4xx={retry_state.upper()} expected=0")

for key, expected in SWITCHES:
    if key not in section:
        drift.append(f"{key}:absent")
        print(f"workbuddy-{key}=ABSENT expected={str(expected).lower()}")
        continue
    value = section.get(key)
    if not isinstance(value, bool):
        drift.append(f"{key}:non-bool")
        print(f"workbuddy-{key}=NON_BOOL expected={str(expected).lower()}")
        continue
    print(f"workbuddy-{key}={str(value).lower()}")
    if value != expected:
        drift.append(f"{key}:{str(value).lower()}")

# 2026-11-26: workbuddy-ai-provider (INTL) is formally uninstalled/retired.
# Config sections under plugins.configs, oauth.model-alias, oauth.excluded-models,
# and oauth.settings must be absent while the preserved auth files stay disabled.
if isinstance(intl_section, dict):
    drift.append("intl_plugin:config_present")
    print("workbuddy-intl-plugin=PRESENT expected=absent note=uninstalled_20261126")
else:
    print("workbuddy-intl-plugin=absent note=uninstalled_20261126")

# The deployed config carries the bridge inside the oauth: block
# (oauth.model-alias); the top-level spelling is a legacy fallback.
alias_map = None
oauth_block = config.get("oauth") if isinstance(config, dict) else None
if isinstance(oauth_block, dict) and isinstance(oauth_block.get("model-alias"), dict):
    alias_map = oauth_block.get("model-alias")
elif isinstance(config, dict) and isinstance(config.get("oauth-model-alias"), dict):
    alias_map = config.get("oauth-model-alias")
if isinstance(alias_map, dict) and "workbuddy-ai-provider" in alias_map:
    drift.append("oauth_model_alias:workbuddy-ai-provider_present")
    print("workbuddy-intl-alias=PRESENT expected=absent")
else:
    print("workbuddy-intl-alias=absent")
if isinstance(alias_map, dict) and "workbuddy" in alias_map:
    drift.append("oauth_model_alias:legacy_workbuddy_channel_present")
    print("workbuddy-alias-legacy-channel=PRESENT note=remove")

excluded = None
if isinstance(oauth_block, dict) and isinstance(oauth_block.get("excluded-models"), dict):
    excluded = oauth_block.get("excluded-models")
elif isinstance(config, dict) and isinstance(config.get("oauth-excluded-models"), dict):
    excluded = config.get("oauth-excluded-models")
lst = excluded.get("workbuddy-provider") if isinstance(excluded, dict) else None
if isinstance(lst, list) and lst:
    print(f"workbuddy-excluded-workbuddy-provider=PRESENT n={len(lst)}")
else:
    drift.append("oauth_excluded_models:workbuddy-provider")
    print("workbuddy-excluded-workbuddy-provider=ABSENT note=realm_discovery_reopened")
if isinstance(excluded, dict) and "workbuddy-ai-provider" in excluded:
    drift.append("oauth_excluded_models:workbuddy-ai-provider_present")
    print("workbuddy-excluded-workbuddy-ai-provider=PRESENT expected=absent")
else:
    print("workbuddy-excluded-workbuddy-ai-provider=absent")
settings_block = oauth_block.get("settings") if isinstance(oauth_block, dict) else None
if isinstance(settings_block, dict) and "workbuddy-ai-provider" in settings_block:
    drift.append("oauth_settings:workbuddy-ai-provider_present")
    print("workbuddy-intl-settings=PRESENT expected=absent")
else:
    print("workbuddy-intl-settings=absent")

# 2026-11-20 CN-lane protection. The INTL plugin is closed dark, but its seven
# auth files stayed enabled and the plugin's periodic credit sweep kept reading
# them; an exhausted balance answers a bare 429 (measured six times in the 24h
# window) while the CN lane is the one every client actually uses. The lane
# stays closed by keeping those files disabled: the credential is preserved
# (only `disabled` flips, refresh material untouched) and a plugin that starts
# routing them again is then a visible drift instead of a silent reopen.
#
# Before the first projection the host legitimately has zero disabled files.
# Failing then would block the reviewed deploy transaction that creates them
# (its precondition is a clean strict doctor), so an unprojected expectation
# degrades to a readout. Partial application still fails: once any file is
# disabled the expectation is live and the remaining enabled files are drift.
intl_auth_files = sorted(
    glob.glob(os.path.join(auth_dir_arg, sys.argv[3] + "*.json"))
)
intl_disabled = [path for path in intl_auth_files if read_auth_disabled(path)]
intl_enabled = [
    os.path.basename(path) for path in intl_auth_files if not read_auth_disabled(path)
]
print(
    f"workbuddy-intl-auth-files={len(intl_auth_files)} "
    f"disabled={len(intl_disabled)} enabled={len(intl_enabled)}"
)
if INTL_DISABLED_EXPECTED is None:
    print(
        "workbuddy-intl-auth-disabled-guard=READOUT_ONLY expected=unknown "
        "note=projected_policy_has_no_intl_counter"
    )
elif len(intl_disabled) < INTL_DISABLED_EXPECTED:
    print(
        "workbuddy-intl-auth-disabled-guard=READOUT_ONLY "
        f"expected={INTL_DISABLED_EXPECTED} disabled={len(intl_disabled)} "
        "note=expectation_not_projected_yet"
    )
else:
    print(
        f"workbuddy-intl-auth-disabled-guard=armed expected={INTL_DISABLED_EXPECTED}"
    )
    for name in intl_enabled:
        drift.append(f"intl_auth_enabled:{name}")
    if intl_enabled:
        print(
            "workbuddy-intl-auth-enabled=PRESENT "
            + ",".join(intl_enabled)
            + " note=clone_realm_can_be_routed"
        )
    else:
        print("workbuddy-intl-auth-enabled=none")

if drift:
    print("workbuddy-config=DRIFT " + ",".join(drift))
    raise SystemExit(1)
print("workbuddy-config=OK")
print(
    "workbuddy-config-coverage=legacy_section_absent; "
    "luode_switches_checkin_on_growth_lifecycle_keepalive_rotation_off; "
    "scheduler_mode_session; intl_plugin_disabled_closed_dark_20261117; "
    "alias_bridge_deepseek_intl_only_hy4flash_free_bare; "
    "legacy_alias_channel_absent; "
    "excluded_surface_present_both_providers; "
    "surface_value_enforced_by_client_model_catalog_gate_not_here"
)
PY
WORKBUDDY_CONFIG_RC=$?
if [ "$WORKBUDDY_CONFIG_RC" -ne 0 ]; then mark_fail workbuddy-config; fi
echo "==model-substitution=="
# CLIProxyAPI >= v7.3.8 warns "codex executor: upstream served model %q for
# requested model %q (auth_index=%s)" on silent model substitution. Since
# v8.0.3x (usage_helpers.go) one warn is emitted per substituted request (the
# old per credential/model 10min throttle is gone), so the 7d count tracks
# request volume; spread is judged on the per-pair breakdown below. Only the
# quoted model names are kept; log lines and auth_index stay out of the
# doctor output.
# The official image tag ends at vX.Y.Z; the fork image carries a suffix
# (2026-11-09: cli-proxy-api-fork:v8.0.61-gemini-raw). Anchoring the version at
# the end of the tag therefore parsed NOTHING for the fork and silently skipped
# this whole section, so model_substitution reported UNAVAILABLE_VERSION and the
# silent-downgrade observation had a blind spot exactly while the fork was
# serving. Match the version anywhere after the last colon instead, and keep the
# optional @sha256 suffix. A tag with no parsable version still reports
# UNAVAILABLE_VERSION rather than guessing a version.
RUNNING_CPA_TAG=$(docker inspect --format '{{.Config.Image}}' cli-proxy-api 2>/dev/null | sed -nE 's#.*:(v[0-9]+\.[0-9]+\.[0-9]+).*$#\1#p')
RUNNING_CPA_IMAGE_RAW=$(docker inspect --format '{{.Config.Image}}' cli-proxy-api 2>/dev/null || true)
if [ -z "$RUNNING_CPA_TAG" ] && [ -n "$RUNNING_CPA_IMAGE_RAW" ]; then
  # Never echo the full reference if it could carry a registry path with
  # credentials; only the last path segment matters here.
  echo "cpa_image_tag_unparsed=${RUNNING_CPA_IMAGE_RAW##*/}"
fi
if [ -n "$RUNNING_CPA_TAG" ] && [ "$(printf '%s\n' 'v7.3.8' "$RUNNING_CPA_TAG" | sort -V | head -n 1)" = 'v7.3.8' ]; then
  SUBST_TMP="$DIAGNOSTIC_DIR/cpa-doctor-subst-7d.log"
  docker logs --since 168h cli-proxy-api 2>&1 | grep 'upstream served model' > "$SUBST_TMP" || true
  SUBSTITUTIONS_7D=$(wc -l < "$SUBST_TMP")
  echo "model_substitution_warnings_7d=$SUBSTITUTIONS_7D"
  SUBST_PAIRS_TMP="$DIAGNOSTIC_DIR/cpa-doctor-subst-pairs-7d.log"
  awk -F'"' 'NF >= 4 && $2 != "" { print $2 " <== " $4 }' "$SUBST_TMP" | sort -u > "$SUBST_PAIRS_TMP"
  SUBST_PAIRS=$(wc -l < "$SUBST_PAIRS_TMP")
  echo "model_substitution_distinct_pairs=$SUBST_PAIRS"
  awk -F'"' 'NF >= 4 && $2 != "" { print $2 " <== " $4 }' "$SUBST_TMP" | sort | uniq -c | sort -rn | head -n 8 | awk '{ count = $1; $1 = ""; printf "model_substitution_pair=%s%s\n", count, $0 }'
  # These pairs match _PROVIDER_MODEL_ALIASES in scripts/cpa_cache_reset_probe.py:
  # Antigravity splits the requested thinking suffix (-low/-medium/-high/-xhigh,
  # including v8.1.2 ThinkingGroups routing via SetAttemptModel) into thinkingLevel and
  # echoes the upstream base modelVersion (or -n / -control / -trial suffix;
  # v8.0.80 renamed the flash echo slug from -n to -control). The glm pairs
  # (reviewed 2026-12-24) are the CN delegation echo: bwg's workbuddy/traework
  # lanes forward -wb/-trae-suffixed requests to the Aliyun CN plugins, whose
  # upstream echoes the base model name; 7d latency/throughput parity with the
  # wb baseline. Keep recognizing the reviewed pairs for attribution while
  # still surfacing WARN_SUBSTITUTION_REVIEWED_PAIR for operator awareness.
  KNOWN_NAME_VARIANT_PATTERN='gemini-3\.8-flash(-n|-control)? <== gemini-3\.8-flash-(minimal|low|medium|high)|gemini-4-hydrogen <== gemini-4-hydrogen-(low|medium|high|xhigh)|gemini-4-carbon <== gemini-4-carbon-(low|medium|high)|gemini-4-argon(-trial)? <== gemini-4-argon-(low|medium|high)|gemini-4-neon <== gemini-4-neon-(low|medium|high|xhigh)|glm-5\.3-flash <== glm-5\.3-flash-trae|glm-5\.3-flash <== glm-5\.3-flash-wb|deepseek-v4\.1-flash <== deepseek-v4\.1-flash-wb|deepseek-v4\.1-flash <== deepseek-v4\.1-flash-trae|kimi-k3\.2-flash <== kimi-k3\.2-flash-(wb|trae)|minimax-m3\.1-flash <== minimax-m3\.1-flash-(wb|trae)'
  KNOWN_SUBST_PAIRS=$(grep -E -x -c "$KNOWN_NAME_VARIANT_PATTERN" "$SUBST_PAIRS_TMP" 2>/dev/null || true)
  UNKNOWN_SUBST_PAIRS=$((SUBST_PAIRS - KNOWN_SUBST_PAIRS))
  echo "model_substitution_known_name_variant_pairs=$KNOWN_SUBST_PAIRS"
  echo "model_substitution_unknown_pairs=$UNKNOWN_SUBST_PAIRS"
  # A recognized pair is not evidence that the requested and served models are
  # quality-equivalent. Coverage is useful for describing how widespread the
  # substitution is, but it cannot distinguish a label echo from a tier
  # fallback. Keep this as an observation rather than a strict gate.
  # Denominator is antigravity-served requests only. Counting every provider
  # would divide the warning count by unrelated traffic and report a meaningless
  # ratio (measured: 886 warnings / 3741 all-provider requests = 23%).
  SUBST_REQUESTS_TMP="$DIAGNOSTIC_DIR/cpa-doctor-subst-requests-7d.log"
  docker logs --since 168h cli-proxy-api 2>&1 \
    | grep 'session-affinity' | grep -c 'auth=antigravity-' > "$SUBST_REQUESTS_TMP" 2>/dev/null || true
  SUBST_REQUESTS=$(head -n 1 "$SUBST_REQUESTS_TMP" 2>/dev/null || echo 0)
  rm -f "$SUBST_REQUESTS_TMP"
  if [ "${SUBST_REQUESTS:-0}" -gt 0 ] 2>/dev/null; then
    SUBST_COVERAGE_PCT=$(( SUBSTITUTIONS_7D * 100 / SUBST_REQUESTS ))
    echo "model_substitution_coverage_pct_of_lane_requests=$SUBST_COVERAGE_PCT"
    echo "model_substitution_lane_requests_7d=$SUBST_REQUESTS"
  else
    echo "model_substitution_coverage_pct_of_lane_requests=unavailable"
  fi
  rm -f "$SUBST_TMP"
  rm -f "$SUBST_PAIRS_TMP"
  if [ "$SUBSTITUTIONS_7D" -gt 5 ] 2>/dev/null; then
    # Not a gate, but warrants manual review: with per-request emission a high
    # count alone does not mean spread. Any occurrence of the reviewed
    # Antigravity high-to-n pair is also review-worthy, even if it is the only
    # pair and appears on every request.
    if [ "$UNKNOWN_SUBST_PAIRS" -eq 0 ] 2>/dev/null && [ "$KNOWN_SUBST_PAIRS" -gt 0 ] 2>/dev/null; then
      echo "model_substitution=WARN_SUBSTITUTION_REVIEWED_PAIR"
    else
      echo "model_substitution=WARN_SUBSTITUTION_ELEVATED"
    fi
  elif [ "$SUBSTITUTIONS_7D" -gt 0 ] 2>/dev/null; then
    if [ "$UNKNOWN_SUBST_PAIRS" -eq 0 ] 2>/dev/null && [ "$KNOWN_SUBST_PAIRS" -gt 0 ] 2>/dev/null; then
      echo "model_substitution=WARN_SUBSTITUTION_REVIEWED_PAIR"
    else
      echo "model_substitution=WARN_SUBSTITUTION_OBSERVED"
    fi
  else
    echo "model_substitution=OK"
  fi
else
  echo "model_substitution_warnings_7d=unavailable"
  echo "model_substitution=UNAVAILABLE_VERSION"
fi
echo "model_substitution_coverage=retained container logs only; container recreation resets coverage; current runtime emits per-request warnings so counts track request volume; zero warnings do not prove absence over a full 7d window; judge spread via model_substitution_distinct_pairs and model_substitution_pair lines; high coverage describes substitution frequency but cannot establish name equivalence or output quality; the reviewed Antigravity high-to-n pair remains a review warning; OAuth quality probes require separate admission; observation only, not a strict gate"
echo "==tls-cert=="
# 2026-10-13 incident: the vasma fork's RenewTLS renews on the literal day of
# expiry, so its heartbeat stays green while the gateway cert ages into a
# multi-hour TLS outage window. Gate on the served cert's remaining validity
# instead of renewal exit codes; 7 days leaves two wrapper cycles of slack.
TLS_CERT_FILE="/etc/v2ray-agent/tls/fq.sciman.top.crt"
TLS_CERT_END="$(openssl x509 -enddate -noout -in "$TLS_CERT_FILE" 2>/dev/null | cut -d= -f2)"
if [ -n "$TLS_CERT_END" ] && TLS_CERT_END_EPOCH="$(date -d "$TLS_CERT_END" +%s 2>/dev/null)"; then
  TLS_CERT_DAYS_LEFT=$(( ( TLS_CERT_END_EPOCH - $(date +%s) ) / 86400 ))
  echo "gateway_tls_cert_days_left=$TLS_CERT_DAYS_LEFT"
  if [ "$TLS_CERT_DAYS_LEFT" -ge 7 ]; then
    echo tls-cert=OK
  else
    echo tls-cert=EXPIRING
    mark_fail tls-cert
  fi
else
  echo tls-cert=UNREADABLE
  mark_fail tls-cert
fi
echo "==credential-ban-signals=="
# Per-credential ban evidence. The oauth-monitor section above only reads the
# Codex expiry file and container-level refresh failures, so a credential that
# comes back 401/403 or "account restricted" was invisible unless the whole
# provider was down. CPA labels every failed upstream attempt with
# "auth_file=<credential file>" (conductor_execution.go), which is the only
# per-account attribution available without reading credentials.
#
# Observation only, never a gate: a ban wave is an external event, and a doctor
# that failed closed on it would block every unrelated projection. What it must
# do is make the attribution visible in one place, so "which account is dead"
# is answered by the gate instead of by grepping 168h of container logs.
#
# docker keeps a container's log only until the next recreate, which used to
# reset this window to the container's age (three recreates in one day left
# 47 minutes of a 7-day window). Every recreate path now copies the outgoing
# container's signal lines into CPA_BAN_LEDGER_DIR first, one file per
# container id; see harvest_credential_ban_signals in cpa-auto-update.sh.
# The two patterns below are pinned identical to that harvester by test.
CPA_BAN_LEDGER_DIR="${CPA_BAN_LEDGER_DIR:-/var/lib/vps-ssh-launcher/credential-ban-ledger}"
CPA_BAN_SIGNAL_PATTERN='invalid_grant|invalidated oauth token|TOS_VIOLATION|PERMISSION_DENIED|11140|account[ _](has[ _]been[ _])?(suspended|disabled|deactivated|restricted)|insufficient_quota|6008'
CPA_WB_PROBE_401_PATTERN='\[workbuddy\].*failover probe failed.*HTTP 401'
# The live container log plus every harvested line still inside the window.
# Harvested lines carry docker's own -t timestamp, so one 168h cutoff covers
# both halves; live lines have no prefix and always pass the awk filter.
cpa_ban_evidence_168h() {
  local cutoff
  cutoff="$(date -u -d '168 hours ago' +%Y-%m-%dT%H:%M:%S)"
  {
    docker logs --since 168h "$1" 2>&1 || true
    if [ -d "$CPA_BAN_LEDGER_DIR" ]; then
      find "$CPA_BAN_LEDGER_DIR" -maxdepth 1 -type f -name '*.log' -exec cat {} + 2>/dev/null \
        | awk -v cutoff="$cutoff" '$0 !~ /^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T/ || substr($0, 1, 19) >= cutoff' \
        || true
    fi
  }
}
BAN_TMP="$DIAGNOSTIC_DIR/cpa-doctor-ban-7d.log"
cpa_ban_evidence_168h cli-proxy-api \
  | grep -E 'auth_file=' \
  | grep -iE "$CPA_BAN_SIGNAL_PATTERN" \
  > "$BAN_TMP" 2>/dev/null || true
BAN_SIGNALS_7D=$(wc -l < "$BAN_TMP")
echo "credential_ban_signals_7d=$BAN_SIGNALS_7D"
# Credential files are named after the account, so the printed label is
# sha256[:8] of the auth file name -- the same hash the oauth-monitor
# section uses for its labels. Per-credential attribution survives (a
# distinct hash still answers "which account is dead", and the hash maps
# back to the account through the oauth-monitor section); the account
# email itself never reaches the doctor output.
python3 - "$BAN_TMP" <<'PY' | sort | uniq -c | sort -rn | head -n 8 | awk '{ count = $1; $1 = ""; printf "credential_ban_signal=%s x%s\n", count, $0 }'
from hashlib import sha256
import sys

for line in open(sys.argv[1], encoding="utf-8", errors="replace"):
    label = ""
    for token in line.split():
        if token.startswith("auth_file="):
            label = token[len("auth_file="):]
    if label:
        print(sha256(label.encode()).hexdigest()[:8])
PY
BAN_DISTINCT=$(awk '{
  label = ""
  for (i = 1; i <= NF; i++) { if ($i ~ /^auth_file=/) { label = substr($i, 11) } }
  if (label != "") { print label }
}' "$BAN_TMP" | sort -u | wc -l)
echo "credential_ban_distinct_credentials=$BAN_DISTINCT"
# Which signal kinds actually fired, so an operator knows whether to re-login
# (invalid_grant) or to stop and appeal (TOS/account restricted).
for marker in invalid_grant "invalidated oauth token" TOS_VIOLATION PERMISSION_DENIED 11140 insufficient_quota 6008; do
  marker_count=$(grep -ci -- "$marker" "$BAN_TMP" 2>/dev/null || true)
  marker_label="${marker// /_}"
  echo "credential_ban_kind=$marker_label n=${marker_count:-0}"
done
rm -f "$BAN_TMP"
echo "credential_ban_ledger_files=$(find "$CPA_BAN_LEDGER_DIR" -maxdepth 1 -type f -name '*.log' 2>/dev/null | wc -l)"
# Observation-only: surface dead/disabled WorkBuddy credentials that the plugin
# failover probe keeps hitting with HTTP 401 every 10 minutes.
WB_PROBE_401_TMP="$DIAGNOSTIC_DIR/cpa-doctor-wb-probe-401-7d.log"
cpa_ban_evidence_168h cli-proxy-api \
  | grep -iE "$CPA_WB_PROBE_401_PATTERN" \
  > "$WB_PROBE_401_TMP" 2>/dev/null || true
WB_PROBE_401_7D=$(wc -l < "$WB_PROBE_401_TMP")
WB_PROBE_401_AUTHS=$(awk '{
  for (i = 1; i <= NF; i++) {
    if ($i ~ /^auth=/) { print substr($i, 6) }
  }
}' "$WB_PROBE_401_TMP" | sort -u | wc -l)
rm -f "$WB_PROBE_401_TMP"
echo "workbuddy_failover_probe_401_7d=$WB_PROBE_401_7D"
echo "workbuddy_failover_probe_401_auths_7d=$WB_PROBE_401_AUTHS"
echo "credential_ban_coverage=retained container logs (168h) plus the lines each container recreate harvested from the outgoing container (credential-ban-ledger, pruned after 8 days); this is an observation, not a gate; labels are sha256[:8] of the auth file name matching the oauth-monitor section; a nonzero count means inspect the matching credential and the provider console before spending more quota on it"

echo "==model-substitution-by-credential=="
# The model-substitution section above counts pairs, which hides WHICH account
# is being degraded. On 2026-11-08 all 525 antigravity substitutions resolved to
# one auth_index, i.e. one credential was being served the degraded model while
# the pool looked healthy in aggregate. Same data, attributed.
SUBST_ALL_TMP="$DIAGNOSTIC_DIR/cpa-doctor-subst-all-7d.log"
docker logs --since 168h cli-proxy-api 2>&1 | grep 'upstream served model' > "$SUBST_ALL_TMP" 2>/dev/null || true
# The auth_index sits inside parentheses -- "(auth_index=a64956265d0f4506)" --
# so the token has to be stripped of both before it is used as a key.
awk '{
  idx = ""
  for (i = 1; i <= NF; i++) {
    token = $i
    gsub(/[()]/, "", token)
    if (token ~ /^auth_index=/) { idx = substr(token, 12) }
  }
  match($0, /served model "[^"]+" for requested model "[^"]+"/)
  if (idx != "" && RSTART > 0) {
    pair = substr($0, RSTART + 14, RLENGTH - 14)
    gsub(/"/, "", pair)
    print idx " " pair
  }
}' "$SUBST_ALL_TMP" | sort | uniq -c | sort -rn | head -n 6 \
  | awk '{ count = $1; $1 = ""; printf "model_substitution_credential=%s x%s\n", count, $0 }'
SUBST_CREDENTIALS=$(awk '{
  for (i = 1; i <= NF; i++) {
    token = $i
    gsub(/[()]/, "", token)
    if (token ~ /^auth_index=/) { print substr(token, 12) }
  }
}' "$SUBST_ALL_TMP" | sort -u | wc -l)
echo "model_substitution_distinct_credentials=$SUBST_CREDENTIALS"
rm -f "$SUBST_ALL_TMP"
echo "model_substitution_credential_coverage=retained container logs only (168h); concentration on one credential identifies the observed warning scope only; aliases, sample size and retained-log coverage must be checked; neither account degradation nor pool-wide quality is established"

echo "==syntax=="
if bash -n "$DIR/auto-update.sh"; then echo updater=OK; else mark_fail updater; fi
if python3 -m py_compile "$DIR/cpa-health.py"; then echo health=OK; else mark_fail health; fi
if python3 -m py_compile "$DIR/cpa_health_runtime.py"; then echo health_runtime=OK; else mark_fail health_runtime; fi
if python3 -m py_compile "$DIR/cpa_policy.py"; then echo policy=OK; else mark_fail policy; fi
if python3 -m py_compile "$DIR/cpa-admission.py"; then echo admission=OK; else mark_fail admission; fi
if docker compose -f "$DIR/compose.yml" config --quiet; then echo compose=OK; else mark_fail compose; fi
if nginx -t >"$DIAGNOSTIC_DIR/cpa-doctor-nginx-test.log" 2>&1; then
  tail -n 2 "$DIAGNOSTIC_DIR/cpa-doctor-nginx-test.log"
  echo nginx-syntax=OK
else
  tail -n 5 "$DIAGNOSTIC_DIR/cpa-doctor-nginx-test.log"
  mark_fail nginx-syntax
fi
rm -f "$DIAGNOSTIC_DIR/cpa-doctor-nginx-test.log"
if [ "$STRICT" = "1" ] && [ "$DOCTOR_FAILED" -ne 0 ]; then
  echo "DOCTOR_CONTRACT_FAILED"
  exit 1
fi
if [ "$STRICT" = "1" ]; then
  echo "DOCTOR_CONTRACT_OK"
elif [ "$DOCTOR_FAILED" -ne 0 ]; then
  # Observe mode never exits non-zero, but a failing observe run must not be
  # readable as a clean contract: give it its own negative verdict marker.
  echo "DOCTOR_CONTRACT_OBSERVE_FAILED"
else
  echo "DOCTOR_CONTRACT_OBSERVE_OK"
fi
