#requires -Version 7
[CmdletBinding()]
param(
  [string]$Profile = "aliyun",
  [string]$Config = "",
  [switch]$Apply,
  [switch]$Observe,
  # -Apply only: project the standalone keepalive helper + cron without
  # recreating the CPA container (the helper is a cron script; nothing it does
  # needs a gateway restart, and a restart would drop in-flight streams and any
  # pending OAuth login state).
  [switch]$KeepaliveOnly,
  [int]$CommandTimeout = 180
)

$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = (Resolve-Path (Join-Path $scriptDir "..")).Path
. (Join-Path $scriptDir "lib\project_environment.ps1")

if ($Apply -and $Observe) {
  throw "Choose either -Apply or -Observe, not both."
}
if ($KeepaliveOnly -and -not $Apply) {
  throw "-KeepaliveOnly requires -Apply."
}
if (-not $Apply -and -not $Observe) {
  $Observe = $true
}

Initialize-WindowsProcessEnvironment
$script:Python = Resolve-ProjectPython -ProjectRoot $repoRoot -AllowPyLauncher

function Get-RepoFileInfo {
  param([Parameter(Mandatory = $true)][string]$RelPath)
  $full = Join-Path $repoRoot $RelPath
  if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
    throw "Required source missing: $RelPath"
  }
  $bytes = [IO.File]::ReadAllBytes($full)
  $sha = [BitConverter]::ToString(
    [Security.Cryptography.SHA256]::HashData($bytes)
  ).Replace("-", "").ToLowerInvariant()
  return @{
    Path = $full
    Base64 = [Convert]::ToBase64String($bytes)
    Sha256 = $sha
  }
}

$admPy = Get-RepoFileInfo "scripts/remote/cpa-admission.py"
$admPin = Get-RepoFileInfo "scripts/remote/cpa-admission-integrity-pin.txt"
$admPinValue = ([IO.File]::ReadAllText($admPin.Path)).Trim().ToLowerInvariant()
if ($admPinValue -ne $admPy.Sha256) {
  throw "CPA admission integrity pin $admPinValue does not match scripts/remote/cpa-admission.py $($admPy.Sha256)."
}
$admJson = Get-RepoFileInfo "scripts/remote/cpa-admission.json"
$routesJson = Get-RepoFileInfo "scripts/remote/cpa_provider_routes.json"
$keepalivePy = Get-RepoFileInfo "scripts/remote/cpa_workbuddy_keepalive.py"

$transport = @{
  Python = $script:Python
  ProjectRoot = $repoRoot
  Profile = $Profile
  IdleTimeoutSeconds = $CommandTimeout
  RemoteTempPrefix = "cpa-aliyun-guardrails"
  StreamStdin = $true
}
if (-not [string]::IsNullOrWhiteSpace($Config)) {
  $transport.Config = $Config
}

if ($Observe) {
  # 2026-12-30 lesson: the v8.1.41 swap reused an earlier generation's
  # "upstream plugins unchanged" verdict without re-checking releases and
  # missed traework v1.0.10 (published 12-29 15:50Z, the fix for the 4011
  # lane outage). Fetch the upstream plugin registry HERE, on the operator
  # machine, and inject the versions into the observe payload so every
  # -Observe surfaces plugin staleness. Raw GitHub is unreliable from the CN
  # host, so the fetch never runs remotely.
  $upstreamPluginVersions = @{}
  try {
    $pluginRegistry = Invoke-RestMethod `
      -Uri 'https://raw.githubusercontent.com/luode0320/cpa-workbuddy-plugin/main/registry.json' `
      -TimeoutSec 20
    foreach ($pluginEntry in $pluginRegistry.plugins) {
      if ($pluginEntry.id -in @('workbuddy-provider', 'traework-provider')) {
        $upstreamPluginVersions[[string]$pluginEntry.id] = [string]$pluginEntry.version
      }
    }
  } catch {
    # Network-degraded: observe still runs; the freshness section reports
    # UNAVAILABLE instead of guessing.
  }
  $observeScript = @'
set -Eeuo pipefail
echo "==aliyun-cpa-observe=="
date -u +%Y-%m-%dT%H:%M:%SZ

echo "==services=="
for svc in cpa-admission-cn.service fail2ban.service frps.service; do
  echo "${svc}=$(systemctl is-active "$svc" 2>/dev/null || echo inactive)"
done
docker ps --filter name=cli-proxy-api-cn --format 'container={{.Names}} status={{.Status}}'
docker stats --no-stream cli-proxy-api-cn --format 'container_mem={{.MemUsage}} ({{.MemPerc}})'

echo "==projection-hashes=="
check_sha() {
  local path="$1" expected="$2" label="$3"
  if [ ! -f "$path" ]; then
    echo "drift=${label} MISSING"
    return 1
  fi
  local actual
  actual=$(sha256sum "$path" | awk '{print $1}')
  if [ "$actual" = "$expected" ]; then
    echo "drift=${label} MATCH"
  else
    echo "drift=${label} MISMATCH got=${actual:0:12} want=${expected:0:12}"
    return 1
  fi
}
DRIFT_FAIL=0
check_sha /opt/cliproxyapi-cn/cpa-admission.py "__ADM_PY_SHA__" "cpa-admission.py" || DRIFT_FAIL=1
check_sha /etc/vps-ssh-launcher/cpa-admission.sha256 "__ADM_PIN_SHA__" "cpa-admission-integrity-pin.txt" || DRIFT_FAIL=1
check_sha /opt/cliproxyapi-cn/cpa-admission.json "__ADM_JSON_SHA__" "cpa-admission.json" || DRIFT_FAIL=1
check_sha /opt/cliproxyapi-cn/cpa_provider_routes.json "__ROUTES_SHA__" "cpa_provider_routes.json" || DRIFT_FAIL=1
check_sha /opt/cliproxyapi-cn/cpa-workbuddy-keepalive.py "__KEEPALIVE_SHA__" "cpa-workbuddy-keepalive.py" || DRIFT_FAIL=1

echo "==admission-integrity=="
if [ -f /etc/systemd/system/cpa-admission-cn.service.d/10-integrity.conf ] && \
   [ -x /usr/local/libexec/cpa-admission-cn-integrity-check ] && \
   /usr/local/libexec/cpa-admission-cn-integrity-check >/dev/null 2>&1; then
  echo "admission_cn_integrity=OK"
else
  echo "admission_cn_integrity=DRIFT"
  DRIFT_FAIL=1
fi

echo "==config-hardening=="
if ! python3 - <<'PY'
import json, urllib.request, yaml
from pathlib import Path


def catalog_contract(routes_manifest, host_providers, published):
    """Split the published model ids into declared and undeclared names.

    A plugin registers whatever its upstream catalog serves, and admission lets a
    model no lane owns through with none of that lane's RPM / inflight / cooldown /
    hold protection, so a published name the manifest does not declare for this
    host is one request away from spending a shared credential ungoverned. This is
    the BWG client-model-catalog contract (MODEL_IDS_UNKNOWN) on the CN host.
    """
    aliases = {}
    for provider, entries in (routes_manifest.get("oauth_model_aliases") or {}).items():
        for entry in entries or []:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                aliases[(provider, entry["name"])] = entry.get("alias") or entry["name"]
    expected = set()
    for provider in routes_manifest.get("providers") or []:
        if isinstance(provider, dict) and provider.get("name") in host_providers:
            for model in provider.get("models") or []:
                if isinstance(model, dict) and isinstance(model.get("name"), str):
                    expected.add(model.get("alias") or model["name"])
    for route in routes_manifest.get("plugin_routes") or []:
        if isinstance(route, dict):
            for name in route.get("models") or []:
                if isinstance(name, str):
                    expected.add(aliases.get((route.get("provider"), name), name))
    published = set(published)
    return expected, sorted(published - expected), sorted(expected - published)


def catalog_ownership_drift(routes_manifest, host_providers, published_entries):
    """Report declared models whose live /v1/models owned_by differs from manifest owners.

    When two dynamic-catalog plugins both publish the same bare model id (for
    example workbuddy-provider declaring a bare pin while traework-provider
    discovers the identical slug without an exclusion or -trae alias), flat id
    comparison reports undeclared=[], hiding cross-lane quota/risk attribution
    collisions. Unpooled declared models must map to their declared owner(s).
    """
    aliases = {}
    for provider, entries in (routes_manifest.get("oauth_model_aliases") or {}).items():
        for entry in entries or []:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                aliases[(provider, entry["name"])] = entry.get("alias") or entry["name"]
    owners = {}
    for provider in routes_manifest.get("providers") or []:
        if isinstance(provider, dict) and provider.get("name") in host_providers:
            pname = str(provider["name"])
            for model in provider.get("models") or []:
                if isinstance(model, dict) and isinstance(model.get("name"), str):
                    slug = model.get("alias") or model["name"]
                    owners.setdefault(slug, set()).add(pname)
    for route in routes_manifest.get("plugin_routes") or []:
        if isinstance(route, dict) and isinstance(route.get("provider"), str):
            pname = route["provider"]
            for name in route.get("models") or []:
                if isinstance(name, str):
                    slug = aliases.get((pname, name), name)
                    owners.setdefault(slug, set()).add(pname)
    pooled = set(routes_manifest.get("pooled_aliases") or [])
    mismatched = []
    for item in published_entries or []:
        if not isinstance(item, dict):
            continue
        slug = item.get("id")
        actual = item.get("owned_by")
        if not isinstance(slug, str) or not isinstance(actual, str) or not actual.strip():
            continue
        if slug in pooled or slug not in owners:
            continue
        expected_owners = owners[slug]
        if actual not in expected_owners:
            want = "|".join(sorted(expected_owners))
            mismatched.append(f"{slug}:owned_by={actual},expected={want}")
    return sorted(mismatched)


# The CN host egresses from mainland China, where the OpenAI and Google OAuth
# upstreams are region-gated, yet admission still owns the chatgpt-oauth and
# antigravity-oauth lanes here: a credential imported by mistake is one request
# away from being spent over the wrong egress. Observation only (observe before
# enforce). Only the `type` and `disabled` leaf keys are read; file names,
# account ids and tokens are not.
FOREIGN_OAUTH_TYPE_PREFIXES = (
    "antigravity",
    "claude",
    "codex",
    "gemini",
    "google",
    "vertex",
)


def foreign_oauth_credentials(auth_dir):
    """Count enabled credential files of region-gated overseas providers."""
    counts = {}
    disabled = 0
    for path in sorted(Path(auth_dir).glob("*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        kind = doc.get("type") if isinstance(doc, dict) else None
        if not isinstance(kind, str):
            continue
        kind = kind.strip().lower()
        if not kind.startswith(FOREIGN_OAUTH_TYPE_PREFIXES):
            continue
        if doc.get("disabled") is True:
            disabled += 1
            continue
        counts[kind] = counts.get(kind, 0) + 1
    return counts, disabled


cfg = yaml.safe_load(Path("/opt/cliproxyapi-cn/config.yaml").read_text(encoding="utf-8"))
issues = []
kv = cfg.get("server", {}).get("kv-store", {})
if kv.get("sync-mode") != "batch" or kv.get("ttl-refresh-threshold") != 0.5:
    issues.append("kv-store")
if cfg.get("server", {}).get("shutdown-timeout") != 15:
    issues.append("server.shutdown-timeout")
routing = cfg.get("routing", {})
if routing.get("force-model-prefix") is not True:
    issues.append("routing.force-model-prefix")
if routing.get("strategy") != "round-robin":
    issues.append("routing.strategy")
if routing.get("session-affinity") is not True or routing.get("session-affinity-ttl") != "6h":
    issues.append("routing.session-affinity")
if routing.get("session-affinity-rebind-on") != "quota":
    issues.append("routing.session-affinity-rebind-on")
if routing.get("session-affinity-subagents") is not True:
    issues.append("routing.session-affinity-subagents")
cooldown = routing.get("cooldown", {})
if (
    cooldown.get("disable-cooling") is not False
    or cooldown.get("save-cooldown-status") is not False
    or cooldown.get("transient-error-cooldown-seconds") != 30
):
    issues.append("routing.cooldown")
retry = routing.get("retry", {})
if retry.get("request-retry") != 0 or retry.get("max-retry-credentials") != 1:
    issues.append("routing.retry")
requests_cfg = cfg.get("requests", {})
streaming = requests_cfg.get("streaming", {})
if (
    streaming.get("keepalive-seconds") != 15
    or streaming.get("send-keepalive-before-ft") is not True
    or streaming.get("bootstrap-retries") != 0
):
    issues.append("requests.streaming")
if requests_cfg.get("tls-handshake-timeout-seconds") != 15:
    issues.append("requests.tls-handshake-timeout-seconds")
if cfg.get("oauth", {}).get("auth-auto-refresh-workers") != 1:
    issues.append("oauth.auth-auto-refresh-workers")
usage = cfg.get("observability", {}).get("usage", {})
if usage.get("usage-statistics-enabled") is not True or usage.get("redis-usage-queue-retention-seconds") != 3600:
    issues.append("observability.usage")
wb = cfg.get("plugins", {}).get("configs", {}).get("workbuddy-provider", {})
if (
    wb.get("enabled") is not True
    or wb.get("scheduler_mode") != "session"
    or wb.get("retry_on_4xx") != 0
    or wb.get("checkin_auto") is not True
    or wb.get("token_keepalive") is not False
    or wb.get("rotation_enabled") is not False
):
    issues.append("workbuddy-provider")


def expected_cn_payload(routes_manifest):
    dev_models = set()
    for key in ("zhipu_developer_role_override", "workbuddy_developer_role_override"):
        spec = routes_manifest.get(key)
        if isinstance(spec, dict) and spec.get("from_protocol") == "responses":
            for name in spec.get("models") or []:
                if isinstance(name, str) and name:
                    dev_models.add(name)
    apply_patch_models = sorted(
        {
            name
            for name in (routes_manifest.get("apply_patch_filter_models") or [])
            if isinstance(name, str) and name
        }
    )
    return {
        "override": [
            {
                "models": [{"name": name, "from-protocol": "responses"}],
                "params": {'messages.#(role=="developer")#.role': "system"},
            }
            for name in sorted(dev_models)
        ],
        "filter": [
            {
                "models": [{"name": name}],
                "params": [
                    'tools.#(type=="custom")',
                    'input.#(type=="additional_tools")#.tools.#(name=="functions")#.tools.#(name=="apply_patch")#',
                ],
            }
            for name in apply_patch_models
        ],
        "replace": [],
    }


routes_manifest = json.loads(Path("/opt/cliproxyapi-cn/cpa_provider_routes.json").read_text(encoding="utf-8"))
if requests_cfg.get("payload") != expected_cn_payload(routes_manifest):
    issues.append("requests.payload")
compat_names = {p.get("name") for p in cfg.get("api-keys", {}).get("openai-compatibility", []) if isinstance(p, dict)}
if "zcode-start-plan" in compat_names:
    issues.append("zcode-start-plan.present")
want_zhipu_models = [
    m.get("alias") or m.get("name")
    for p in routes_manifest.get("providers", [])
    if isinstance(p, dict) and p.get("name") == "zhipu-plan"
    for m in p.get("models", [])
    if isinstance(m, dict)
]
actual_zhipu_models = [
    m.get("alias") or m.get("name")
    for p in cfg.get("api-keys", {}).get("openai-compatibility", [])
    if isinstance(p, dict) and p.get("name") == "zhipu-plan"
    for m in p.get("models", [])
    if isinstance(m, dict)
]
if actual_zhipu_models != want_zhipu_models:
    issues.append("zhipu-plan.models")
zhipu_entry = next(
    (
        p
        for p in cfg.get("api-keys", {}).get("openai-compatibility", [])
        if isinstance(p, dict) and p.get("name") == "zhipu-plan"
    ),
    None,
)
if isinstance(zhipu_entry, dict):
    zhipu_pool = zhipu_entry.get("connection-pool")
    if (
        zhipu_entry.get("request-retry") != 0
        or zhipu_entry.get("disable-cooling") is not False
        or zhipu_entry.get("support-prompt-cache-key") is not False
        or not isinstance(zhipu_pool, dict)
        or zhipu_pool.get("enabled") is False
    ):
        issues.append("zhipu-plan.hardening")
wb_excl = set(cfg.get("oauth", {}).get("excluded-models", {}).get("workbuddy-provider", []))
want_wb_excl = set(routes_manifest.get("plugin_exclusions", {}).get("workbuddy-provider", []))
if not want_wb_excl.issubset(wb_excl):
    issues.append("workbuddy-provider.excluded-models")
trae_cfg = cfg.get("plugins", {}).get("configs", {}).get("traework-provider", {})
if isinstance(trae_cfg, dict) and trae_cfg.get("enabled") is True:
    if (
        trae_cfg.get("scheduler_mode") != "session"
        or trae_cfg.get("retry_on_4xx") != 0
        or trae_cfg.get("active_ping_enabled") is not False
    ):
        issues.append("traework-provider")
    print(
        "traework_keepalive_observe="
        + json.dumps(
            {
                "token_keepalive": trae_cfg.get("token_keepalive"),
                "rotation_enabled": trae_cfg.get("rotation_enabled"),
                "active_ping_enabled": trae_cfg.get("active_ping_enabled"),
            }
        )
    )
trae_excl = set(cfg.get("oauth", {}).get("excluded-models", {}).get("traework-provider", []))
want_trae_excl = set(routes_manifest.get("plugin_exclusions", {}).get("traework-provider", []))
trae_pins = {
    m
    for r in routes_manifest.get("plugin_routes", [])
    if isinstance(r, dict) and r.get("provider") == "traework-provider"
    for m in (r.get("models") or [])
    if isinstance(m, str)
}
if (want_trae_excl and not want_trae_excl.issubset(trae_excl)) or (trae_pins & trae_excl):
    issues.append("traework-provider.excluded-models")
trae_alias = cfg.get("oauth", {}).get("model-alias", {}).get("traework-provider", [])
want_trae_alias = routes_manifest.get("oauth_model_aliases", {}).get("traework-provider", [])
if trae_alias != want_trae_alias:
    issues.append("traework-provider.model-alias")
wb_alias = cfg.get("oauth", {}).get("model-alias", {}).get("workbuddy-provider", [])
want_wb_alias = routes_manifest.get("oauth_model_aliases", {}).get("workbuddy-provider", [])
if wb_alias != want_wb_alias:
    issues.append("workbuddy-provider.model-alias")
wb_settings = cfg.get("oauth", {}).get("settings", {}).get("workbuddy-provider", [])
want_wb_settings = routes_manifest.get("oauth_settings", {}).get("workbuddy-provider", [])
if wb_settings != want_wb_settings:
    issues.append("workbuddy-provider.settings")
trae_settings = cfg.get("oauth", {}).get("settings", {}).get("traework-provider", [])
want_trae_settings = routes_manifest.get("oauth_settings", {}).get("traework-provider", [])
if trae_settings != want_trae_settings:
    issues.append("traework-provider.settings")
# Reported, not enforced (observe before enforce): a retired lane's model settings
# that still sit on the host. -Apply projects these two keys from the manifest.
settings_drift = [
    provider
    for provider in ("codex", "antigravity")
    if cfg.get("oauth", {}).get("settings", {}).get(provider, [])
    != routes_manifest.get("oauth_settings", {}).get(provider, [])
]
print("oauth_settings_drift=" + (",".join(settings_drift) if settings_drift else "none"))

print("config_hardening=" + ("OK" if not issues else "DRIFT:" + ",".join(issues)))

# Check admission /healthz
with urllib.request.urlopen("http://127.0.0.1:8318/healthz", timeout=5) as r:
    h = json.loads(r.read())
wb_lane = h["lanes"]["workbuddy-oauth"]
wb_state = wb_lane.get("state", {})
print("admission_wb=" + json.dumps({
    "rpm": wb_lane.get("requests_per_minute"),
    "min_interval_seconds": wb_state.get("min_interval_seconds"),
    "hold_reason": wb_state.get("hold_reason"),
    "state_persisted": wb_state.get("state_persisted"),
}))
if wb_state.get("state_persisted") is not True or wb_state.get("state_write_failed") is not False:
    issues.append("workbuddy-oauth.state_persisted")
trae_lane = h["lanes"].get("traework-oauth")
if isinstance(trae_lane, dict):
    trae_state = trae_lane.get("state", {})
    print("admission_trae=" + json.dumps({
        "rpm": trae_lane.get("requests_per_minute"),
        "min_interval_seconds": trae_state.get("min_interval_seconds"),
        "hold_reason": trae_state.get("hold_reason"),
        "state_persisted": trae_state.get("state_persisted"),
    }))
    if trae_state.get("state_persisted") is not True or trae_state.get("state_write_failed") is not False:
        issues.append("traework-oauth.state_persisted")

# Check models
info = json.loads(Path("/opt/cliproxyapi-cn/public-route.json").read_text(encoding="utf-8"))
req = urllib.request.Request("http://127.0.0.1:8318/v1/models", headers={"Authorization": "Bearer " + info["client_api_key"]})
with urllib.request.urlopen(req, timeout=10) as r:
    model_entries = [m for m in (json.loads(r.read()).get("data") or []) if isinstance(m, dict) and isinstance(m.get("id"), str)]
models = sorted(m["id"] for m in model_entries)
print(f"models_count={len(models)} models={models}")
expected_models, undeclared, missing = catalog_contract(
    routes_manifest, compat_names, models
)
# An undeclared name is the tripwire; a declared name the gateway no longer
# publishes is a pin whose upstream dropped the model and is reported only.
print(f"catalog_contract expected_count={len(expected_models)} undeclared={undeclared} missing={missing}")
if undeclared:
    issues.append("catalog_undeclared:" + ",".join(undeclared))
ownership_mismatches = catalog_ownership_drift(
    routes_manifest, compat_names, model_entries
)
print(f"catalog_ownership mismatched={ownership_mismatches}")
# Observation, not a gate (new check: observe before enforce): an enabled plugin
# the manifest does not declare is the state before its first credential lands.
declared_plugins = {
    route.get("provider")
    for route in routes_manifest.get("plugin_routes") or []
    if isinstance(route, dict)
}
undeclared_plugins = sorted(
    name
    for name, plugin in (cfg.get("plugins", {}).get("configs") or {}).items()
    if isinstance(plugin, dict) and plugin.get("enabled") is True and name not in declared_plugins
)
print(f"plugin_contract undeclared_enabled={undeclared_plugins}")
foreign, foreign_disabled = foreign_oauth_credentials("/opt/cliproxyapi-cn/auth")
print(
    "credential_placement foreign_enabled="
    + (",".join(f"{name}:{count}" for name, count in sorted(foreign.items())) or "none")
    + f" foreign_disabled={foreign_disabled}"
)
if foreign:
    issues.append("foreign_oauth_credentials:" + ",".join(sorted(foreign)))
if issues:
    raise SystemExit(1)
PY
then
  DRIFT_FAIL=1
fi

echo "==keepalive-and-cron=="
if [ -f /etc/cron.d/cpa-workbuddy-keepalive-cn ]; then
  if grep -q -- '--max-age-hours' /etc/cron.d/cpa-workbuddy-keepalive-cn && grep -q '2,10,18' /etc/cron.d/cpa-workbuddy-keepalive-cn; then
    echo "keepalive_cron=PRESENT"
  else
    echo "keepalive_cron=DRIFT_OLD_SCHEDULE"
    DRIFT_FAIL=1
  fi
else
  echo "keepalive_cron=ABSENT"
  DRIFT_FAIL=1
fi
if [ -f /etc/logrotate.d/cpa-workbuddy-keepalive-cn ]; then
  echo "keepalive_logrotate=PRESENT"
else
  echo "keepalive_logrotate=ABSENT"
  DRIFT_FAIL=1
fi
# Session health is an observation, not a projection-drift gate: upstream revokes
# CN offline sessions in bulk (12153) and only the account owner can re-login, so
# a pending re-login is surfaced loudly instead of failing unrelated maintenance.
WB_RELOGIN=""
if [ -f /opt/cliproxyapi-cn/cpa-workbuddy-keepalive.py ]; then
  KA_OUT="$(python3 /opt/cliproxyapi-cn/cpa-workbuddy-keepalive.py \
    --auth-dir /opt/cliproxyapi-cn/auth \
    --management-key-file /etc/cliproxyapi-cn-mgmt.key \
    --management-url http://127.0.0.1:8317 \
    --lock-file /run/vps-ssh-launcher-maintenance.lock \
    --max-age-hours 16 --lead-days 7 --max-per-run 5 2>&1 || true)"
  printf '%s\n' "$KA_OUT"
  KA_HEALTH="$(printf '%s\n' "$KA_OUT" | grep -E '^WORKBUDDY_SESSION_HEALTH ' | tail -n 1 || true)"
  if [ -n "$KA_HEALTH" ]; then
    KA_ALIVE="$(printf '%s\n' "$KA_HEALTH" | sed -nE 's/^.*[[:space:]]assumed_alive=([0-9]+).*$/\1/p')"
    KA_PROBE="$(printf '%s\n' "$KA_HEALTH" | sed -nE 's/^.*[[:space:]]probe_failed=([0-9]+).*$/\1/p')"
    KA_DEAD="$(printf '%s\n' "$KA_HEALTH" | sed -nE 's/^.*[[:space:]]needs_relogin=([0-9]+).*$/\1/p')"
    KA_IDS="$(printf '%s\n' "$KA_HEALTH" | sed -nE 's/^.*[[:space:]]relogin_ids=([^[:space:]]+).*$/\1/p')"
    echo "workbuddy_session_health=assumed_alive:${KA_ALIVE:-?} probe_failed:${KA_PROBE:-?} needs_relogin:${KA_DEAD:-?}"
    if [ "${KA_DEAD:-0}" != "0" ]; then
      WB_RELOGIN=" workbuddy_needs_relogin=${KA_DEAD}"
      echo "WORKBUDDY_RELOGIN_REQUIRED count=${KA_DEAD} ids=${KA_IDS:-?} action=re-login_on_aliyun_management_plane"
    fi
  else
    echo "workbuddy_session_health=UNKNOWN helper_without_session_health run: -Apply -KeepaliveOnly"
  fi
fi

echo "==wb-sweep-recent=="
# The hourly plugin credits sweep is the earliest upstream liveness signal: a
# revoked-but-JWT-fresh account shows failed=N here within an hour, while the
# file-based health line above stays assumed_alive until a refresh probe runs.
SWEEP_OUT="$(docker logs cli-proxy-api-cn --since 26h 2>&1 | grep -F 'credits sweep done' | tail -n 6 || true)"
if [ -n "$SWEEP_OUT" ]; then
  printf '%s\n' "$SWEEP_OUT"
  SWEEP_LAST="$(printf '%s\n' "$SWEEP_OUT" | tail -n 1)"
  SWEEP_FAILED="$(printf '%s\n' "$SWEEP_LAST" | sed -nE 's/.*[[:space:]]failed=([0-9]+).*$/\1/p')"
  if [ "${SWEEP_FAILED:-0}" -gt 0 ] 2>/dev/null; then
    echo "WORKBUDDY_SWEEP_401_SUSPECTED failed_last=${SWEEP_FAILED} action=confirm_via_single-shot_keepalive_probe_then_relogin_on_management_plane"
  else
    echo "wb_sweep=OK"
  fi
else
  echo "wb_sweep=NO_DATA"
fi

echo "==trae-session-health=="
python3 - <<'PY'
import base64, glob, json, os, time

auth_dir = "/opt/cliproxyapi-cn/auth"
refresh_dead_markers = ("session expired", "refresh token dead", "re-login required")
now = time.time()
total = alive = probe_failed = dead = disabled = refresh_dead = 0
relogin_ids = []
probe_failed_ids = []

def jwt_expired(tok):
    if not isinstance(tok, str) or tok.count(".") < 2:
        return False
    try:
        p = tok.split(".")[1]
        p += "=" * (-len(p) % 4)
        exp = json.loads(base64.urlsafe_b64decode(p.encode()).decode("utf-8", "ignore")).get("exp")
        return isinstance(exp, (int, float)) and exp > 0 and exp <= now
    except Exception:
        return False

for path in sorted(glob.glob(os.path.join(auth_dir, "traework-*.json"))):
    total += 1
    short_id = os.path.basename(path)[:-5]
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        dead += 1
        relogin_ids.append(short_id)
        continue
    if data.get("disabled") is True:
        disabled += 1
        continue
    note = str(data.get("note") or "").lower()
    if jwt_expired(data.get("token")):
        dead += 1
        relogin_ids.append(short_id)
    else:
        alive += 1
        if data.get("test_failed") is True:
            probe_failed += 1
            probe_failed_ids.append(short_id)
        if any(m in note for m in refresh_dead_markers):
            refresh_dead += 1

print(f"trae_session_health=total:{total} access_alive:{alive} probe_failed:{probe_failed} refresh_dead:{refresh_dead} needs_relogin:{dead} disabled:{disabled}")
if probe_failed > 0:
    print(f"TRAE_PROBE_FAILED count={probe_failed} ids={','.join(probe_failed_ids)} action=check_4011_or_upstream_not_relogin")
if dead > 0:
    print(f"TRAE_RELOGIN_REQUIRED count={dead} ids={','.join(relogin_ids)} action=re-login_on_aliyun_management_plane")
PY

echo "==credential-ban-signals=="
# The same evidence the BWG doctor reads: the live container log plus
# whatever the recreate paths harvested before discarding a container.
# Observation only; a ban wave never fails observe.
CPA_BAN_LEDGER_DIR="${CPA_BAN_LEDGER_DIR:-/var/lib/vps-ssh-launcher/credential-ban-ledger}"
CPA_BAN_SIGNAL_PATTERN='invalid_grant|invalidated oauth token|TOS_VIOLATION|PERMISSION_DENIED|11140|account[ _](has[ _]been[ _])?(suspended|disabled|deactivated|restricted)|insufficient_quota|6008'
CPA_WB_PROBE_401_PATTERN='\[workbuddy\].*failover probe failed.*HTTP 401'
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
CPA_BAN_SIGNALS_7D="$(cpa_ban_evidence_168h cli-proxy-api-cn | grep -E 'auth_file=' | grep -icE "$CPA_BAN_SIGNAL_PATTERN" || true)"
echo "credential_ban_signals_7d=${CPA_BAN_SIGNALS_7D:-0}"
echo "credential_ban_ledger_files=$(find "$CPA_BAN_LEDGER_DIR" -maxdepth 1 -type f -name '*.log' 2>/dev/null | wc -l)"
WB_PROBE_401_LINES="$(cpa_ban_evidence_168h cli-proxy-api-cn | grep -iE "$CPA_WB_PROBE_401_PATTERN" || true)"
if [ -n "$WB_PROBE_401_LINES" ]; then
  WB_PROBE_401_7D="$(printf '%s\n' "$WB_PROBE_401_LINES" | wc -l | tr -d '[:space:]')"
  WB_PROBE_401_AUTHS="$(printf '%s\n' "$WB_PROBE_401_LINES" | awk '{
    for (i = 1; i <= NF; i++) {
      if ($i ~ /^auth=/) { print substr($i, 6) }
    }
  }' | sort -u | wc -l | tr -d '[:space:]')"
else
  WB_PROBE_401_7D=0
  WB_PROBE_401_AUTHS=0
fi
echo "workbuddy_failover_probe_401_7d=${WB_PROBE_401_7D}"
echo "workbuddy_failover_probe_401_auths_7d=${WB_PROBE_401_AUTHS}"

# Trae lane log health: both the 2026-12-22 19h outage (old llm_utils_chat)
# and the 2026-12-29 recurrence (on v1.0.9-hardened.1 llm_raw_chat) surfaced
# as [traework] active-ping WARN lines carrying upstream 4011 in-stream
# rejections ("exceeded the rate limit" copy on HTTP 200). 4011 is an
# upstream rate-limit / protocol-enforcement rejection, NOT token expiry, so
# repeated re-login does not clear it. Reported here as observe-only (same
# posture as the ban-signal block above). Zero upstream requests.
TRAE_RATELIMIT_PATTERN='exceeded the rate limit|error code=4011|\bcode[=:]4011\b'
TRA_RATELIMIT_LINES="$(cpa_ban_evidence_168h cli-proxy-api-cn | grep -i 'traework' | grep -iE "$TRAE_RATELIMIT_PATTERN" || true)"
if [ -n "$TRA_RATELIMIT_LINES" ]; then
  TRAE_RATELIMIT_7D="$(printf '%s\n' "$TRA_RATELIMIT_LINES" | wc -l | tr -d '[:space:]')"
  TRAE_RATELIMIT_LAST="$(printf '%s\n' "$TRA_RATELIMIT_LINES" | grep -oE '^[0-9]{4}/[0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}|\[2026-[0-9-]+ [0-9:]+\]' | tail -1)"
  echo "trae_ratelimit_4011_lines_7d=${TRAE_RATELIMIT_7D}"
  echo "trae_ratelimit_4011_last=${TRAE_RATELIMIT_LAST:-unknown}"
  echo "TRAE_LANE_4011_RATE_LIMITED lines=${TRAE_RATELIMIT_7D} classification=upstream-rate-limit-or-protocol fix=verify_upstream_and_plugin_update"
else
  echo "trae_ratelimit_4011_lines_7d=0"
fi

echo "==plugin-freshness=="
# Upstream release freshness for the two providers the CN host carries. The
# upstream versions are fetched on the operator machine (UPSTREAM_WB /
# UPSTREAM_TR, injected above this payload) and compared against the versions
# the running container actually registered at startup. A hardened plugin is
# current when its version is the upstream release plus the -hardened suffix;
# anything else means upstream published a newer release than the deployed
# base. Observation-only (does not flip DRIFT): a pending release is normal
# between generations — the line exists so a swap can never again cite
# "plugins unchanged" without this receipt in front of it.
PLUG_REG_LINES="$(docker logs cli-proxy-api-cn 2>&1 | grep 'plugin registered' | grep -E 'workbuddy-provider|traework-provider' | tail -4 || true)"
fresh_state_for() {
  installed="$1"; upstream="$2"
  if [ -z "$upstream" ]; then
    echo "UNAVAILABLE reason=registry_unavailable"
    return
  fi
  case "$installed" in
    "$upstream"|"$upstream"-hardened.*) echo "OK" ;;
    *) echo "DRIFT" ;;
  esac
}
FRESH_FAIL=0
for prov in workbuddy-provider traework-provider; do
  case "$prov" in
    workbuddy-provider) UP="$UPSTREAM_WB" ;;
    traework-provider) UP="$UPSTREAM_TR" ;;
  esac
  INSTALLED="$(printf '%s\n' "$PLUG_REG_LINES" | grep "plugin_id=${prov} " | sed -nE 's/.*version=([^ ]+).*$/\1/p' | tail -1)"
  if [ -z "$INSTALLED" ]; then
    echo "plugin_freshness ${prov} installed=UNKNOWN upstream=${UP:-unknown} state=UNAVAILABLE reason=no_registration_line"
    continue
  fi
  STATE="$(fresh_state_for "$INSTALLED" "$UP")"
  echo "plugin_freshness ${prov} installed=${INSTALLED} upstream=${UP:-unknown} state=${STATE}"
  if [ "$STATE" = "DRIFT" ]; then
    FRESH_FAIL=1
  fi
done
if [ "$FRESH_FAIL" -ne 0 ]; then
  echo "PLUGIN_UPSTREAM_NEWER action=rebuild_hardened_plugin_from_upstream_tag"
fi

echo "==fail2ban=="
if fail2ban-client status cpa-cn-gateway >/dev/null 2>&1; then
  fail2ban-client status cpa-cn-gateway | tr '\n' ' '; echo ""
  echo "fail2ban_cpa_cn=OK"
else
  echo "fail2ban_cpa_cn=ABSENT"
  DRIFT_FAIL=1
fi

if [ "$DRIFT_FAIL" -ne 0 ]; then
  echo "ALIYUN_CPA_OBSERVE=DRIFT${WB_RELOGIN}"
  exit 1
fi
echo "ALIYUN_CPA_OBSERVE=OK${WB_RELOGIN}"
'@
  $observeScript = $observeScript.Replace("__ADM_PY_SHA__", $admPy.Sha256).Replace(
    "__ADM_PIN_SHA__", $admPin.Sha256
  ).Replace(
    "__ADM_JSON_SHA__", $admJson.Sha256
  ).Replace("__ROUTES_SHA__", $routesJson.Sha256).Replace(
    "__KEEPALIVE_SHA__", $keepalivePy.Sha256
  )
  # Inject the upstream plugin versions as bash assignments ahead of the
  # payload so the freshness section can compare them (empty value = registry
  # fetch failed remotely-unavailable, never guessed).
  $freshnessPrefix = "UPSTREAM_WB='$($upstreamPluginVersions['workbuddy-provider'])'`nUPSTREAM_TR='$($upstreamPluginVersions['traework-provider'])'`n"
  $observeScript = $freshnessPrefix + $observeScript
  $transport.Command = $observeScript
  Invoke-LauncherRemoteCommand @transport
  exit 0
}

$applyScript = @'
set -Eeuo pipefail
MAINTENANCE_LOCK_FILE="${MAINTENANCE_LOCK_FILE:-/run/vps-ssh-launcher-maintenance.lock}"
exec 9>"$MAINTENANCE_LOCK_FILE"
flock -n 9 || { echo "REFUSE aliyun_cpa_busy maintenance lock held"; exit 1; }
KEEPALIVE_ONLY='__KEEPALIVE_ONLY__'
keepalive_dryrun() {
  python3 /opt/cliproxyapi-cn/cpa-workbuddy-keepalive.py \
    --auth-dir /opt/cliproxyapi-cn/auth \
    --management-key-file /etc/cliproxyapi-cn-mgmt.key \
    --management-url http://127.0.0.1:8317 \
    --lock-file "$MAINTENANCE_LOCK_FILE" \
    --max-age-hours 16 --lead-days 7 --max-per-run 5
}

TS=$(date -u +%Y%m%dT%H%M%S.%NZ)
BK="/root/cpa-aliyun-guardrails-backup-${TS}"
install -d -m 700 "$BK"
for f in /opt/cliproxyapi-cn/config.yaml /opt/qq-codex-bot/caddy/Caddyfile \
         /opt/cliproxyapi-cn/cpa-admission.py /opt/cliproxyapi-cn/cpa-admission.json \
         /opt/cliproxyapi-cn/cpa_provider_routes.json \
         /opt/cliproxyapi-cn/cpa-workbuddy-keepalive.py \
         /etc/cron.d/cpa-workbuddy-keepalive-cn \
         /etc/logrotate.d/cpa-workbuddy-keepalive-cn; do
  if [ -f "$f" ]; then
    # The cron and logrotate files share a basename: keep them apart in the backup.
    case "$f" in
      /etc/cron.d/*) cp -a "$f" "$BK/cron.d-$(basename "$f")" ;;
      /etc/logrotate.d/*) cp -a "$f" "$BK/logrotate.d-$(basename "$f")" ;;
      *) cp -a "$f" "$BK/$(basename "$f")" ;;
    esac
  fi
done
echo "BACKUP_DIR=$BK"

KEEPALIVE_ONLY="$KEEPALIVE_ONLY" python3 - <<'PY'
import base64, hashlib, json, os, yaml
from pathlib import Path

def write_verified(path: Path, b64: str, expected_sha: str, mode: int) -> None:
    data = base64.b64decode(b64)
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected_sha:
        raise SystemExit(f"SHA mismatch for {path}: {actual} != {expected_sha}")
    tmp = path.with_name(f".{path.name}.new")
    tmp.write_bytes(data)
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    print(f"PROJECTION_HASH_VERIFIED path={path} sha={actual[:12]}")

write_verified(Path("/opt/cliproxyapi-cn/cpa-workbuddy-keepalive.py"), "__KEEPALIVE_B64__", "__KEEPALIVE_SHA__", 0o755)
if os.environ.get("KEEPALIVE_ONLY") == "1":
    # Standalone cron helper only: it takes effect on the next cron run, so the
    # gateway and admission are left untouched.
    print("KEEPALIVE_ONLY_PROJECTION_APPLIED")
    raise SystemExit(0)

write_verified(Path("/opt/cliproxyapi-cn/cpa-admission.py"), "__ADM_PY_B64__", "__ADM_PY_SHA__", 0o644)
Path("/etc/vps-ssh-launcher").mkdir(parents=True, exist_ok=True)
write_verified(Path("/etc/vps-ssh-launcher/cpa-admission.sha256"), "__ADM_PIN_B64__", "__ADM_PIN_SHA__", 0o644)
write_verified(Path("/opt/cliproxyapi-cn/cpa-admission.json"), "__ADM_JSON_B64__", "__ADM_JSON_SHA__", 0o644)
write_verified(Path("/opt/cliproxyapi-cn/cpa_provider_routes.json"), "__ROUTES_B64__", "__ROUTES_SHA__", 0o644)

# Project all CN hardening & performance settings into /opt/cliproxyapi-cn/config.yaml
cfg_path = Path("/opt/cliproxyapi-cn/config.yaml")
cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

server = cfg.setdefault("server", {})
server["shutdown-timeout"] = 15
server["kv-store"] = {"sync-mode": "batch", "ttl-refresh-threshold": 0.5}

routing = cfg.setdefault("routing", {})
routing["force-model-prefix"] = True
routing["strategy"] = "round-robin"
routing["session-affinity"] = True
routing["session-affinity-ttl"] = "6h"
routing["session-affinity-rebind-on"] = "quota"
routing["session-affinity-subagents"] = True
cooldown = routing.setdefault("cooldown", {})
cooldown["disable-cooling"] = False
cooldown["save-cooldown-status"] = False
cooldown["transient-error-cooldown-seconds"] = 30
# Single credential per request (matches BWG 2026-11-21 hardening): never fan out
# a flagged or rate-limited prompt across multiple consumer OAuth accounts.
routing["retry"] = {"request-retry": 0, "max-retry-credentials": 1}

requests_cfg = cfg.setdefault("requests", {})
requests_cfg["streaming"] = {
    "keepalive-seconds": 15,
    "send-keepalive-before-ft": True,
    "bootstrap-retries": 0,
}
requests_cfg["tls-handshake-timeout-seconds"] = 15

obs = cfg.setdefault("observability", {})
obs["logs"] = {"error-logs-max-files": 5, "logs-max-total-size-mb": 16}
obs["usage"] = {
    "usage-statistics-enabled": True,
    "redis-usage-queue-retention-seconds": 3600,
}

wb = cfg.setdefault("plugins", {}).setdefault("configs", {}).setdefault("workbuddy-provider", {})
wb.update({
    "enabled": True,
    "scheduler_mode": "session",
    "retry_on_4xx": 0,
    "checkin_auto": True,
    "growth_auto": False,
    "lifecycle_auto": False,
    "token_keepalive": False,
    "rotation_enabled": False,
})
trae = cfg.setdefault("plugins", {}).setdefault("configs", {}).setdefault("traework-provider", {})
trae.update({
    "enabled": True,
    "scheduler_mode": "session",
    "retry_on_4xx": 0,
    "checkin_auto": True,
    "token_keepalive": True,
    "active_ping_enabled": False,
})

routes_manifest = json.loads(Path("/opt/cliproxyapi-cn/cpa_provider_routes.json").read_text(encoding="utf-8"))
dev_models = set()
for key in ("zhipu_developer_role_override", "workbuddy_developer_role_override"):
    spec = routes_manifest.get(key)
    if isinstance(spec, dict) and spec.get("from_protocol") == "responses":
        for name in spec.get("models") or []:
            if isinstance(name, str) and name:
                dev_models.add(name)
apply_patch_models = sorted(
    {
        name
        for name in (routes_manifest.get("apply_patch_filter_models") or [])
        if isinstance(name, str) and name
    }
)
requests_cfg["payload"] = {
    "override": [
        {
            "models": [{"name": name, "from-protocol": "responses"}],
            "params": {'messages.#(role=="developer")#.role': "system"},
        }
        for name in sorted(dev_models)
    ],
    "filter": [
        {
            "models": [{"name": name}],
            "params": [
                'tools.#(type=="custom")',
                'input.#(type=="additional_tools")#.tools.#(name=="functions")#.tools.#(name=="apply_patch")#',
            ],
        }
        for name in apply_patch_models
    ],
    "replace": [],
}
api_keys = cfg.setdefault("api-keys", {})
compat = api_keys.get("openai-compatibility", [])
if isinstance(compat, list):
    zhipu_manifest = next(
        (p for p in routes_manifest.get("providers", []) if isinstance(p, dict) and p.get("name") == "zhipu-plan"),
        None,
    )
    want_zhipu_models = []
    if isinstance(zhipu_manifest, dict):
        for m in zhipu_manifest.get("models", []):
            if not isinstance(m, dict):
                continue
            entry = {"name": m["name"], "alias": m.get("alias") or m["name"]}
            if isinstance(m.get("max-context-length"), int):
                entry["max-context-length"] = m["max-context-length"]
            if isinstance(m.get("thinking-levels"), list):
                entry["thinking"] = {"levels": list(m["thinking-levels"])}
            want_zhipu_models.append(entry)
    new_compat = []
    for p in compat:
        if not isinstance(p, dict):
            new_compat.append(p)
            continue
        if p.get("name") == "zcode-start-plan":
            continue
        if p.get("name") == "zhipu-plan":
            p = dict(p)
            p["models"] = want_zhipu_models
            p["request-retry"] = 0
            p["disable-cooling"] = False
            p["support-prompt-cache-key"] = False
            if (
                not isinstance(p.get("connection-pool"), dict)
                or p["connection-pool"].get("enabled") is False
            ):
                p["connection-pool"] = {}
        new_compat.append(p)
    api_keys["openai-compatibility"] = new_compat

oauth_cfg = cfg.setdefault("oauth", {})
# Serialize OAuth auto-refresh workers (upstream defaults to 16) to avoid
# lockstep refresh bursts from the single Aliyun egress IP across CN accounts.
oauth_cfg["auth-auto-refresh-workers"] = 1
excl_cfg = oauth_cfg.setdefault("excluded-models", {})
wb_excl = list(excl_cfg.get("workbuddy-provider", []))
for item in routes_manifest.get("plugin_exclusions", {}).get("workbuddy-provider", []):
    if item not in wb_excl:
        wb_excl.append(item)
excl_cfg["workbuddy-provider"] = wb_excl
trae_pins = {
    m
    for r in routes_manifest.get("plugin_routes", [])
    if isinstance(r, dict) and r.get("provider") == "traework-provider"
    for m in (r.get("models") or [])
    if isinstance(m, str)
}
trae_excl = [
    item for item in excl_cfg.get("traework-provider", []) if item not in trae_pins
]
for item in routes_manifest.get("plugin_exclusions", {}).get("traework-provider", []):
    if item not in trae_excl:
        trae_excl.append(item)
excl_cfg["traework-provider"] = trae_excl

alias_cfg = oauth_cfg.setdefault("model-alias", {})
alias_cfg["workbuddy-provider"] = list(
    routes_manifest.get("oauth_model_aliases", {}).get("workbuddy-provider", [])
)
alias_cfg["traework-provider"] = list(
    routes_manifest.get("oauth_model_aliases", {}).get("traework-provider", [])
)

settings_cfg = oauth_cfg.setdefault("settings", {})
settings_cfg["workbuddy-provider"] = list(
    routes_manifest.get("oauth_settings", {}).get("workbuddy-provider", [])
)
settings_cfg["traework-provider"] = list(
    routes_manifest.get("oauth_settings", {}).get("traework-provider", [])
)
# The manifest is the only source of per-provider model settings, so a lane retired
# there (2026-12-12: chatgpt-oauth, antigravity) keeps no host-side pin on the CN
# host: a declared name is published as soon as a credential lands, and admission
# serves a model no lane owns with none of that lane's caps.
for provider in ("codex", "antigravity"):
    settings_cfg[provider] = list(routes_manifest.get("oauth_settings", {}).get(provider, []))

tmp = cfg_path.with_name(".config.yaml.new")
tmp.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
os.chmod(tmp, 0o600)
os.replace(tmp, cfg_path)
print("CN_CONFIG_HARDENING_APPLIED")

# Ensure /etc/cliproxyapi-cn-mgmt.key exists (0600) for keepalive cron
info = json.loads(Path("/opt/cliproxyapi-cn/public-route.json").read_text(encoding="utf-8"))
mgmt_key = info.get("management_secret_key", "").strip()
if not mgmt_key:
    raise SystemExit("management_secret_key missing in public-route.json")
key_file = Path("/etc/cliproxyapi-cn-mgmt.key")
ktmp = key_file.with_name(".cliproxyapi-cn-mgmt.key.new")
ktmp.write_text(mgmt_key + "\n", encoding="utf-8")
os.chmod(ktmp, 0o600)
os.replace(ktmp, key_file)
print("MGMT_KEY_FILE_READY")

# Add safe redacted access log to cpa.num01ren.top in Caddyfile for Fail2Ban
caddy_path = Path("/opt/qq-codex-bot/caddy/Caddyfile")
ctxt = caddy_path.read_text(encoding="utf-8")
log_marker = "# CPA_CN_SAFE_ACCESS_LOG"
if log_marker not in ctxt:
    anchor = "cpa.num01ren.top {\n"
    if anchor not in ctxt:
        raise SystemExit("cpa.num01ren.top site block not found in Caddyfile")
    log_block = """cpa.num01ren.top {
\t# CPA_CN_SAFE_ACCESS_LOG (strip Authorization & secret URI path)
\tlog {
\t\toutput file /data/cpa-access.log {
\t\t\troll_size 16mb
\t\t\troll_keep 3
\t\t}
\t\tformat filter {
\t\t\twrap json
\t\t\tfields {
\t\t\t\trequest>headers>Authorization delete
\t\t\t\trequest>uri delete
\t\t\t\trequest>tls delete
\t\t\t}
\t\t}
\t}
"""
    caddy_path.write_text(ctxt.replace(anchor, log_block, 1), encoding="utf-8")
    print("CADDY_SAFE_LOG_ADDED")
else:
    print("CADDY_SAFE_LOG_ALREADY_PRESENT")
PY

# Install WorkBuddy CN keepalive cron (/etc/cron.d, shared maintenance lock) & logrotate
cat > /etc/cron.d/cpa-workbuddy-keepalive-cn <<'CRON'
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
20 2,10,18 * * * root /usr/bin/python3 /opt/cliproxyapi-cn/cpa-workbuddy-keepalive.py --auth-dir /opt/cliproxyapi-cn/auth --management-key-file /etc/cliproxyapi-cn-mgmt.key --management-url http://127.0.0.1:8317 --lock-file /run/vps-ssh-launcher-maintenance.lock --max-age-hours 16 --lead-days 7 --max-per-run 5 --delay-seconds 10 --delay-jitter-seconds 20 --jitter-seconds 900 --apply >> /var/log/cpa-workbuddy-keepalive-cn.log 2>&1
CRON
chmod 644 /etc/cron.d/cpa-workbuddy-keepalive-cn
cat > /etc/logrotate.d/cpa-workbuddy-keepalive-cn <<'LR'
/var/log/cpa-workbuddy-keepalive-cn.log {
    weekly
    rotate 4
    compress
    missingok
    notifempty
    create 0600 root root
}
LR
chmod 644 /etc/logrotate.d/cpa-workbuddy-keepalive-cn
touch /var/log/cpa-workbuddy-keepalive-cn.log
chmod 600 /var/log/cpa-workbuddy-keepalive-cn.log
echo "KEEPALIVE_CRON_INSTALLED"

if [ "$KEEPALIVE_ONLY" = '1' ]; then
  keepalive_dryrun
  echo "ALIYUN_GUARDRAILS_APPLIED keepalive_only=1 restart=none"
  exit 0
fi

# Reload Caddy and ensure log file exists before enabling Fail2Ban jail
docker exec caddy caddy validate --config /etc/caddy/Caddyfile >/dev/null
docker exec caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null
echo "CADDY_RELOADED_OK"

LOG_FILE="/opt/qq-codex-bot/data/caddy/data/cpa-access.log"
touch "$LOG_FILE"
chmod 640 "$LOG_FILE"

cat > /etc/fail2ban/filter.d/cpa-cn-gateway.conf <<'F2BF'
[Definition]
failregex = ^.*"remote_ip":"<HOST>".*"status":(401|404)\b.*$
ignoreregex =
F2BF

# The BWG host reaches this gateway as the cross-ocean delegation
# (`aliyun-cn-cpa`): every 200 in the Caddy access log comes from it. This
# jail counts 404 as well as 401, and the delegation carries the operator's own
# fail-closed verification requests, so without an exemption a sweep of 15
# tombstoned-model probes inside ten minutes would ban the delegation host for
# an hour and take every CN lane behind it down. 2026-12-17: 56 counted 404s
# from that source over 11 days, peak 4 per 600s against the line of 15.
# The host is ours and authenticated; its auth failures are an operator
# incident to fix, never a source to ban.
cat > /etc/fail2ban/jail.d/cpa-cn-gateway.conf <<'F2BJ'
[cpa-cn-gateway]
enabled = true
port = http,https
filter = cpa-cn-gateway
logpath = /opt/qq-codex-bot/data/caddy/data/cpa-access.log
backend = auto
maxretry = 15
findtime = 600
bantime = 3600
ignoreip = 127.0.0.1/8 ::1 144.34.229.116/32
F2BJ

fail2ban-client reload
fail2ban-client status cpa-cn-gateway
echo "FAIL2BAN_CPA_CN_READY"

CPA_BAN_LEDGER_DIR="${CPA_BAN_LEDGER_DIR:-/var/lib/vps-ssh-launcher/credential-ban-ledger}"
CPA_BAN_SIGNAL_PATTERN='invalid_grant|invalidated oauth token|TOS_VIOLATION|PERMISSION_DENIED|11140|account[ _](has[ _]been[ _])?(suspended|disabled|deactivated|restricted)|insufficient_quota|6008'
CPA_WB_PROBE_401_PATTERN='\[workbuddy\].*failover probe failed.*HTTP 401'
# A container recreate discards docker's log for the old container, and with
# it every per-credential ban signal the doctor's ==credential-ban-signals==
# section reads. Copy the signal lines out first: one file per container id,
# overwritten by a repeated harvest, so each container is counted exactly
# once. This block is pinned byte-identical across every recreate path.
harvest_credential_ban_signals() {
  local container="$1" id file
  id="$(docker inspect --format '{{.Id}}' "$container" 2>/dev/null)" || return 0
  [[ "$id" =~ ^[0-9a-f]{64}$ ]] || return 0
  mkdir -p "$CPA_BAN_LEDGER_DIR" 2>/dev/null || return 0
  chmod 700 "$CPA_BAN_LEDGER_DIR" 2>/dev/null || true
  file="$CPA_BAN_LEDGER_DIR/${id:0:12}.log"
  {
    docker logs -t "$container" 2>&1 | grep -E 'auth_file=' | grep -iE "$CPA_BAN_SIGNAL_PATTERN" || true
    docker logs -t "$container" 2>&1 | grep -iE "$CPA_WB_PROBE_401_PATTERN" || true
  } > "$file"
  [[ -s "$file" ]] || rm -f "$file"
  find "$CPA_BAN_LEDGER_DIR" -maxdepth 1 -name '*.log' -mtime +8 -delete 2>/dev/null || true
}
harvest_credential_ban_signals cli-proxy-api-cn

# Ensure traework-risk.json exists (0600 nobody:nogroup) and cpa-admission-cn.service wires it
if [ ! -f /var/lib/cpa-admission-cn/traework-risk.json ]; then
  install -d -m 700 -o nobody -g nogroup /var/lib/cpa-admission-cn
  printf '{"version":1,"not_before":0,"hold_reason":null}\n' >/var/lib/cpa-admission-cn/traework-risk.json.new
  chown nobody:nogroup /var/lib/cpa-admission-cn/traework-risk.json.new
  chmod 600 /var/lib/cpa-admission-cn/traework-risk.json.new
  mv -f /var/lib/cpa-admission-cn/traework-risk.json.new /var/lib/cpa-admission-cn/traework-risk.json
  echo "TRAEWORK_RISK_STATE_INITIALIZED path=/var/lib/cpa-admission-cn/traework-risk.json"
fi
UNIT_CN="/etc/systemd/system/cpa-admission-cn.service"
if [ -f "$UNIT_CN" ] && ! grep -Fq -- '--traework-state-file' "$UNIT_CN"; then
  python3 - "$UNIT_CN" <<'PYUNIT'
import sys
from pathlib import Path
p = Path(sys.argv[1])
txt = p.read_text(encoding="utf-8")
lines = []
updated = False
for line in txt.splitlines(True):
    if line.startswith("ExecStart=") and "--traework-state-file" not in line:
        line = line.rstrip("\r\n") + " --traework-state-file /var/lib/cpa-admission-cn/traework-risk.json\n"
        updated = True
    lines.append(line)
if not updated:
    raise SystemExit("ExecStart not found in cpa-admission-cn.service")
p.write_text("".join(lines), encoding="utf-8")
PYUNIT
  systemctl daemon-reload
  echo "ADMISSION_CN_UNIT_UPDATED traework_state_file=wired"
fi

# Install startup SHA-256 integrity gate for cpa-admission-cn.service
install -d -m 755 /usr/local/libexec /etc/systemd/system/cpa-admission-cn.service.d
cat > /usr/local/libexec/cpa-admission-cn-integrity-check <<'INTCHK'
#!/usr/bin/env bash
set -Eeuo pipefail

TARGET=/opt/cliproxyapi-cn/cpa-admission.py
PIN=/etc/vps-ssh-launcher/cpa-admission.sha256
UNIT=/etc/systemd/system/cpa-admission-cn.service

if [ ! -r "$TARGET" ] || [ ! -r "$PIN" ] || [ ! -r "$UNIT" ]; then
  echo "ADMISSION_CN_INTEGRITY_REFUSE missing_target_or_pin_or_unit" >&2
  exit 1
fi
if [ -L "$TARGET" ] || [ -L "$PIN" ] || [ -L "$UNIT" ] ||
   [ ! -f "$TARGET" ] || [ ! -f "$PIN" ] || [ ! -f "$UNIT" ]; then
  echo "ADMISSION_CN_INTEGRITY_REFUSE unsafe_target_or_pin_or_unit" >&2
  exit 1
fi

expected=$(awk 'NF {print $1; exit}' "$PIN")
if [[ ! "$expected" =~ ^[0-9a-f]{64}$ ]]; then
  echo "ADMISSION_CN_INTEGRITY_REFUSE invalid_pin" >&2
  exit 1
fi

actual=$(sha256sum "$TARGET" | awk '{print $1}')
if [ "$actual" != "$expected" ]; then
  echo "ADMISSION_CN_INTEGRITY_REFUSE hash_mismatch" >&2
  exit 1
fi

echo "ADMISSION_CN_INTEGRITY_OK"
INTCHK
chmod 755 /usr/local/libexec/cpa-admission-cn-integrity-check
cat > /etc/systemd/system/cpa-admission-cn.service.d/10-integrity.conf <<'INTCONF'
[Service]
ExecStartPre=/usr/local/libexec/cpa-admission-cn-integrity-check
INTCONF
chmod 644 /etc/systemd/system/cpa-admission-cn.service.d/10-integrity.conf
systemctl daemon-reload
echo "ADMISSION_CN_INTEGRITY_GATE_INSTALLED"

# Restart CPA container & admission to pick up hardened config
docker compose -f /opt/cliproxyapi-cn/compose.yml up -d --force-recreate --pull never
systemctl restart cpa-admission-cn.service
for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8318/healthz >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done
sleep 3

# Keepalive dry-run verification
keepalive_dryrun

echo "ALIYUN_GUARDRAILS_APPLIED"
'@

$keepaliveOnlyValue = if ($KeepaliveOnly) { "1" } else { "0" }
$applyScript = $applyScript.Replace("__KEEPALIVE_ONLY__", $keepaliveOnlyValue).
  Replace("__ADM_PY_B64__", $admPy.Base64).Replace(
  "__ADM_PY_SHA__", $admPy.Sha256
).Replace("__ADM_PIN_B64__", $admPin.Base64).Replace(
  "__ADM_PIN_SHA__", $admPin.Sha256
).Replace("__ADM_JSON_B64__", $admJson.Base64).Replace(
  "__ADM_JSON_SHA__", $admJson.Sha256
).Replace("__ROUTES_B64__", $routesJson.Base64).Replace(
  "__ROUTES_SHA__", $routesJson.Sha256
).Replace("__KEEPALIVE_B64__", $keepalivePy.Base64).Replace(
  "__KEEPALIVE_SHA__", $keepalivePy.Sha256
)

$transport.Command = $applyScript
Invoke-LauncherRemoteCommand @transport
