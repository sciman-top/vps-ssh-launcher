#requires -Version 7
[CmdletBinding()]
param(
  [string]$Config,
  [Parameter(Mandatory = $true)]
  [ValidateSet("bwg", "zz")]
  [string]$Profile,
  [int]$ObfsPort = 8444,
  [string]$MasqueradeUrl
)

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
. (Join-Path $PSScriptRoot "lib\project_environment.ps1")
. (Join-Path $PSScriptRoot "lib\proxy_firewall_contract.ps1")
# The managed vhosts must negotiate the same TLS 1.2 suites as the REALITY
# fallback target; divergence splits the fleet into two observable groups from
# a single ClientHello per IP:port. The expected list comes from the same
# contract the lanes render, so the gate cannot drift from the projectors.
. (Join-Path $PSScriptRoot "lib\proxy_tls_contract.ps1")
$tlsCiphers = Get-ProxyTlsCipherSuite
$verifiedTlsHelper = Get-VerifiedLocalTlsCaPython
$firewallContract = Get-ProxyFirewallContract -Profile $Profile
$liveFirewallPython = Get-ProxyFirewallLiveStatePython

Initialize-WindowsProcessEnvironment
$script:Python = Resolve-ProjectPython -ProjectRoot $repoRoot -AllowPyLauncher
$Config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot -Config $Config
if (-not (Test-Path -LiteralPath $Config)) {
  throw "Config file not found: $Config"
}

$proxyTlsPortsPath = Join-Path $PSScriptRoot "lib\proxy_tls_ports.py"
$proxyTlsPortsB64 = [Convert]::ToBase64String(
  [Text.Encoding]::UTF8.GetBytes((Get-Content -Raw -LiteralPath $proxyTlsPortsPath))
)
if (-not $MasqueradeUrl) {
  $MasqueradeUrl = @{
    "bwg" = "https://fq.sciman.top:33387/"
    "zz"  = "https://zz.sciman.top:12378/"
  }[$Profile]
}
if ($MasqueradeUrl -notmatch '^https://[A-Za-z0-9.:/_-]+$') {
  throw "-MasqueradeUrl must be an https:// URL literal without shell syntax."
}
# The REALITY fallback must keep relaying to this host's own camouflage vhost.
# vasma rewrites both `target` and `serverNames` from whatever domain the
# operator answers at reinstall time; picking a public third-party site would
# make 443 present that site's certificate under our SNI, which is the most
# obvious REALITY signature an active prober can look for.
$realityHost = ([uri]$MasqueradeUrl).Host
if (-not $realityHost) {
  throw "-MasqueradeUrl must contain a host name."
}
# Both profiles carry a Cloudflare fallback lane since the zz parity work
# (bwg=cdn.sciman.top, zz=zzcdn.sciman.top); an empty host skips the section
# so each profile keeps reporting exactly the lanes it actually runs.
$cdnHost = @{ bwg = "cdn.sciman.top"; zz = "zzcdn.sciman.top" }[$Profile]
$mergedSub = "1"
# Standby entry: the alternate-name recovery URL from the published file. The
# lane owns that file on the workstation, while this gate runs on the host, so
# the profile's expected standby is restated here and rendered into the payload
# exactly like the CDN host. Keeping it out of the loopback fetch means the
# host never depends on the client's copy of a credential-bearing file.
$mergedStandby = @{
  bwg = "static.sciman.top:33387"
  zz  = "static-zz.sciman.top:12378"
}[$Profile]
# Single source of truth for the per-profile Google/Gemini/Anthropic IPv4
# pin list. The xray lane's routing rule must match it on both hosts: zz's
# manually-managed xray lane silently carried bwg's 14-entry list until the
# 2026-11-02 convergence, and nothing else audits this contract.
. (Join-Path $PSScriptRoot "lib\proxy_google_ipv4_domains.ps1")
$googleDomainsJson = $GoogleIpv4DomainsByProfile[$Profile] | ConvertTo-Json -Compress
if ($googleDomainsJson -notmatch '^\["[a-z0-9.\-]+"(,"[a-z0-9.\-]+")*\]$') {
  throw "Refusing to inject an unexpected google ipv4 domain list: $googleDomainsJson"
}
$firewallRulesText = (New-ProxyFirewallRules -Profile $Profile).Replace("`r`n", "`n").Replace("`r", "`n")
$firewallRulesSha = (
  [BitConverter]::ToString(
    [Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($firewallRulesText))
  )
).Replace("-", "").ToLowerInvariant()
$firewallTcpLiteral = $firewallContract.TcpPorts -join ' '
$firewallUdpLiteral = $firewallContract.UdpPorts -join ' '
$firewallBridgeLiteral = $firewallContract.LocalBridgeSidecarTcpPorts -join ' '
$firewallExpectedUnitB64 = [Convert]::ToBase64String(
  [Text.Encoding]::UTF8.GetBytes(
    (New-ProxyFirewallUnit).Replace("`r`n", "`n").Replace("`r", "`n")
  )
)
$cdnContractPython = @'
import base64
import glob
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

conf_dir, frag_path = sys.argv[1], sys.argv[2]
cdn_host = sys.argv[3] if len(sys.argv) > 3 else ''
base = ''
for path in sorted(glob.glob(conf_dir + '/*.json')):
    if base:
        break
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for entry in data.get('inbounds', []) or []:
        if base:
            break
        if entry.get('protocol') != 'vless':
            continue
        for client in (entry.get('settings') or {}).get('clients') or []:
            if client.get('id'):
                base = client['id']
                break
frag_id = ''
config_path = ''
listen = ''
security = ''
network = ''
port = None
tag = ''
client_count = 0
try:
    frag = json.load(open(frag_path, encoding='utf-8'))
    first = (frag.get('inbounds') or [{}])[0]
    frag_id = ((first.get('settings') or {}).get('clients') or [{}])[0].get('id', '')
    config_path = (first.get('streamSettings') or {}).get('wsSettings', {}).get('path', '')
    listen = first.get('listen', '')
    security = (first.get('streamSettings') or {}).get('security', 'none')
    network = (first.get('streamSettings') or {}).get('network') or 'tcp'
    port = first.get('port')
    tag = first.get('tag') or ''
    client_count = len((first.get('settings') or {}).get('clients') or [])
except Exception:
    pass
published_path = ''
published_security = ''
published_type = ''
published_host = ''
published_port = None
subscription_root = Path(conf_dir) / 'subscribe'
for sub_path in sorted(subscription_root.rglob('*')):
    if not sub_path.is_file() or sub_path.stat().st_size > 5 * 1024 * 1024:
        continue
    try:
        raw = sub_path.read_bytes()
        candidate = raw.decode('utf-8').strip()
        # vasma can wrap the base64 subscription. Decode the full file so a
        # path split onto its last line is compared instead of being lost.
        if 'vless://' not in candidate and not candidate.lower().startswith('http'):
            compact = b''.join(raw.split())
            candidate = base64.b64decode(
                compact + b'=' * (-len(compact) % 4)
            ).decode()
        if 'vless://' not in candidate:
            continue
        for line in candidate.splitlines():
            if not line.startswith('vless://'):
                continue
            parsed = urlparse(line)
            # The share link's host is the Cloudflare edge proxy; the WS
            # `host` parameter carries the public CDN name. vasma uses the
            # same workspace-internal address in this fragment as the CDN
            # vhost, so do not require either IPv4 resolution to match it.
            if parsed.port != 2087:
                continue
            # parse_qs already decodes the path. Calling unquote again would
            # turn %252F into '/', making a literal %2F match a separator.
            query = parse_qs(parsed.query)
            published_path = (query.get('path') or [''])[0]
            published_security = (query.get('security') or [''])[0]
            published_type = (query.get('type') or [''])[0]
            published_host = (query.get('host') or [''])[0]
            published_port = parsed.port
            if published_path:
                break
    except (OSError, UnicodeError, ValueError):
        continue
    if published_path:
        break
inbound_contract = (
    tag == 'vps-launcher-cdn-ws'
    and listen == '127.0.0.1'
    and type(port) is int
    and port == 45989
    and network == 'ws'
    and security == 'none'
    and bool(config_path)
    and client_count >= 1
)
if not base:
    print('base-missing')
elif not frag_id:
    print('fragment-missing')
elif base != frag_id:
    print('mismatch')
elif not inbound_contract:
    print('inbound-contract')
elif published_path and published_path != config_path:
    print('path-mismatch')
elif (
    published_path
    and published_security == 'tls'
    and published_type == 'ws'
    and published_host == cdn_host
    and published_port == 2087
    and config_path == published_path
    and inbound_contract
):
    print('ok')
elif published_path:
    print('published-contract-mismatch')
else:
    print('ok')
'@

# Supply-chain lane inputs: the projected weekly vasma updater is the repo
# source verbatim (LF-normalized; the projector validates the pin anchors in
# the source rather than substituting anything), and its cron line is fully
# deterministic from the projector's canonical schedule. Neither file is in
# the CPA doctor hash pairs, so this gate is their only drift auditor. The
# canonical schedule is parsed from the projector instead of restated here.
$updaterSourceText = (
  Get-Content -LiteralPath (Join-Path $PSScriptRoot "remote\v2ray-agent-script-update.sh") -Raw
).Replace("`r`n", "`n").Replace("`r", "`n")
$updaterSha = (
  [BitConverter]::ToString(
    [Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($updaterSourceText))
  )
).Replace("-", "").ToLowerInvariant()
$updaterScheduleMatch = [regex]::Match(
  (Get-Content -LiteralPath (Join-Path $PSScriptRoot "v2ray_agent_script_update_cron.ps1") -Raw),
  '\$Schedule = "([^"]+)"'
)
if (-not $updaterScheduleMatch.Success) {
  throw "Canonical v2ray updater schedule not found in v2ray_agent_script_update_cron.ps1"
}
$updaterScriptPath = "/usr/local/sbin/vps-launcher-v2ray-agent-update.sh"
# Real newlines (bash printf emitted them), not escaped \n sequences.
$updaterCronText = "SHELL=/bin/bash`n" + $updaterScheduleMatch.Groups[1].Value + " root /bin/bash $updaterScriptPath --apply`n"
$updaterCronSha = (
  [BitConverter]::ToString(
    [Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($updaterCronText))
  )
).Replace("-", "").ToLowerInvariant()
$v2raySourcePinPath = Join-Path $PSScriptRoot "remote\v2ray-agent-source-pin.json"
$v2raySourcePin = Get-Content -LiteralPath $v2raySourcePinPath -Raw | ConvertFrom-Json
$expectedV2rayInstallSha = [string]$v2raySourcePin.install_sha256
if ($expectedV2rayInstallSha -notmatch '^(?i:[0-9a-f]{64})$') {
  throw "Invalid v2ray-agent install_sha256 in $v2raySourcePinPath"
}

# Read-only drift gate for the anti-blocking lanes. A vasma reinstall or
# a menu re-configuration regenerates the REALITY source configs (restoring the
# empty shortId) and can re-fetch the decoy site, silently undoing the hooks
# without touching any service: everything keeps "working" while the endpoint
# gets noisier to probe. Nothing else in the fleet notices that, so this lane
# reports a single greppable verdict the operator can wire into a patrol.
#
# It never writes. `HARDENING_DRIFT=NONE` is the clean verdict;
# `HARDENING_DRIFT=<lane,...>` names what regressed and which script re-applies
# it, so the fix is a copy of the command rather than a memory exercise.
#
# nginx-stealth carries an independent floor on top of its derived port list:
# every TLS port `nginx -T` serves must answer unknown SNI with a clean
# failure. The derived list alone reported stealth=applied on zz while 12378
# answered CN=zz.sciman.top for any name (2026-11-15).
$remoteCommand = @'
#!/usr/bin/env bash
set -Eeuo pipefail
OBFS_PORT="__OBFS_PORT__"
EXPECTED_MASQUERADE_URL="__EXPECTED_MASQUERADE_URL__"
EXPECTED_REALITY_HOST="__EXPECTED_REALITY_HOST__"
CDN_HOST="__CDN_HOST__"
MERGED_SUB="__MERGED_SUB__"
MERGED_STANDBY="__MERGED_STANDBY__"
XRAY_CONF="${VPS_DRIFT_XRAY_CONF:-/etc/v2ray-agent/xray/conf}"
SB_SOURCE_DIR="${VPS_DRIFT_SB_SOURCE_DIR:-/etc/v2ray-agent/sing-box/conf/config}"
NGINX_ROOT="${VPS_DRIFT_NGINX_ROOT:-/usr/share/nginx/html}"
NGINX_CONF_D="${VPS_DRIFT_NGINX_CONF_DIR:-/etc/nginx/conf.d}"
DPKG_EXCLUDE_CONF="${VPS_DRIFT_DPKG_CONF:-/etc/dpkg/dpkg.cfg.d/vps-launcher-camouflage}"
drift=()

echo '==camouflage-page=='
root_index="$NGINX_ROOT/index.html"
decoy_index="$NGINX_ROOT/en/index.html"
cam_state=ok
if [ ! -f "$root_index" ]; then
    echo 'camouflage=missing-root'
    cam_state=drift
elif grep -qE 'Welcome to nginx!|If you see this page' "$root_index" 2>/dev/null; then
    echo 'camouflage=stock-default'
    cam_state=drift
elif [ ! -f "$decoy_index" ]; then
    # A vasma reinstall that re-fetched the decoy can drop en/ while the root
    # page survives; that breaks the next promotion, so surface it as drift.
    echo 'camouflage=decoy-source-missing'
    cam_state=drift
elif ! cmp -s "$root_index" "$decoy_index"; then
    # A root page that is neither stock nor the current decoy is still a
    # plausible site; report it but keep the verdict distinct so an operator
    # can tell "someone customised it" from "the lane was reverted".
    echo 'camouflage=root-differs-from-decoy'
else
    echo 'camouflage=ok'
fi
# Stock nginx artifacts in the root are the other half of the default-page
# fingerprint: 50x.html answers 200 on every vhost that serves this root and
# comes back with an nginx (re)install, so its presence is drift.
for stock_file in 50x.html index.nginx-debian.html; do
    if [ -e "$NGINX_ROOT/$stock_file" ] || [ -L "$NGINX_ROOT/$stock_file" ]; then
        # A conf-referenced 50x.html is the case nginx_camouflage_site.ps1
        # deliberately keeps (removing it would turn 5xx bodies into 404s);
        # only an unreferenced stock artifact is drift, so the lane and this
        # gate converge instead of fighting over a referenced file.
        if [ "$stock_file" = '50x.html' ] &&
           grep -rq -- '50x\.html' "$NGINX_CONF_D" 2>/dev/null; then
            echo "camouflage=stock-artifact-kept-referenced file=$stock_file"
        else
            echo "camouflage=stock-artifact file=$stock_file"
            cam_state=drift
        fi
    fi
done
# The stock pages are package payload: every nginx upgrade re-unpacks them and
# reverts the promotion (monthly maintenance upgraded nginx 1.31.x -> 1.31.8
# on 2026-11-01 and both hosts flipped back to "Welcome to nginx!" while every
# service stayed green). The camouflage lane therefore projects a dpkg
# path-exclude for exactly those files; without it the next upgrade silently
# undoes the lane again, so its absence is drift in its own right.
dpkg_hits=0
for exclude_line in \
    'path-exclude=/usr/share/nginx/html/index.html' \
    'path-exclude=/usr/share/nginx/html/50x.html' \
    'path-exclude=/usr/share/nginx/html/index.nginx-debian.html'; do
    if [ -f "$DPKG_EXCLUDE_CONF" ] && grep -Fqx -- "$exclude_line" "$DPKG_EXCLUDE_CONF"; then
        dpkg_hits=$((dpkg_hits + 1))
    fi
done
case "$dpkg_hits" in
    3) echo 'dpkg_exclude=present' ;;
    0) echo 'dpkg_exclude=missing' ;;
    *) echo 'dpkg_exclude=partial' ;;
esac
if [ "$dpkg_hits" -ne 3 ]; then
    cam_state=drift
fi
# Template-distribution residue (PSD sources, theme zip bundles, macOS
# __MACOSX sidecars, and the builder's Dockerfile/README/manifest/service-worker
# files) is a hand-assembled-decoy tell that an active prober exposes by
# requesting a raw asset path. A vasma reinstall re-fetches the decoy template
# and brings this back, so its reappearance is drift and re-running the
# camouflage lane quarantines it. Recursive except the `s/` subtree, and never
# when a served page references the item, so live content that ships a theme
# asset is not flagged.
residue_drift=0
while IFS= read -r item; do
    [ -n "$item" ] || continue
    rel="${item#"$NGINX_ROOT/"}"
    base="$(basename "$item")"
    # PSD sources, archiver/thumbnail sidecars and the builder `check` marker
    # are never served content, so a textual "reference" to them cannot make
    # them live: report and move on (prose containing the word "check" must
    # not protect the 0-byte marker file).
    case "$item" in
        *.psd|*.PSD|*/.DS_Store|*/Thumbs.db|*/__MACOSX|*/check|*/.|*/._*)
            echo "camouflage=residue file=$rel"
            residue_drift=1
            continue ;;
    esac
    if grep -rIl --exclude-dir=s -- "$rel" "$NGINX_ROOT"/*.html "$NGINX_ROOT"/en 2>/dev/null | head -n1 | grep -q . ||
       grep -rIl --exclude-dir=s -- "$base" "$NGINX_ROOT"/*.html "$NGINX_ROOT"/en 2>/dev/null | head -n1 | grep -q .; then
        continue
    fi
    echo "camouflage=residue file=$rel"
    residue_drift=1
done < <(find "$NGINX_ROOT" -path "$NGINX_ROOT/s" -prune -o \
    \( -iname '*.psd' -o -iname '*.zip' -o -iname 'README.md' \
       -o -iname 'Dockerfile' -o -iname 'manifest.json' \
       -o -iname 'precache-manifest.*' -o -iname '*.worker.js' \
       -o -iname '.DS_Store' -o -iname 'Thumbs.db' -o -name '._*' \
       -o -iname '__MACOSX' -o -iname 'psd' -o -iname 'check' \) -print 2>/dev/null)
if [ "$residue_drift" -eq 1 ]; then
    cam_state=drift
fi
# The camouflage page alone is not enough: an unknown path must answer with the
# site's own branded 404, not nginx's stock "<center>nginx</center>" error page.
# That default page is an active-probe tell, and a reinstall that drops the
# http-level error_page drop-in restores it while every service stays green.
if [ -f "$NGINX_ROOT/404.html" ] &&
   [ -f "$NGINX_CONF_D/vps-launcher-camouflage-errors.conf" ] &&
   grep -qE 'error_page[[:space:]]+404([[:space:]]+=[0-9]+)?[[:space:]]+/404\.html' \
       "$NGINX_CONF_D/vps-launcher-camouflage-errors.conf" 2>/dev/null; then
    echo 'camouflage=404-branded'
else
    echo 'camouflage=404-stock-tell'
    cam_state=drift
fi
# A version string is the one byte-level tell that needs no request craft: TLS
# and every nginx listener answer `Server: nginx` without a version only when
# the http-level server_tokens override is loaded. vasma rewrites or a lane
# re-render can drop it, and the TLS lanes keep answering 200s meanwhile.
if nginx -T 2>/dev/null | grep -Eiq '^[[:space:]]*server_tokens[[:space:]]+off[[:space:]]*;'; then
    echo 'camouflage=server-tokens-off'
elif nginx -T 2>/dev/null | grep -Eiq '^[[:space:]]*server_tokens[[:space:]]+on[[:space:]]*;'; then
    echo 'camouflage=server-tokens-on'
    cam_state=drift
else
    echo 'camouflage=server-tokens-unknown'
fi
if [ "$cam_state" = 'drift' ]; then
    drift+=('camouflage')
fi

echo '==reality-shortid=='
empty_xray="$(python3 - "$XRAY_CONF" <<'PY'
import glob, json, os, sys
conf = sys.argv[1]
found = 0
invalid = False
for path in glob.glob(os.path.join(conf, '*.json')):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        invalid = True
        continue
    for ib in data.get('inbounds', []) or []:
        rs = (ib.get('streamSettings') or {}).get('realitySettings')
        if not rs:
            continue
        if '' in (rs.get('shortIds') or []):
            found += 1
print(found)
raise SystemExit(2 if invalid else 0)
PY
)" || empty_xray=error
empty_sb="$(python3 - "$SB_SOURCE_DIR" <<'PY'
import glob, json, os, sys
root = sys.argv[1]
found = 0
invalid = False
for path in glob.glob(os.path.join(root, '*.json')):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        invalid = True
        continue
    for ib in data.get('inbounds', []) or []:
        reality = ((ib.get('tls') or {}).get('reality')) or {}
        if '' in (reality.get('short_id') or []):
            found += 1
print(found)
raise SystemExit(2 if invalid else 0)
PY
)" || empty_sb=error
echo "xray_empty_short_id=${empty_xray}"
echo "singbox_empty_short_id=${empty_sb}"
# Upstream hex-decodes every shortId into a zeroed 8-byte id, padding the
# RIGHT side, so a short value is a complete id padded with zeros: "17" IS
# "17000000000000" + "00" (the same 8 bytes), not a distinct longer id. A
# 2-, 4- or 14-hex value left by a menu edit or a template swap is therefore
# invisible to the empty-shortId check above while carrying a handful of
# bits at most. vasma and this repo emit 16, so anything shorter is drift.
# The same pass reads the two knobs upstream comments out of
# any recommended use: minClientVer and maxTimeDiff are evaluated only AFTER the
# AEAD handshake, so they cannot stop a probe; when set, they only widen the set
# of ClientHellos that get relayed into the fallback path. Absent/zero is the
# posture this fleet keeps (2026-11-18), so a set value is drift, not a typo.
reality_params="$(python3 - "$XRAY_CONF" "$SB_SOURCE_DIR" <<'PY_REALITY_PARAMS'
import glob
import base64
import json
import os
import sys

xray_dir, sb_dir = sys.argv[1:3]
short_len, minver, maxdiff, invalid = [], [], [], False


def ids_of(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def short_id_problems(ids):
    bad = []
    for value in ids:
        if not isinstance(value, str) or not value:
            continue
        if not all(ch in "0123456789abcdefABCDEF" for ch in value) or len(value) % 2:
            bad.append("hex")
        elif len(value) < 16:
            bad.append("short")
    return bad


for path in glob.glob(os.path.join(xray_dir, '*.json')):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        invalid = True
        continue
    for ib in data.get('inbounds', []) or []:
        rs = (ib.get('streamSettings') or {}).get('realitySettings')
        if not rs:
            continue
        port = str(ib.get('port'))
        ids = ids_of(rs.get('shortIds'))
        if short_id_problems(ids):
            short_len.append(port)
        if str(rs.get('minClientVer') or '').strip():
            minver.append(port)
        try:
            diff = int(rs.get('maxTimeDiff') or 0)
        except (TypeError, ValueError):
            diff = 1
        if diff != 0:
            maxdiff.append(port)

for path in glob.glob(os.path.join(sb_dir, '*.json')):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        invalid = True
        continue
    for ib in data.get('inbounds', []) or []:
        reality = (ib.get('tls') or {}).get('reality') or {}
        if not reality:
            continue
        if short_id_problems(ids_of(reality.get('short_id'))):
            short_len.append(str(ib.get('listen_port')))

print('short=' + ','.join(short_len))
print('minver=' + ','.join(minver))
print('maxdiff=' + ','.join(maxdiff))
raise SystemExit(2 if invalid else 0)
PY_REALITY_PARAMS
)" || reality_params='invalid'
reality_param() {
    printf '%s\n' "$reality_params" | sed -n "s/^$1=//p"
}
if [ "$reality_params" = 'invalid' ]; then
    echo 'reality_params=invalid'
    drift+=('reality-params')
    drift+=('reality-shortid')
else
    echo "reality_shortid_short=$(reality_param short)"
    echo "reality_minclientver=$(reality_param minver)"
    echo "reality_maxtimediff=$(reality_param maxdiff)"
    if [ -n "$(reality_param short)" ]; then
        drift+=('reality-shortid')
    fi
    # minClientVer / maxTimeDiff have their own lane: they are cleared by
    # reality_params_harden.ps1, while shortIds stay in the subscription and need
    # a coordinated republish, so the two must not collapse into one verdict.
    if [ -n "$(reality_param minver)" ] || [ -n "$(reality_param maxdiff)" ]; then
        drift+=('reality-params')
    fi
fi

echo '==reality-target=='
target_state="$(python3 - "$XRAY_CONF" "$SB_SOURCE_DIR" "$EXPECTED_REALITY_HOST" <<'PY'
import glob
import base64
import json
import os
import sys

xray_dir, sb_dir, expected = sys.argv[1:4]
rows = []
invalid = False


def host_of(value):
    value = str(value or '').strip()
    if not value:
        return ''
    if value.startswith('[') and ']' in value:
        return value[1:value.index(']')]
    if value.count(':') == 1:
        return value.split(':', 1)[0]
    return value


for path in sorted(glob.glob(os.path.join(xray_dir, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        invalid = True
        continue
    for ib in data.get('inbounds', []) or []:
        rs = (ib.get('streamSettings') or {}).get('realitySettings')
        if not rs:
            continue
        # `dest` is the historical alias of `target`; vasma already writes the
        # new name, but a hand-edited or older tree may still carry the old one.
        target = rs.get('target') or rs.get('dest') or ''
        names = [str(name) for name in (rs.get('serverNames') or [])]
        ok = host_of(target) == expected and expected in names
        rows.append(
            f"xray port={ib.get('port')} target={target or 'none'} "
            f"server_names={','.join(names) or 'none'} state={'ok' if ok else 'drift'}"
        )

for path in sorted(glob.glob(os.path.join(sb_dir, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        invalid = True
        continue
    for ib in data.get('inbounds', []) or []:
        tls = ib.get('tls') or {}
        reality = tls.get('reality') or {}
        if not reality or not reality.get('enabled'):
            continue
        handshake = reality.get('handshake') or {}
        server = str(handshake.get('server') or '')
        port = handshake.get('server_port')
        target = f"{server}:{port}" if server and port else server
        name = str(tls.get('server_name') or '')
        ok = host_of(target) == expected and name == expected
        rows.append(
            f"sing-box port={ib.get('listen_port')} target={target or 'none'} "
            f"server_name={name or 'none'} state={'ok' if ok else 'drift'}"
        )

for row in rows:
    print(row)
if invalid:
    print('reality_target=invalid')
elif not rows:
    print('reality_target=not-applicable')
elif all(row.endswith('state=ok') for row in rows):
    print('reality_target=ok')
else:
    print('reality_target=drift')
PY
)" || target_state='reality_target=invalid'
printf '%s\n' "$target_state"
if ! printf '%s\n' "$target_state" | grep -qE '^reality_target=(ok|not-applicable)$'; then
    drift+=('reality-target')
fi

echo '==reality-flow=='
# The TCP REALITY lane is the Vision lane: without `flow: xtls-rprx-vision`
# it degrades to plain VLESS-over-TLS, whose inner-handshake shape is the
# TLS-in-TLS signature upstream calls "obvious and already targeted". vasma
# regenerates `02/07` from its menu answers, so a re-configuration can drop the
# per-client flow while the inbound keeps serving traffic and every other lane
# stays green. This is an operator decision (answer `y` to the Vision prompt or
# restore the field and `xray run -test`), never a blind lane replay.
reality_flow_state="$(python3 - "$XRAY_CONF" "$SB_SOURCE_DIR" <<'PY'
import glob
import base64
import json
import os
import sys

xray_dir, sb_dir = sys.argv[1:3]
rows = []
invalid = False

for path in sorted(glob.glob(os.path.join(xray_dir, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        invalid = True
        continue
    for ib in data.get('inbounds', []) or []:
        stream = ib.get('streamSettings') or {}
        if stream.get('security') != 'reality':
            continue
        if (stream.get('network') or 'tcp') != 'tcp':
            continue
        clients = (ib.get('settings') or {}).get('clients') or []
        if not clients:
            continue
        flows = [str((client or {}).get('flow') or '') for client in clients]
        ok = all(flow == 'xtls-rprx-vision' for flow in flows)
        rows.append(
            'xray port=%s flow=%s state=%s'
            % (ib.get('port'), ','.join(flow or 'none' for flow in flows), 'ok' if ok else 'drift')
        )

for path in sorted(glob.glob(os.path.join(sb_dir, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        invalid = True
        continue
    for ib in data.get('inbounds', []) or []:
        reality = ((ib.get('tls') or {}).get('reality')) or {}
        if not reality or not reality.get('enabled'):
            continue
        users = ib.get('users') or []
        if not users:
            continue
        flows = [str((user or {}).get('flow') or '') for user in users]
        ok = all(flow == 'xtls-rprx-vision' for flow in flows)
        rows.append(
            'sing-box port=%s flow=%s state=%s'
            % (ib.get('listen_port'), ','.join(flow or 'none' for flow in flows), 'ok' if ok else 'drift')
        )

for row in rows:
    print(row)
if invalid:
    print('reality_flow=invalid')
elif not rows:
    print('reality_flow=not-applicable')
elif all(row.endswith('state=ok') for row in rows):
    print('reality_flow=ok')
else:
    print('reality_flow=drift')
PY
)" || reality_flow_state='reality_flow=invalid'
printf '%s\n' "$reality_flow_state"
if ! printf '%s\n' "$reality_flow_state" | grep -qE '^reality_flow=(ok|not-applicable)$'; then
    drift+=('reality-flow')
fi

echo '==nginx-stealth=='
stealth_rc=0
VERIFY_DIR="$(mktemp -d)" || exit 4
cleanup_verify() { rm -rf -- "$VERIFY_DIR"; }
trap cleanup_verify 0
chmod 700 "$VERIFY_DIR"
mkdir -p "$VERIFY_DIR/ca" "$VERIFY_DIR/leaf"
chmod 700 "$VERIFY_DIR/ca" "$VERIFY_DIR/leaf"
cat > "$VERIFY_DIR/verify_tls.py" <<'PY_VERIFY_TLS'
__VERIFIED_TLS_HELPER__
PY_VERIFY_TLS
stealth_facts="$(printf '%s' '__TLS_PORTS_HELPER_B64__' | base64 -d | python3 - "$XRAY_CONF" "$SB_SOURCE_DIR" "$NGINX_CONF_D" "vps-launcher-stealth,alone,reality-handshake")" || stealth_rc=$?
if [ "$stealth_rc" -ne 0 ]; then stealth_facts='stealth_facts=invalid'; fi
# The shared derivation prints `facts=...`; this gate keys on `stealth_facts=`.
stealth_facts="$(printf '%s\n' "$stealth_facts" | sed 's/^facts=/stealth_facts=/')"
if printf '%s\n' "$stealth_facts" | grep -q '^stealth_facts=invalid$'; then
    echo 'stealth=invalid'
    drift+=('nginx-stealth')
elif printf '%s\n' "$stealth_facts" | grep -q '^stealth_facts=not-applicable$'; then
    echo 'stealth=not-applicable'
else
    stealth_bad=0
    stealth_port=''
    while IFS= read -r stealth_line; do
        case "$stealth_line" in
            port=*) stealth_port="${stealth_line#port=}" ;;
            sni=*)
                stealth_sni="${stealth_line#sni=}"
                # A declared unknown-SNI exception (see floor_skip below) is
                # reached by IP literal: 8443 answers 404 and 28317 answers 401
                # for the real name because they are API/panel frontends, not
                # decoy pages. Holding them to the 200 rule would keep this
                # lane permanently red for a documented decision, so the
                # exemption is honoured here as well instead of only in the
                # floor that lists it.
                case " ${VPS_DRIFT_UNKNOWN_SNI_EXEMPT:-8443 28317} " in
                    *" $stealth_port "*)
                        echo "stealth_port_exempt port=$stealth_port sni=$stealth_sni"
                        continue ;;
                esac
                stealth_out="$(echo | timeout 8 openssl s_client -connect "127.0.0.1:$stealth_port" \
                    -servername vps-launcher-probe.invalid 2>&1 || true)"
                if printf '%s' "$stealth_out" | grep -q 'BEGIN CERTIFICATE'; then
                    echo "unknown_sni_answered port=$stealth_port"
                    stealth_bad=1
                else
                    echo "unknown_sni_rejected port=$stealth_port"
                fi
                stealth_verify_args="$(cd "$VERIFY_DIR" && VPS_LOCAL_TLS_VERIFY_DIR="$VERIFY_DIR/leaf" python3 - "$NGINX_CONF_D" "$stealth_sni" <<'PY_STEALTH_CERT'
import pathlib
import os
import re
import sys
from verify_tls import verified_tls_curl_args

root = pathlib.Path(sys.argv[1])
host = sys.argv[2]
candidates = []
for path in root.glob("*.conf"):
    try:
        text = path.read_text(errors="replace")
    except OSError:
        continue
    if not re.search(
        # A \b before the host would also match inside static-zz.sciman.top
        # (the "-" before "zz" is a word boundary), pulling a sibling vhost's
        # certificate into this name's candidate set. Require the host to be
        # a complete label instead: not preceded by a word character or a
        # dot/hyphen label separator.
        r"server_name\s+[^;]*(?<![\w.-])" + re.escape(host) + r"\s*;", text
    ):
        continue
    candidates.extend(
        re.findall(r"\bssl_certificate\s+([^;\s]+)\s*;", text)
    )
if len(set(candidates)) != 1:
    raise SystemExit("ambiguous local TLS certificate")
print("\n".join(verified_tls_curl_args(host, candidates[0])))
PY_STEALTH_CERT
)" || { echo "stealth_tls_unverified port=$stealth_port"; stealth_bad=1; continue; }
                mapfile -t stealth_curl_args <<<"$stealth_verify_args"
                stealth_header="$(curl -sS "${stealth_curl_args[@]}" -m 8 -D - -o /dev/null \
                    --resolve "$stealth_sni:$stealth_port:127.0.0.1" \
                    "https://$stealth_sni:$stealth_port/" 2>/dev/null |
                    tr -d '\r' | grep -i '^server:' | head -1 || true)"
                if printf '%s' "$stealth_header" | grep -qi 'nginx/[0-9]'; then
                    echo "server_version_leak port=$stealth_port"
                    stealth_bad=1
                fi
                # The reject vhost must not have swallowed the real SNI: the
                # camouflage vhost has to keep answering 200, or the REALITY
                # fallback target is dead while every config check stays green.
                stealth_live="$(curl -sS "${stealth_curl_args[@]}" -m 8 -o /dev/null -w '%{http_code}' \
                    --resolve "$stealth_sni:$stealth_port:127.0.0.1" \
                    "https://$stealth_sni:$stealth_port/" 2>/dev/null || true)"
                if [ "$stealth_live" = '200' ]; then
                    echo "true_sni_ok port=$stealth_port"
                else
                    echo "true_sni_broken port=$stealth_port code=${stealth_live:-none}"
                    stealth_bad=1
                fi
                ;;
        esac
    done <<<"$stealth_facts"
    # Independent floor, added after the 2026-11-15 review: the port list above
    # is derived, so a port nobody thought to derive (zz's subscription port
    # 12378) answered unknown SNI with the host's own certificate while this
    # gate reported stealth=applied. Every TLS port nginx serves must answer
    # unknown SNI with a clean failure, so a lane that later adds a port
    # without a default_server cannot silently reopen that gap.
    # One dumped configuration serves both questions: which ports nginx
    # listens on, and which of those already own a rejecting default_server.
    # A configuration test is deliberately not used here: it would make this
    # read-only gate fail on a broken config instead of reporting it as drift.
    floor_dump="$(nginx -T 2>/dev/null)" || floor_dump=''
    floor_guarded=' '
    if [ -n "$floor_dump" ]; then
        floor_guarded="$(printf '%s\n' "$floor_dump" | awk '
            /^[[:space:]]*server[[:space:]]*\{/ { in_block = 1; block = ""; next }
            in_block == 1 { block = block $0 "\n" }
            /^[[:space:]]*\}[[:space:]]*$/ && in_block == 1 {
                if (block ~ /default_server/ && block ~ /ssl_reject_handshake[[:space:]]+on/) {
                    n = split(block, lines, "\n")
                    for (i = 1; i <= n; i++) {
                        if (match(lines[i], /listen[[:space:]]+([^[:space:];]*:)?[0-9]+/)) {
                            token = substr(lines[i], RSTART, RLENGTH)
                            sub(/^listen[[:space:]]+/, "", token)
                            sub(/^.*:/, "", token)
                            printf " %s ", token
                        }
                    }
                }
                in_block = 0
            }
        ')"
    fi
    floor_bad=0
    floor_checked=0
    # Declared exceptions, not silent ones. 8443 (CPA gateway) and 28317
    # (CPAMC panel) are reached by IP literal, so `ssl_reject_handshake` on
    # unknown SNI would break real clients; they keep a stock vhost by
    # decision (runbook, "explicitly abandoned fingerprints"). Listed here so
    # the exception is visible in the gate instead of a permanently red lane.
    floor_skip=" ${VPS_DRIFT_UNKNOWN_SNI_EXEMPT:-8443 28317} "
    for floor_port in $(printf '%s\n' "$floor_dump" |
        sed -n 's/^[[:space:]]*listen[[:space:]]\+\(\[[^]]*\]:\)\?\([0-9]\+\).*/\2/p' |
        sort -un); do
        [ -n "$floor_port" ] || continue
        case "$floor_guarded" in
            *" $floor_port "*|*" "$floor_port" "*) continue ;;
        esac
        floor_cert="$(echo | timeout 8 openssl s_client -connect "127.0.0.1:$floor_port" \
            -servername vps-launcher-floor.invalid 2>&1 || true)"
        if printf '%s' "$floor_cert" | grep -q 'BEGIN CERTIFICATE'; then
            case "$floor_skip" in
                *" "$floor_port" "*)
                    echo "unknown_sni_answered_allowed port=$floor_port" ;;
                *)
                    echo "unknown_sni_answered_unguarded port=$floor_port"
                    floor_bad=1 ;;
            esac
        fi
        floor_checked=$((floor_checked + 1))
    done
    echo "unknown_sni_floor=checked:$floor_checked unguarded:$floor_bad"
    if [ "$floor_bad" -ne 0 ]; then
        stealth_bad=1
    fi
    if [ -f "$NGINX_CONF_D/vps-launcher-stealth.conf" ]; then
        echo 'stealth_conf=present'
    else
        echo 'stealth_conf=absent'
        stealth_bad=1
    fi
    if [ "$stealth_bad" -eq 0 ]; then echo 'stealth=applied'; else echo 'stealth=drift'; drift+=('nginx-stealth'); fi
fi

echo '==xhttp-front=='
front_state="$(python3 - "$XRAY_CONF" "$NGINX_CONF_D/vps-launcher-xhttp-front.conf" "$NGINX_CONF_D/vps-launcher-zz-xhttp-front.conf" <<'PY'
import glob
import json
import os
import re
import subprocess
import sys

conf_dir = sys.argv[1]
# bwg and zz name the same managed front differently; use whichever exists.
target = next((p for p in sys.argv[2:] if os.path.isfile(p)), sys.argv[2])
inbounds = []
invalid = False
for path in sorted(glob.glob(os.path.join(conf_dir, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        invalid = True
        continue
    for ib in data.get('inbounds', []) or []:
        inbounds.append(ib)


def loopback(value):
    return str(value or '') in ('127.0.0.1', '::1', 'localhost')


entry = None
for ib in inbounds:
    stream = ib.get('streamSettings') or {}
    if stream.get('network') != 'xhttp' or not loopback(ib.get('listen')):
        continue
    if not ((ib.get('settings') or {}).get('clients') or []):
        continue
    entry = ib
    break

if invalid:
    print('xhttp_front=invalid')
    raise SystemExit(0)
if not entry:
    print('xhttp_front=not-applicable')
    raise SystemExit(0)

inner = entry.get('port')
stream = entry.get('streamSettings') or {}
xhttp = stream.get('xhttpSettings') or {}
inner_path = xhttp.get('path')
inner_sni = (stream.get('tlsSettings') or {}).get('serverName') or xhttp.get('host') or ''
conf_text = ''
if os.path.isfile(target):
    try:
        conf_text = open(target, encoding='utf-8').read()
    except OSError:
        conf_text = ''
front = None
match = re.search(r'listen\s+(?:[\d.]+:)?(\d+)\s+ssl;', conf_text)
if match:
    front = int(match.group(1))
conf_inner = None
match = re.search(r'proxy_pass\s+http://127\.0\.0\.1:(\d+);', conf_text)
if match:
    conf_inner = int(match.group(1))
conf_path = None
match = re.search(r'location \^~ (\S+)', conf_text)
if match:
    conf_path = match.group(1)
conf_cert = None
match = re.search(r'ssl_certificate\s+(\S+);', conf_text)
if match:
    conf_cert = match.group(1)
conf_sni = None
match = re.search(r'server_name\s+([^;]+);', conf_text)
if match:
    conf_sni = match.group(1).strip()
cert_ok = False
if conf_cert and inner_sni and conf_sni == inner_sni and os.path.isfile(conf_cert):
    try:
        result = subprocess.run(
            ['openssl', 'x509', '-in', conf_cert, '-noout', '-checkhost', inner_sni],
            capture_output=True, text=True, check=False,
        )
        cert_ok = result.returncode == 0 and 'does match' in result.stdout
    except OSError:
        cert_ok = False

wrapper = None
wrapper_target = None
for ib in inbounds:
    if ib.get('protocol') != 'dokodemo-door':
        continue
    settings = ib.get('settings') or {}
    if str(settings.get('address')) not in ('127.0.0.1', 'localhost'):
        continue
    if loopback(ib.get('listen')):
        continue
    if settings.get('port') in (inner, front):
        wrapper = ib.get('port')
        wrapper_target = settings.get('port')
        break

security = (entry.get('streamSettings') or {}).get('security') or 'none'
xhttp_mode = xhttp.get('mode')
if security == 'tls' and wrapper_target == inner:
    print('xhttp_front=bare')
elif (
    security == 'none'
    and xhttp_mode == 'auto'
    and wrapper_target == front
    and conf_inner == inner
    and front is not None
    and conf_path
    and inner_path
    and conf_path == inner_path
    and cert_ok
):
    # The nginx location prefix must match the xray path exactly: a vasma
    # menu edit that renames the xray path leaves the front proxying to a
    # location nginx no longer routes, killing the lane while both ports
    # stay up.
    print('xhttp_front=applied')
    print(f'front_port={front}')
    print(f'published_port={wrapper}')
elif (
    security == 'none'
    and xhttp_mode == 'auto'
    and wrapper_target == front
    and conf_inner == inner
    and front is not None
):
    print('xhttp_front=path-mismatch')
    print(f'xray_path={inner_path or "none"}')
    print(f'nginx_location={conf_path or "none"}')
elif security == 'none' and xhttp_mode != 'auto':
    print('xhttp_front=server-mode')
    print(f'xray_mode={xhttp_mode or "none"}')
else:
    print('xhttp_front=drift')
PY
)" || front_state='xhttp_front=invalid'
printf '%s\n' "$front_state"
case "$front_state" in
    *'xhttp_front=not-applicable'*) ;;
    *'xhttp_front=applied'*)
        front_port="$(printf '%s\n' "$front_state" | sed -n 's/^front_port=//p')"
        published_port="$(printf '%s\n' "$front_state" | sed -n 's/^published_port=//p')"
        if [ -n "$front_port" ] && ! ss -Hltn 2>/dev/null | awk '{print $4}' | grep -qx "127.0.0.1:$front_port"; then
            echo "front_loopback_not_listening port=$front_port"
            drift+=('xhttp-front')
        fi
        if [ -n "$published_port" ] && ! ss -Hltn 2>/dev/null | awk '{print $4}' | grep -q ":$published_port\$"; then
            echo "published_port_not_listening port=$published_port"
            drift+=('xhttp-front')
        fi
        ;;
    *) drift+=('xhttp-front') ;;
esac

echo '==tls-cipher-surface=='
# Managed vhosts that omit ssl_ciphers inherit the nginx/OpenSSL default, which
# negotiates two extra CBC suites the REALITY fallback target does not. One
# ClientHello per IP:port is then enough to tell 'lane port' from 'decoy site',
# so every projection this repo owns must pin the same list the fallback uses.
cipher_bad=0
expected_ciphers='__TLS_CIPHERS__'
for managed_conf in \
    "$NGINX_CONF_D/vps-launcher-xhttp-front.conf" \
    "$NGINX_CONF_D/vps-launcher-zz-xhttp-front.conf" \
    "$NGINX_CONF_D/vps-launcher-cdn.conf" \
    "$NGINX_CONF_D/vps-launcher-alt-sni.conf" \
    "$NGINX_CONF_D/vps-launcher-alt-sni-sub.conf"; do
    [ -f "$managed_conf" ] || continue
    managed_name="$(basename "$managed_conf")"
    if grep -qE '^[[:space:]]*ssl_ciphers[[:space:]]+' "$managed_conf"; then
        rendered="$(sed -n 's/^[[:space:]]*ssl_ciphers[[:space:]]\+\([^;]*\);.*/\1/p' "$managed_conf" | head -1)"
        if [ "$rendered" = "$expected_ciphers" ]; then
            echo "tls_cipher_ok file=$managed_name"
        else
            echo "tls_cipher_drift file=$managed_name reason=differs"
            cipher_bad=1
        fi
    else
        echo "tls_cipher_drift file=$managed_name reason=absent"
        cipher_bad=1
    fi
done
if [ "$cipher_bad" -eq 0 ]; then
    echo 'tls_cipher_surface=ok'
else
    echo 'tls_cipher_surface=drift'
    drift+=('nginx-stealth')
fi

echo '==reality-alt-sni=='
ALT_MARKER='/etc/v2ray-agent/.vps-launcher-alt-sni'
ALT_VHOST='/etc/nginx/conf.d/vps-launcher-alt-sni.conf'
if [ ! -f "$ALT_MARKER" ]; then
    # The marker records that this lane is expected, but a vasma full
    # reinstall can wipe /etc/v2ray-agent (marker included) while lane
    # artifacts survive elsewhere. A missing marker with live artifacts
    # means this audit would silently retire, so probe for artifacts
    # (deterministic alt vhost, or any REALITY tree carrying more than one
    # serverName) and surface them as drift instead of a quiet not-applied.
    alt_artifacts=0
    if [ -f "$ALT_VHOST" ]; then
        alt_artifacts=1
    else
        alt_artifacts="$(python3 - "$XRAY_CONF" <<'PY'
import glob
import json
import os
import sys

xray_dir = sys.argv[1]
multi = 0
for path in sorted(glob.glob(os.path.join(xray_dir, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for ib in data.get('inbounds', []) or []:
        rs = (ib.get('streamSettings') or {}).get('realitySettings')
        if rs and len(rs.get('serverNames') or []) > 1:
            multi = 1
            break
print(multi)
PY
)" || alt_artifacts=0
    fi
    if [ "$alt_artifacts" = '1' ]; then
        echo 'reality_alt_sni=drift audit-marker-missing-but-lane-artifacts-present'
        drift+=('reality-alt-sni')
    else
        echo 'reality_alt_sni=not-applied'
    fi
else
    alt_name="$(head -1 "$ALT_MARKER" 2>/dev/null | tr -d '[:space:]')"
    echo "alt_sni_name=${alt_name:-unset}"
    alt_missing="$(python3 - "$XRAY_CONF" "$alt_name" <<'PY'
import glob
import json
import os
import sys

xray_dir, alt = sys.argv[1:3]
total = 0
missing = 0
for path in sorted(glob.glob(os.path.join(xray_dir, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for ib in data.get('inbounds', []) or []:
        rs = (ib.get('streamSettings') or {}).get('realitySettings')
        if not rs:
            continue
        total += 1
        if alt not in (rs.get('serverNames') or []):
            missing += 1
print('%d/%d' % (total, missing))
PY
)" || alt_missing='0/0'
    # vasma regenerates its REALITY files in place and silently drops unknown
    # serverNames; the marker records that this lane is expected on the host,
    # so a regenerated config is drift instead of a quiet downgrade to a
    # single-SNI fleet.
    if [ -z "$alt_name" ] || [ "${alt_missing%%/*}" = '0' ] || [ "${alt_missing##*/}" != '0' ]; then
        echo "reality_alt_sni=drift missing=$alt_missing"
        drift+=('reality-alt-sni')
    else
        echo "reality_alt_sni=ok missing=$alt_missing"
    fi
    # The on-disk vhost is the projection truth and deterministic; a
    # transient nginx -T failure here once masked an on-disk-ok vhost as
    # "missing" (single false reality-alt-sni report, 2026-11-02). Keep the
    # loaded-config cross-check, but distinguish a tool failure from a
    # genuine loaded-config miss instead of folding both into drift.
    if grep -qs "server_name $alt_name;" "$ALT_VHOST"; then
        echo 'alt_vhost=ok'
    else
        echo "alt_vhost=missing name=$alt_name"
        drift+=('reality-alt-sni')
    fi
    loaded_config="$(nginx -T 2>/dev/null)" || loaded_config=''
    if [ -n "$loaded_config" ]; then
        # grep -q would exit at the first match and SIGPIPE the still-writing
        # dump into a false "missing" (the 2026-11-02 single false
        # reality-alt-sni had this shape); judge the captured variable instead.
        case "$loaded_config" in
            *"server_name $alt_name;"*)
                echo 'alt_vhost_loaded=ok'
                ;;
            *)
                echo "alt_vhost_loaded=missing name=$alt_name"
                drift+=('reality-alt-sni')
                ;;
        esac
    else
        echo 'alt_vhost_loaded=tool-error'
    fi
    # The alternate name must also terminate TLS on the recovery entry the
    # failover runbook hands out. Serving it only on the REALITY fallback port
    # left clients to guess a port, and zz published a :12378 URL whose
    # certificate did not cover the name at all, so the standby is audited as a
    # served certificate rather than as a file that happens to exist.
    #
    # bwg's fallback port IS its subscription port (33387), so there is no
    # separate standby server there and the fallback vhost above already proves
    # it. Only a port where the lane had to project an extra vhost needs the
    # check.
    ALT_FALLBACK_PORT="$(python3 - "$XRAY_CONF" <<'PY_ALT_PORT'
import glob
import json
import os
import sys

for path in sorted(glob.glob(os.path.join(sys.argv[1], '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for ib in data.get('inbounds', []) or []:
        rs = (ib.get('streamSettings') or {}).get('realitySettings')
        if not rs:
            continue
        target = str(rs.get('target') or rs.get('dest') or '')
        if target.count(':') == 1:
            print(target.rsplit(':', 1)[1])
            raise SystemExit(0)
PY_ALT_PORT
    )"
    standby_port="$(python3 - "$NGINX_CONF_D/subscribe.conf" <<'PY_SUB_PORT'
import re
import sys

try:
    text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
except OSError:
    raise SystemExit(0)
for line in text.splitlines():
    line = line.strip()
    if not line.startswith("listen "):
        continue
    match = re.search(r"listen\s+(?:\[[^\]]*\]:)?([\d.]+:)?(\d+)\s+ssl", line)
    if match:
        print(match.group(2))
        raise SystemExit(0)
PY_SUB_PORT
    )"
    STANDBY_VHOST="$NGINX_CONF_D/vps-launcher-alt-sni-sub.conf"
    if [ -n "$standby_port" ] && [ "$standby_port" = "$ALT_FALLBACK_PORT" ]; then
        echo "alt_standby_vhost=not-needed port=$standby_port same-as-fallback"
    elif [ ! -f "$STANDBY_VHOST" ]; then
        echo "alt_standby_vhost=missing port=${standby_port:-none}"
        drift+=('reality-alt-sni')
    elif [ -n "$standby_port" ] &&
         grep -qs "server_name $alt_name;" "$STANDBY_VHOST" &&
         timeout 8 openssl s_client -connect "127.0.0.1:$standby_port" -servername "$alt_name" </dev/null 2>/dev/null |
             openssl x509 -noout -checkhost "$alt_name" 2>/dev/null |
             grep -q 'does match'; then
        echo "alt_standby_vhost=ok port=$standby_port"
    else
        echo "alt_standby_vhost=drift port=${standby_port:-none} name=$alt_name"
        drift+=('reality-alt-sni')
    fi
fi

echo '==xray-port-collision=='
collision_state="$(python3 - "$XRAY_CONF" <<'PY'
import glob
import json
import os
import sys

conf = sys.argv[1]
seen = {}
invalid = False
for path in sorted(glob.glob(os.path.join(conf, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        invalid = True
        continue
    for ib in data.get('inbounds', []) or []:
        port = ib.get('port')
        if not isinstance(port, int) or port <= 0:
            continue
        seen.setdefault(port, []).append(
            f"{os.path.basename(path)}:{ib.get('tag') or ib.get('protocol') or 'untagged'}"
        )
duplicates = [
    f"{port}=" + ",".join(labels)
    for port, labels in sorted(seen.items())
    if len(labels) > 1
]
print(f"xray_duplicate_ports={','.join(duplicates) if duplicates else 'none'}")
raise SystemExit(2 if invalid else 0)
PY
)" || collision_state='xray_duplicate_ports=invalid'
printf '%s\n' "$collision_state"
if ! printf '%s\n' "$collision_state" | grep -q '^xray_duplicate_ports=none$'; then
    drift+=('xray-port-collision')
fi

echo '==hysteria2-obfs=='
fragment="$SB_SOURCE_DIR/98_vps_ssh_launcher_hysteria2_obfs.json"
runtime_config="${VPS_DRIFT_SB_CONF_DIR:-/etc/v2ray-agent/sing-box/conf}/config.json"
base_present=0
base_state=absent
if [ -f "$SB_SOURCE_DIR/06_hysteria2_inbounds.json" ]; then
    base_state="$(python3 - "$SB_SOURCE_DIR/06_hysteria2_inbounds.json" <<'PY'
import json
import sys

try:
    data = json.load(open(sys.argv[1], encoding='utf-8'))
except Exception:
    raise SystemExit(2)
found = any(
    ib.get('type') == 'hysteria2' and ib.get('listen_port') == 443
    for ib in data.get('inbounds', []) or []
)
print('present' if found else 'absent')
PY
    )" || base_state=invalid
    if [ "$base_state" = 'present' ] || [ "$base_state" = 'invalid' ]; then
        base_present=1
    fi
fi
if [ "$base_present" -eq 0 ]; then
    echo 'obfs=not-applicable'
elif [ ! -f "$fragment" ]; then
    echo 'obfs=fragment-missing'
    drift+=('hysteria2-obfs')
else
    # File existence is not the contract: the fragment must still carry a
    # salamander-obfuscated, TLS-enabled hysteria2 inbound on the obfs port
    # with at least one user, or the backup UDP lane is gone while the file
    # and the listener both look fine.
    fragment_state="$(python3 - "$fragment" \
        "$runtime_config" "$OBFS_PORT" <<'PY'
import json
import sys

def configured_hy2(path, port):
    data = json.load(open(path, encoding='utf-8'))
    found = [
        ib for ib in data.get('inbounds', []) or []
        if ib.get('type') == 'hysteria2' and ib.get('listen_port') == port
    ]
    if len(found) != 1:
        return None
    ib = found[0]
    obfs = ib.get('obfs') or {}
    if obfs.get('type') != 'salamander' or not obfs.get('password'):
        return None
    if not ib.get('users') or ((ib.get('tls') or {}).get('enabled') is not True):
        return None
    return (ib.get('users') or [{}])[0].get('password'), obfs.get('password')

source_password = runtime_password = ''
try:
    port = int(sys.argv[3])
    source = configured_hy2(sys.argv[1], port)
    runtime = configured_hy2(sys.argv[2], port)
except Exception:
    raise SystemExit(2)
if source is not None:
    source_password = source[1]
if runtime is not None:
    runtime_password = runtime[1]
if source is not None and runtime is not None and source == runtime:
    print('obfs_contract=ok')
elif source is None:
    print('obfs_contract=source-bad')
elif runtime is None:
    print('obfs_contract=runtime-missing')
else:
    print('obfs_contract=runtime-password-drift')
PY
)" || fragment_state='obfs_contract=invalid'
    echo "$fragment_state"
    if [ "$fragment_state" != 'obfs_contract=ok' ]; then
        drift+=('hysteria2-obfs')
    elif ! obfs_udp_dump="$(ss -lun 2>/dev/null || true)" || ! printf '%s\n' "$obfs_udp_dump" | grep -q ":$OBFS_PORT "; then
        echo 'obfs=fragment-present-not-listening'
        drift+=('hysteria2-obfs')
    else
        echo 'obfs=ok'
    fi
fi

echo '==hysteria2-masquerade=='
if [ "$base_present" -eq 0 ]; then
    echo 'masquerade=not-applicable'
else
    masquerade_state="$(python3 - "$SB_SOURCE_DIR/06_hysteria2_inbounds.json" \
        "$SB_SOURCE_DIR/97_vps_ssh_launcher_singbox_log.json" "$EXPECTED_MASQUERADE_URL" <<'PY'
import json
import os
import sys

base_path, log_path = sys.argv[1:3]
masquerade_ok = False
log_ok = False
url = ''
base_count = 0
try:
    data = json.load(open(base_path, encoding='utf-8'))
    for ib in data.get('inbounds', []) or []:
        if ib.get('type') != 'hysteria2' or ib.get('listen_port') != 443:
            continue
        base_count += 1
        masq = ib.get('masquerade') or {}
        if (
            masq.get('type') == 'proxy'
            and masq.get('rewrite_host') is True
            and str(masq.get('url') or '') == sys.argv[3]
        ):
            masquerade_ok = True
            url = str(masq.get('url'))
    if os.path.isfile(log_path):
        log_ok = json.load(open(log_path, encoding='utf-8')).get('log', {}).get('level') == 'info'
except Exception:
    masquerade_ok = False
    log_ok = False
print(f"masquerade_set={'yes' if masquerade_ok else 'no'}")
print(f"base_count={base_count}")
print(f"log_level_pinned={'yes' if log_ok else 'no'}")
print(f"masquerade_url={url or 'none'}")
PY
    )" || masquerade_state='masquerade=invalid'
    printf '%s\n' "$masquerade_state"
    if ! printf '%s\n' "$masquerade_state" | grep -q '^masquerade_set=yes$' ||
       ! printf '%s\n' "$masquerade_state" | grep -q '^base_count=1$' ||
       ! printf '%s\n' "$masquerade_state" | grep -q '^log_level_pinned=yes$'; then
        drift+=('hysteria2-masquerade')
    fi
fi

echo '==cdn-fallback=='
if [ -z "$CDN_HOST" ]; then
    echo 'cdn=not-applicable'
else
    cdn_ok=1
    cdn_conf="$NGINX_CONF_D/vps-launcher-cdn.conf"
    cdn_frag="$XRAY_CONF/15_vps_ssh_launcher_cdn_ws.json"
    cdn_cert="$(sed -n 's/^\s*ssl_certificate\s\+\([^;]*\);/\1/p' "$cdn_conf" 2>/dev/null | head -1 || true)"
    cdn_server_name="$(sed -n 's/^\s*server_name\s\+\([^;]*\);/\1/p' "$cdn_conf" 2>/dev/null | head -1 || true)"
    cdn_cert_ok=0
    if [ -n "$cdn_cert" ] && [ "$cdn_server_name" = "$CDN_HOST" ] &&
       [ -f "$cdn_cert" ] &&
       openssl x509 -in "$cdn_cert" -noout -checkhost "$CDN_HOST" 2>/dev/null |
       grep -q 'does match'; then
        cdn_cert_ok=1
    fi
    if [ -f "$cdn_conf" ] &&
        grep -q 'listen 2087 ssl;' "$cdn_conf" &&
        grep -q 'proxy_pass http://127.0.0.1:45989;' "$cdn_conf" &&
        grep -q 'proxy_set_header Upgrade \$http_upgrade;' "$cdn_conf" &&
        [ "$cdn_cert_ok" -eq 1 ]; then
        cdn_conf_state='ok'
    else
        cdn_conf_state='drift'
        cdn_ok=0
    fi
    if [ -f "$cdn_frag" ] &&
        grep -q '"vps-launcher-cdn-ws"' "$cdn_frag" &&
        grep -q '"port": 45989' "$cdn_frag"; then
        cdn_inbound_state='ok'
    else
        cdn_inbound_state='drift'
        cdn_ok=0
    fi
    # The fragment reuses the base VLESS credential; if that UUID rotates
    # (vasma reinstall, credential rotation), the fragment keeps serving a
    # dead secret while every file check stays green. Report match state
    # only — the UUID itself never enters the evidence output.
    # The here-string is interpolated by PowerShell, so use a quoted heredoc
    # delimiter for the nested shell payload. An unquoted delimiter lets bash
    # grep for the literal ``$CDN_HOST`` and misreport every published node.
    cdn_uuid_state="$(python3 - "$XRAY_CONF" "$cdn_frag" "$CDN_HOST" <<'PY_CDN_CONTRACT'
__CDN_CONTRACT_PYTHON__
PY_CDN_CONTRACT
)" || cdn_uuid_state='tool-error'
    if [ "$cdn_uuid_state" = 'ok' ]; then
        echo 'cdn_uuid=match'
    else
        echo "cdn_uuid=$cdn_uuid_state"
        cdn_ok=0
    fi
    if ss -Hltn 2>/dev/null | awk '{print $4}' | grep -q ':2087$' &&
        ss -Hltn 2>/dev/null | awk '{print $4}' | grep -qx '127.0.0.1:45989'; then
        cdn_listen_state='up'
    else
        cdn_listen_state='down'
        cdn_ok=0
    fi
    # Query every A/AAAA answer, including CNAME chains. ipaddress does not
    # resolve names, so a CNAME to a non-Cloudflare A or AAAA would otherwise
    # be accepted as proxied, or handed to an invalid-address branch. DNS
    # ambiguity and lookup failure fail closed; no record content is printed.
    cdn_cf_ranges="$(curl -fsS --max-time 12 https://www.cloudflare.com/ips-v4 2>/dev/null || true)"
    cdn_cf_ranges6="$(curl -fsS --max-time 12 https://www.cloudflare.com/ips-v6 2>/dev/null || true)"
    cdn_dns_state="$(CDN_HOST="$CDN_HOST" CDN_CF_RANGES="$cdn_cf_ranges" CDN_CF_RANGES6="$cdn_cf_ranges6" python3 <<'PY_CDN_DNS'
import ipaddress
import os
import socket

host = os.environ['CDN_HOST']
raw_ranges = os.environ.get('CDN_CF_RANGES', '')
raw_ranges6 = os.environ.get('CDN_CF_RANGES6', '')

def cloudflare(address, networks):
    return any(ipaddress.ip_address(address) in network for network in networks)

def resolve(address):
    items = socket.getaddrinfo(address, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    return sorted({item[4][0] for item in items})

def upstream(addresses, networks):
    pending = list(reversed(addresses))
    seen = set()
    found = []
    ambiguous = False
    while pending:
        address = pending.pop()
        if address in seen:
            return None
        seen.add(address)
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            if not address.endswith('.') and address.lower() != host.lower():
                ambiguous = True
                try:
                    pending.extend(reversed(resolve(address)))
                except (socket.gaierror, UnicodeError):
                    return None
            continue
        if ip.version == 4 and cloudflare(str(ip), networks[4]):
            continue
        if ip.version == 6 and cloudflare(str(ip), networks[6]):
            continue
        found.append(str(ip))
    return found if not ambiguous else None

def main():
    try:
        answers = resolve(host)
    except socket.gaierror:
        answers = []
    try:
        networks = [
            ipaddress.ip_network(line.strip(), strict=False)
            for line in raw_ranges.splitlines()
            if line.strip()
        ]
        networks6 = [
            ipaddress.ip_network(line.strip(), strict=False)
            for line in raw_ranges6.splitlines()
            if line.strip()
        ]
        if not answers:
            print('missing')
            return
        if not networks or not networks6:
            print('unverified')
            return
        direct = upstream(answers, {4: networks, 6: networks6})
        if direct is None:
            print('unverified')
        elif direct:
            print('direct-source')
        else:
            print('proxied')
    except (OSError, ValueError, AttributeError):
        print('unverified')

main()
PY_CDN_DNS
)"
    cdn_ip="$(getent ahostsv4 "$CDN_HOST" 2>/dev/null | awk 'NR==1{print $1}' || true)"
    if [ "$cdn_dns_state" != 'proxied' ]; then
        cdn_ok=0
    fi
    # Config, DNS and listeners can all be green while the edge is dead: a
    # zone-wide SSL-mode flip turns every request into a 52x without touching
    # the origin. One edge request per pass is the cheapest end-to-end proof.
    cdn_edge_code="$(curl -s -m 10 -o /dev/null -w '%{http_code}' "https://$CDN_HOST:2087/" 2>/dev/null || true)"
    if [ "$cdn_edge_code" != '200' ]; then
        cdn_ok=0
    fi
    echo "cdn_conf=$cdn_conf_state cdn_inbound=$cdn_inbound_state cdn_listen=$cdn_listen_state cdn_dns=$cdn_dns_state cdn_edge=${cdn_edge_code:-000} cdn_ip=${cdn_ip:-none}"
    if [ "$cdn_ok" -ne 1 ]; then
        drift+=('cdn-fallback')
    fi
fi

echo '==reality-shortid-live=='
# The non-empty shortIds the inbounds actually accept. Both sides are
# normalized with norm() before the set comparison below: upstream pads a
# short id on the RIGHT into its 8 bytes (aa1234 == aa12340000000000, see
# the reality-shortid section above), so the shortest spelling canonicalises
# to itself and only genuinely different ids can compare unequal. Live ids
# are computed once here and consumed by both the merged-sub and the
# vasma-sub checks; the value itself is never printed (redaction contract).
live_shortids="$(python3 - "$XRAY_CONF" "$SB_SOURCE_DIR" <<'PY_SHORTIDS_LIVE'
import glob
import json
import os
import sys


def norm(value):
    text = str(value or '').strip().lower()
    # Upstream decodes the hex into a zeroed 8-byte buffer, so a short id is
    # PADDED ON THE RIGHT (aa1234 == aa12340000000000), never on the left.
    return text.ljust(16, '0') if text else ''


sids = set()
for path in sorted(glob.glob(os.path.join(sys.argv[1], '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for entry in data.get('inbounds', []) or []:
        reality = (entry.get('streamSettings') or {}).get('realitySettings') or {}
        for value in reality.get('shortIds') or []:
            normed = norm(value)
            if normed:
                sids.add(normed)
sb_dir = sys.argv[2] if len(sys.argv) > 2 else ''
if sb_dir and os.path.isdir(sb_dir):
    for path in sorted(glob.glob(os.path.join(sb_dir, '*.json'))):
        try:
            data = json.load(open(path, encoding='utf-8'))
        except Exception:
            continue
        for entry in data.get('inbounds', []) or []:
            reality = (entry.get('tls') or {}).get('reality') or {}
            raw = reality.get('short_id')
            for value in (raw if isinstance(raw, list) else [raw]):
                normed = norm(value)
                if normed:
                    sids.add(normed)
print(','.join(sorted(sids)))
PY_SHORTIDS_LIVE
)" || live_shortids='error'
echo "live_shortid_count=$(printf '%s' "$live_shortids" | awk -F, '{print NF}')"

echo '==merged-sub=='
if [ -z "$MERGED_SUB" ]; then
    echo 'merged_sub=not-applicable'
else
    merged_ok=1
    token_file="${VPS_DRIFT_MERGED_TOKEN_FILE:-/var/lib/vps-ssh-launcher/merged-sub.token}"
    merged_root="${VPS_DRIFT_MERGED_ROOT:-/usr/share/nginx/html}/s/merged"
    token=""
    [ -f "$token_file" ] && token="$(cat "$token_file" 2>/dev/null || true)"
    merged_file="$merged_root/${token:-none}"
    live_uuid="$(python3 - "$XRAY_CONF" <<'PY_MERGED'
import glob
import json
import os
import sys

for path in sorted(glob.glob(os.path.join(sys.argv[1], '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for entry in data.get('inbounds', []) or []:
        stream = entry.get('streamSettings') or {}
        if entry.get('protocol') != 'vless' or (stream.get('security') != 'reality'):
            continue
        for client in (entry.get('settings') or {}).get('clients') or []:
            if client.get('id'):
                print(client['id'])
                raise SystemExit(0)
PY_MERGED
)"
    nodes=0
    file_uuid=""
    if [ -n "$token" ] && [ -f "$merged_file" ]; then
        nodes="$(base64 -d < "$merged_file" 2>/dev/null | grep -cE '^(vless|hysteria2)://' || true)"
        file_uuid="$(base64 -d < "$merged_file" 2>/dev/null |
            sed -n 's/^vless:\/\/\([0-9a-f-]\{36\}\)@.*/\1/p' | head -1 || true)"
    fi
    # The published list carries the alternate-hostname node as well, so the
    # floor is the six lanes; the exact count follows what the host runs.
    alt_expected=""
    [ -f /etc/v2ray-agent/.vps-launcher-alt-sni ] && \
        alt_expected="$(head -1 /etc/v2ray-agent/.vps-launcher-alt-sni | tr -d '[:space:]')"
    alt_node=1
    if [ -n "$alt_expected" ] && [ -f "$merged_file" ]; then
        # Same pipefail discipline as alt_vhost_loaded: decode fully and judge
        # the variable, never grep -q a still-writing stream.
        decoded_list="$(base64 -d < "$merged_file" 2>/dev/null || true)"
        case "$decoded_list" in
            *"sni=$alt_expected"*) : ;;
            *) alt_node=0 ;;
        esac
    fi
    expected_nodes="$(python3 - "$XRAY_CONF" "$SB_SOURCE_DIR" "$NGINX_CONF_D" <<'PY_COUNT'
import glob
import json
import os
import sys

count = 0
front_count = 0
for path in sorted(glob.glob(os.path.join(sys.argv[1], '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for ib in data.get('inbounds', []) or []:
        stream = ib.get('streamSettings') or {}
        clients = (ib.get('settings') or {}).get('clients') or []
        if ib.get('protocol') == 'vless' and clients:
            if (stream.get('network') or 'tcp') == 'tcp' and stream.get('security') == 'reality':
                count += 2 if len(stream.get('realitySettings', {}).get('serverNames') or []) > 1 else 1
            elif stream.get('network') == 'xhttp' and stream.get('security') == 'reality':
                count += 1
            elif stream.get('network') == 'xhttp' and stream.get('security') != 'reality' and str(ib.get('listen') or '') in ('127.0.0.1', '::1', 'localhost'):
                # The inner loopback XHTTP inbound is published through nginx
                # only when one of the managed front files exists.
                front_count += 1
for path in sorted(glob.glob(os.path.join(sys.argv[2], '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for ib in data.get('inbounds', []) or []:
        if ib.get('type') == 'hysteria2' and ib.get('users'):
            count += 1
if front_count == 1 and any(
    os.path.isfile(os.path.join(sys.argv[3], name))
    for name in ('vps-launcher-xhttp-front.conf', 'vps-launcher-zz-xhttp-front.conf')
):
    count += 1
if os.path.isfile(os.path.join(sys.argv[3], 'vps-launcher-cdn.conf')):
    count += 1
print(count)
PY_COUNT
)" || expected_nodes=0
    # The published Vision node has to advertise exactly the flow the live
    # inbound carries. merged_subscription_lane.ps1 now derives it from the
    # config instead of hardcoding `flow=xtls-rprx-vision`, so a list rendered
    # by the previous revision keeps claiming Vision on a host that lost it
    # (and a re-rendered list must lose the claim when the flow is really gone).
    flow_published='absent'
    if [ -n "$token" ] && [ -f "$merged_file" ]; then
        # Read the parameter out of the query string instead of anchoring on
        # `type=tcp` adjacency: the renderer's field order is not the contract,
        # and a future edit that emits `flow` elsewhere in the query would
        # otherwise read as "absent" and mask a stale claim on every pass.
        # The pipeline ends in `grep -o`, which exits 1 when the node carries no
        # flow at all - the common case once the lane is converged. Under
        # `set -Eeuo pipefail` that non-zero would abort the whole gate instead
        # of reporting "absent", so the failure is absorbed here.
        flow_published="$(base64 -d < "$merged_file" 2>/dev/null |
            { grep -E '^vless://' || true; } |
            { grep -F 'security=reality' || true; } |
            { grep -E 'type=tcp' || true; } |
            head -1 |
            sed 's/#.*$//' |
            { grep -o 'flow=[^&]*' || true; } |
            head -1 |
            sed 's/^flow=//' || true)"
        [ -n "$flow_published" ] || flow_published='absent'
    fi
    flow_expected='absent'
    if [ -n "$live_uuid" ]; then
        flow_expected="$(python3 - "$XRAY_CONF" <<'PY_FLOW'
import glob
import json
import os
import sys

for path in sorted(glob.glob(os.path.join(sys.argv[1], '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for entry in data.get('inbounds', []) or []:
        stream = entry.get('streamSettings') or {}
        if entry.get('protocol') != 'vless' or stream.get('security') != 'reality':
            continue
        if (stream.get('network') or 'tcp') != 'tcp':
            continue
        for client in (entry.get('settings') or {}).get('clients') or []:
            if client.get('id'):
                print(client.get('flow') or 'absent')
                raise SystemExit(0)
print('absent')
PY_FLOW
)"
    fi
    # UUID and flow parity were audited here before, but the 2026-11-18
    # rotation incident showed the remaining blind spot: a vasma menu rewrite
    # (or an unre-published rotation) changes the REALITY shortId while the
    # published list keeps handing out the previous one. Clients then fail the
    # handshake as "invalid connection" on both hosts while this gate still
    # reported NONE, because neither side of this check compared ids. The set
    # comparison below closes that gap; only match/mismatch is printed, never
    # the id values themselves.
    file_shortids="$(python3 -c "
import base64, re, sys
raw = sys.stdin.buffer.read()
try:
    txt = base64.b64decode(raw + b'=' * (-len(raw) % 4)).decode('utf-8', 'ignore')
except Exception:
    txt = ''
sids = sorted({m.group(1).lower().ljust(16, '0') for m in re.finditer(r'[?&]sid=([0-9a-f]{1,16})', txt)})
print(','.join(sids))
" < "$merged_file" 2>/dev/null)" || file_shortids='missing'
    if [ -z "$file_shortids" ]; then
        file_shortids='missing'
    fi
    if [ "$live_shortids" = 'error' ] || [ "$file_shortids" != "$live_shortids" ]; then
        merged_shortid_state='mismatch'
    else
        merged_shortid_state='match'
    fi
    if [ "$nodes" = "$expected_nodes" ] && [ -n "$live_uuid" ] && [ "$file_uuid" = "$live_uuid" ] && [ "$alt_node" -eq 1 ] && [ "$flow_published" = "$flow_expected" ] && [ "$merged_shortid_state" = 'match' ]; then
        merged_state='ok'
    else
        # A vasma reinstall can rotate the UUID, the Hysteria2 password or the
        # shortId; the published list then hands every device credentials that
        # no longer authenticate, so a mismatch has to surface as drift.
        merged_state='stale'
        merged_ok=0
    fi
    echo "merged_sub=$merged_state nodes=${nodes:-0} flow_published=${flow_published} flow_live=${flow_expected} merged_sub_shortid=$merged_shortid_state"
    if [ "$merged_ok" -ne 1 ]; then
        drift+=('merged-sub')
    fi
fi

echo '==merged-sub-fetch=='
if [ -z "$MERGED_SUB" ]; then
    echo 'merged_sub_fetch=not-applicable'
else
    merged_token_file="${VPS_DRIFT_MERGED_TOKEN_FILE:-/var/lib/vps-ssh-launcher/merged-sub.token}"
    # Hostname verification needs the distribution trust store; a missing bundle
    # must fail the standby check rather than silently fall back to -k.
    CA_BUNDLE="${VPS_DRIFT_CA_BUNDLE:-/etc/ssl/certs/ca-certificates.crt}"
    merged_token=""
    [ -f "$merged_token_file" ] && merged_token="$(cat "$merged_token_file" 2>/dev/null || true)"
    direct_port="$(python3 - "$NGINX_CONF_D" "$EXPECTED_MASQUERADE_URL" <<'PY'
import glob
import re
import sys

want_host = sys.argv[2].split('://', 1)[-1].split('/', 1)[0].split(':', 1)[0]
for path in sorted(glob.glob(sys.argv[1] + '/*.conf')):
    try:
        text = open(path, encoding='utf-8').read()
    except OSError:
        continue
    if 'ssl_reject_handshake' in text and re.search(r'^[ \t]*server_name[ \t]+' + re.escape(want_host) + r';', text, re.M):
        match = re.search(r'listen\s+(?:[\d.]+:)?(\d+)\s+ssl;', text)
        if match:
            print(match.group(1))
            raise SystemExit(0)
print('')
PY
)"
    fetch_code="$(curl -sS -m 12 --cacert "$CA_BUNDLE" --resolve "$EXPECTED_REALITY_HOST:${direct_port:-443}:127.0.0.1" \
        -o /dev/null -w '%{http_code}' \
        "https://$EXPECTED_REALITY_HOST:${direct_port:-443}/s/merged/$merged_token" 2>/dev/null || true)"
    # Each run leaves this gate's own 0-byte scratch file behind by design
    # (truncate, never delete, keeps the read-only no-delete contract for
    # host state). Sweep only our own namespace older than a day so the
    # leftovers stay bounded; concurrent runs and anything else in TMPDIR
    # are never touched. A crashed run that never reached the truncate is
    # also reclaimed here, so stale subscription bytes cannot linger.
    find "${TMPDIR:-/tmp}" -maxdepth 1 -user "$(id -u)" -type f \
        -name 'vps-launcher-drift.*' -mmin +1440 -delete 2>/dev/null || true
    import_file="$(mktemp "${TMPDIR:-/tmp}/vps-launcher-drift.XXXXXXXXXX")"
    curl -sS -m 12 --cacert "$CA_BUNDLE" --resolve "$EXPECTED_REALITY_HOST:${direct_port:-443}:127.0.0.1" \
        -o "$import_file" "https://$EXPECTED_REALITY_HOST:${direct_port:-443}/s/merged/$merged_token" 2>/dev/null || true
    # The base64 subscription may wrap, so decode it in Python instead of
    # relying on the local base64(1) flavor.
    import_state="$(python3 - "$nodes" "$import_file" "$merged_root/${merged_token:-none}" <<'PY_IMPORT'
import base64
import re
import sys
import urllib.parse

try:
    want_nodes = int(sys.argv[1])
except ValueError:
    want_nodes = -1
try:
    encoded = open(sys.argv[2], encoding='ascii').read().strip()
    payload = base64.b64decode(encoded, validate=False).decode('utf-8', errors='replace')
except (OSError, ValueError):
    try:
        encoded = open(sys.argv[3], encoding='ascii').read().strip()
        payload = base64.b64decode(encoded, validate=False).decode('utf-8', errors='replace')
    except (OSError, ValueError):
        payload = ''
links = [line for line in payload.splitlines() if line.startswith(("vless://", "hysteria2://"))]
if not links:
    links = [
        line
        for line in open(sys.argv[2], encoding='utf-8', errors='replace')
        .read().splitlines()
        if line.startswith(("vless://", "hysteria2://"))
    ]
obfs = [line for line in links if line.startswith("hysteria2://") and "obfs=salamander" in line]
tls_xhttp = [
    line for line in links
    if line.startswith("vless://") and "security=tls" in line and "type=xhttp" in line
]
fields = obfs[0].split("://", 1)[1].split("@", 1) if obfs else []
authority = fields[1].split("?", 1)[0].split("/", 1)[0] if len(fields) == 2 else ""
single_port = bool(re.search(r":\d+$", authority))
hop_query = bool(re.search(r"(?:[?&])mport=20000-20999(?:&|$)", obfs[0])) if obfs else False
tls_packet_up = False
if len(tls_xhttp) == 1:
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(tls_xhttp[0]).query)
    tls_packet_up = query.get("mode") == ["packet-up"]
if not links or len(links) != want_nodes:
    print("incomplete")
elif not obfs or len(obfs) != 1 or len(fields) != 2 or not fields[0]:
    print("obfs-credential")
elif not single_port or not hop_query:
    print("obfs-hop")
elif tls_xhttp and not tls_packet_up:
    print("xhttp-tls-mode")
else:
    print("ok")
PY_IMPORT
)" || import_state=invalid
    # mktemp created this file. Truncate it rather than deleting it so this
    # read-only gate keeps its no-filesystem-delete contract; the namespaced
    # template keeps the leftover attributable and the sweep above reclaims
    # it once it is older than a day.
    : > "$import_file"
    unset import_file
    # A bare prefix count accepts a Hy2 URL whose userinfo password vanished
    # during import. Require the userinfo half and one salamander endpoint.
    if [ "$fetch_code" = '200' ] && [ "$import_state" = 'ok' ]; then
        echo "merged_sub_fetch=ok http=200 imported=$import_state"
    else
        echo "merged_sub_fetch=drift http=${fetch_code:-000} imported=${import_state:-invalid}"
        drift+=('merged-sub-fetch')
    fi
    # The direct entry is only half the recovery story: the failover runbook
    # tells operators to fetch this same list over the alternate name when the
    # primary SNI is blocked. That URL used to fail hostname verification while
    # the direct entry looked healthy, so it is audited here instead of being
    # left to the next real incident.
    standby_state='not-configured'
    if [ -n "$MERGED_STANDBY" ]; then
        standby_name="${MERGED_STANDBY%%:*}"
        standby_port="${MERGED_STANDBY##*:}"
        standby_code="$(curl -sS -m 12 --cacert "$CA_BUNDLE" -o /dev/null -w '%{http_code}' \
            --resolve "$standby_name:$standby_port:127.0.0.1" \
            "https://$standby_name:$standby_port/s/merged/$merged_token" 2>/dev/null || true)"
        [ -n "$standby_code" ] || standby_code=000
        if [ "$standby_code" = '200' ]; then
            standby_state='verified'
        else
            standby_state='drift'
            drift+=('reality-alt-sni')
        fi
        echo "merged_sub_standby=$standby_state name=$standby_name port=$standby_port http=$standby_code"
    else
        echo 'merged_sub_standby=not-configured'
    fi
fi

echo '==vasma-sub=='
# The merged list is the primary URL, but vasma's own /s/default/<md5> is still
# handed to clients that imported it before the merge. zz republishes that
# file from live configs; writing only subscribe_local left the served copy on
# the retired 22752 node while the lane reported "applied".
served_dir="${VPS_DRIFT_SERVED_SUB_DIR:-/etc/v2ray-agent/subscribe/default}"
vision_port="$(python3 - "$XRAY_CONF" <<'PY_SERVED'
import glob
import json
import os
import sys

front = {}
inbounds = []
for path in sorted(glob.glob(os.path.join(sys.argv[1], '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for ib in data.get('inbounds', []) or []:
        settings = ib.get('settings') or {}
        if (
            ib.get('protocol') == 'dokodemo-door'
            and str(settings.get('address')) in ('127.0.0.1', 'localhost')
        ):
            front[settings.get('port')] = ib.get('port')
        inbounds.append(ib)
for ib in inbounds:
    stream = ib.get('streamSettings') or {}
    if ib.get('protocol') != 'vless' or stream.get('security') != 'reality':
        continue
    if (stream.get('network') or 'tcp') != 'tcp':
        continue
    if not ((ib.get('settings') or {}).get('clients') or []):
        continue
    port = ib.get('port')
    print(front.get(port, port))
    raise SystemExit(0)
raise SystemExit(3)
PY_SERVED
)" || vision_port=""
if [ ! -d "$served_dir" ]; then
    echo 'vasma_sub=not-applicable'
else
    served_ok=0
    served_seen=0
    served_checked=0
    for served_file in "$served_dir"/*; do
        [ -f "$served_file" ] || continue
        served_seen=$((served_seen + 1))
        body="$(base64 -d < "$served_file" 2>/dev/null || true)"
        [ -n "$body" ] || continue
        served_checked=$((served_checked + 1))
        # The published TCP REALITY node must dial the live wrapper port.
        if [ -z "$vision_port" ] ||
           ! printf '%s\n' "$body" |
               grep -qE "^vless://[^#]*@[^:]+:${vision_port}\?[^#]*security=reality[^#]*type=tcp"; then
            continue
        fi
        # When an nginx-fronted XHTTP lane exists, the served list must carry
        # its TLS node; a Vision-only list hides the missing lane.
        if [ -f "$NGINX_CONF_D/vps-launcher-xhttp-front.conf" ] ||
           [ -f "$NGINX_CONF_D/vps-launcher-zz-xhttp-front.conf" ]; then
            printf '%s\n' "$body" |
                grep -qE '^vless://[^#]*security=tls[^#]*type=xhttp[^#]*mode=packet-up([&#]|$)' || continue
        fi
        # v2rayN currently imports the Hysteria2 port range from mport and
        # rejects an authority containing a comma. Keep the base port numeric
        # so both v2rayN and standards-oriented clients can at least connect.
        # The authority may end in the '/?' delimiter the lanes now emit (it
        # keeps the V2Ray-family pre-version field empty), so the host/port
        # group stops at the first '/' as well as at '?'.
        if printf '%s\n' "$body" | grep -qE '^hysteria2://.*#.*hy2-obfs'; then
            printf '%s\n' "$body" |
                grep -qE '^hysteria2://[^@]+@[^/?#]+:[0-9]+/\?[^#]*mport=20000-20999([&#]|$)|^hysteria2://[^@]+@[^/?#]+:[0-9]+\?[^#]*mport=20000-20999([&#]|$)' || continue
        fi
        # Same shortId parity as the merged-sub check above: vasma regenerates
        # this served copy from its own inbounds, so a menu rewrite converges
        # it, but an unre-published rotation leaves it on the previous id while
        # the merged list moves. Compare the normalized sets, print only the
        # verdict.
        served_shortids="$(python3 -c "
import base64, re, sys
raw = sys.stdin.buffer.read()
try:
    txt = base64.b64decode(raw + b'=' * (-len(raw) % 4)).decode('utf-8', 'ignore')
except Exception:
    txt = ''
sids = sorted({m.group(1).lower().ljust(16, '0') for m in re.finditer(r'[?&]sid=([0-9a-f]{1,16})', txt)})
print(','.join(sids))
" < "$served_file" 2>/dev/null)" || served_shortids='missing'
        if [ -z "$served_shortids" ]; then
            served_shortids='missing'
        fi
        if [ "$live_shortids" = 'error' ] || [ "$served_shortids" != "$live_shortids" ]; then
            continue
        fi
        served_ok=1
    done
    served_shortid_state='match'
    [ "$served_ok" -eq 1 ] || served_shortid_state='mismatch'
    echo "vasma_sub_served=${served_seen} checked=${served_checked} vision_port=${vision_port:-none} vasma_sub_shortid=$served_shortid_state state=$([ "$served_ok" -eq 1 ] && echo ok || echo stale)"
    if [ "$served_ok" -ne 1 ]; then
        drift+=('vasma-sub')
    fi
fi

echo '==tls-expiry=='
# Every TLS lane (REALITY fallback, XHTTP front, CDN origin, Hysteria2) reads
# one of these files. Renewal can fail silently for weeks; the CDN lane is the
# last one that survives an origin-IP block, so an expiring certificate is a
# lane outage rather than a cosmetic warning.
expiry_bad=0
expiry_rows=0
tls_nginx_ok=0
cert_list="$(nginx -T 2>/dev/null |
    sed -n 's/^[[:space:]]*ssl_certificate[[:space:]]\+\([^;]*\);.*/\1/p' |
    tr -d '"' | sort -u)" || tls_nginx_ok=1
if [ "$tls_nginx_ok" -eq 1 ] && [ -z "$cert_list" ]; then
    # A transient nginx -T failure must not masquerade as "no certificates"
    # and trip an unrecoverable drift lane (mirrors alt_vhost_loaded
    # tool-error separation).
    echo 'tls_cert=tool-error'
    echo 'tls_expiry=tool-error'
else
    while IFS= read -r cert_path; do
        [ -n "$cert_path" ] || continue
        case "$cert_path" in
            /*) ;;
            *) continue ;;
        esac
        expiry_rows=$((expiry_rows + 1))
        # A nginx -T-referenced cert can be gone from disk (renewal cleanup,
        # uninstall residue); openssl must not abort the gate before the
        # missing-file branch below gets to report it as drift.
        not_after="$(openssl x509 -in "$cert_path" -noout -enddate 2>/dev/null | sed 's/^notAfter=//' || true)"
        if [ ! -f "$cert_path" ]; then
            echo "tls_cert=missing file=$cert_path"
            expiry_bad=1
        elif openssl x509 -in "$cert_path" -noout -checkend 1209600 >/dev/null 2>&1; then
            echo "tls_cert=ok file=$cert_path not_after=$not_after"
        else
            echo "tls_cert=expiring file=$cert_path not_after=$not_after"
            expiry_bad=1
        fi
    done <<< "$cert_list"
    if [ "$expiry_rows" -eq 0 ]; then
        echo 'tls_cert=none'
        expiry_bad=1
    fi
    if [ "$expiry_bad" -eq 0 ]; then
        echo "tls_expiry=ok certs=$expiry_rows"
    else
        echo "tls_expiry=drift certs=$expiry_rows"
        drift+=('tls-expiry')
    fi
fi

echo '==listeners=='
# Deliberately informational, not verdict-driving: this gate is wired to an
# automated recovery task, and a listener flap is (a) often transient and
# (b) not lane-replayable, so folding it into HARDENING_DRIFT would either
# false-trigger the recover flow or trip its unknown-lane refusal. A real
# vhost loss surfaces as recoverable drift through the config-backed checks
# (nginx-stealth true_sni, xhttp-front published), which is the auditable
# signal; this section is the human-readable cross-check.
probe_listening() {
    # $1 = tcp|udp, $2 = port. `ss` prints the local address in column 4; require
    # the port to be a trailing ":<port>" so ":443" cannot also match ":4433",
    # and require the address to be at least as long as the needle: when it is
    # shorter (e.g. "*:443" vs a ":22752" probe) index() answers 0 while the
    # suffix position computes to 0 too, and 0 == 0 would report any port up.
    # Explicit branches instead of a computed -Hl"$1"n: under an if-then this
    # form is the one already proven in this fleet's wrappers.
    if [ "$1" = 'udp' ]; then
        ss -Hlun 2>/dev/null | awk -v p=":$2" 'length($4) >= length(p) && index($4, p) == length($4) - length(p) + 1 { f = 1 } END { exit(f ? 0 : 1) }'
    else
        ss -Hltn 2>/dev/null | awk -v p=":$2" 'length($4) >= length(p) && index($4, p) == length($4) - length(p) + 1 { f = 1 } END { exit(f ? 0 : 1) }'
    fi
}
for probe in tcp:443 tcp:21470 tcp:22752 tcp:33387 tcp:12378 udp:443 "udp:$OBFS_PORT"; do
    proto="${probe%%:*}"
    port="${probe##*:}"
    if probe_listening "$proto" "$port"; then
        echo "listener_${proto}_${port}=up"
    else
        echo "listener_${proto}_${port}=down"
    fi
done

echo '==xray-process=='
# Informational like the listeners above: an xray process outside the service
# unit is a leak (the alt-SNI proof client spawns one and an interrupted
# channel orphans it - 2026-11-03, both machines) or a rogue leftover from an
# interrupted core swap, the standing rogue-process lesson. Not
# lane-replayable, so it must not enter HARDENING_DRIFT; it still has to be
# visible because an idle extra xray pins a credential-bearing scratch config
# in /tmp and breaks every process audit that assumes one service PID.
xray_service_pid="$(systemctl show xray -p MainPID --value 2>/dev/null)"
xray_extra=0
for xray_pid in $(pidof xray 2>/dev/null); do
    xray_ppid="$(awk '/^PPid:/{print $2}' "/proc/$xray_pid/status" 2>/dev/null || true)"
    if [ "$xray_pid" != "$xray_service_pid" ] && [ "$xray_ppid" != "$xray_service_pid" ]; then
        xray_args="$(tr '\0' ' ' < "/proc/$xray_pid/cmdline" 2>/dev/null || true)"
        echo "xray_extra_pid=$xray_pid args=${xray_args:-unknown}"
        xray_extra=$((xray_extra + 1))
    fi
done
if [ "$xray_extra" -eq 0 ]; then
    echo 'xray_process=ok'
else
    echo "xray_process=orphan extras=$xray_extra"
fi

echo '==host-security=='
# CVE-2026-98432 is an IPv4 TCP use-after-free (CVSS 9.8). As of 2026-11-10
# Ubuntu 24.04 has NO fixed 6.8.0 kernel - 6.8.0-149 is still marked
# vulnerable upstream, and this lane's earlier "fixed at -149" threshold was
# a false positive (ubuntu.com/security/CVE-2026-98432). The honest posture
# until Ubuntu ships the noble fix is layered mitigation:
#   1. Xray 26.10.31 disables MPTCP at the application layer and both hosts
#      persist net.mptcp.enabled=0;
#   2. the guard firewall drops IPv4 TCP packets carrying IP options
#      (Ubuntu's published nftables workaround) - see firewall_baseline.ps1.
# Both layers together report host_security=ok; losing the nft rule or either
# application-layer control flips this lane to drift. The kernel update
# remains the root fix: when Ubuntu publishes it, set noble_fixed_abi below
# to the shipped -ABI number.
os_id="$(awk -F= '$1 == "ID" { gsub(/"/, "", $2); print $2 }' /etc/os-release 2>/dev/null || true)"
os_version="$(awk -F= '$1 == "VERSION_ID" { gsub(/"/, "", $2); print $2 }' /etc/os-release 2>/dev/null || true)"
kernel_release="$(uname -r 2>/dev/null || true)"
if [ -r /proc/sys/net/mptcp/enabled ]; then
    mptcp_runtime="$(cat /proc/sys/net/mptcp/enabled 2>/dev/null || true)"
else
    mptcp_runtime="unknown"
fi
mptcp_persisted_value="$(grep -RhsE '^[[:space:]]*net[.]mptcp[.]enabled[[:space:]]*=[[:space:]]*0([[:space:]]|$)' \
    /etc/sysctl.conf /etc/sysctl.d /usr/lib/sysctl.d 2>/dev/null | tail -n 1 || true)"
if [ -n "$mptcp_persisted_value" ]; then
    mptcp_persisted="yes"
else
    mptcp_persisted="no"
fi
xray_security_binary="${VPS_DRIFT_XRAY_BINARY:-/etc/v2ray-agent/xray/xray}"
xray_security_version="$("$xray_security_binary" version 2>/dev/null | awk 'NR == 1 { print $2 }' || true)"
# The firewall lane's exact rule comparison is the authority for rule shape;
# this boolean only needs to know the mitigation is live in the guard table.
# grep without -q so it reads nft's whole output: under pipefail, -q exits at
# the first match and SIGPIPEs nft into a false "missing".
ip_options_drop="missing"
if nft list chain inet vps_launcher_guard input 2>/dev/null | grep 'hdrlength > 5' >/dev/null; then
    ip_options_drop="present"
fi

host_security_facts="$(python3 - "$os_id" "$os_version" "$kernel_release" \
    "$mptcp_runtime" "$mptcp_persisted" "$xray_security_version" \
    "$ip_options_drop" <<'PY_HOST_SECURITY'
import re
import sys

os_id, os_version, kernel, mptcp_runtime, mptcp_persisted, xray_version, ip_options_drop = sys.argv[1:8]


def numbers(value):
    return tuple(int(part) for part in re.findall(r"\d+", value))


def at_least(actual, minimum):
    left = numbers(actual)
    right = numbers(minimum)
    width = max(len(left), len(right))
    return left + (0,) * (width - len(left)) >= right + (0,) * (width - len(right))


mptcp_ok = mptcp_runtime == "0" and mptcp_persisted == "yes"
xray_ok = bool(xray_version) and at_least(xray_version, "26.10.31")

# Ubuntu 24.04 noble has not shipped a fix yet; the ABI number goes here the
# day Ubuntu publishes one.
noble_fixed_abi = None

kernel_state = "not-applicable"
fixed_kernel = "none-shipped"
if os_id == "ubuntu" and os_version == "24.04" and kernel.startswith("6.8.0-"):
    abi_match = re.match(r"^6[.]8[.]0-(\d+)", kernel)
    if not abi_match:
        kernel_state = "unknown"
    elif noble_fixed_abi is not None and int(abi_match.group(1)) >= noble_fixed_abi:
        kernel_state = "fixed"
        fixed_kernel = "6.8.0-%d" % noble_fixed_abi
    else:
        kernel_state = "vulnerable"

mitigated = ip_options_drop == "present" and mptcp_ok
kernel_ok = kernel_state in ("fixed", "not-applicable") or (
    kernel_state == "vulnerable" and mitigated
)

print("mptcp_runtime=disabled" if mptcp_ok else "mptcp_runtime=drift")
print("mptcp_persisted=yes" if mptcp_ok else "mptcp_persisted=%s" % mptcp_persisted)
print("xray_mptcp_mitigation=present" if xray_ok else "xray_mptcp_mitigation=missing")
print("ip_options_drop=%s" % ip_options_drop)
print("kernel_cve_2026_98432=%s fixed_kernel=%s running=%s" % (
    kernel_state, fixed_kernel, kernel or "unknown"
))
print("host_security=%s" % (
    "ok" if mptcp_ok and xray_ok and kernel_ok else "drift"
))
PY_HOST_SECURITY
)" || host_security_facts='host_security=tool-error'
printf '%s\n' "$host_security_facts"
if ! printf '%s\n' "$host_security_facts" | grep -qx 'host_security=ok'; then
    drift+=('host-security')
fi

echo '==google-ipv4=='
# The routing rule set is the union across every google_ipv4_out rule in the
# xray lane; it must equal the profile's pinned domain list exactly. zz's
# xray lane has no projector (manual core swap), so without this audit a
# seeded or hand-edited list can diverge from the source silently.
google_domains_state="$(python3 - "$XRAY_CONF" '__GOOGLE_DOMAINS_JSON__' <<'PY'
import glob
import json
import os
import sys

conf_dir, expected_json = sys.argv[1], sys.argv[2]
expected = set(json.loads(expected_json))
found = None
for path in sorted(glob.glob(os.path.join(conf_dir, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for rule in (data.get('routing') or {}).get('rules', []) or []:
        if rule.get('outboundTag') != 'google_ipv4_out':
            continue
        entries = rule.get('domain') or []
        bare = {e[len('domain:'):] if e.startswith('domain:') else e for e in entries}
        found = bare if found is None else (found | bare)
if found is None:
    print('missing-rule')
elif found == expected:
    print('ok')
else:
    missing = ','.join(sorted(expected - found)) or '-'
    extra = ','.join(sorted(found - expected)) or '-'
    print('domain-mismatch missing=%s extra=%s' % (missing, extra))
PY
)" || google_domains_state='tool-error'
if [ "$google_domains_state" = 'ok' ]; then
    echo 'google_ipv4=ok'
else
    echo "google_ipv4=$google_domains_state"
    drift+=('google-ipv4')
fi

# The sing-box fragment carries the same pinned list; the lib contract
# requires both cores to stay in lockstep. The kernel wrapper re-asserts the
# rule only during a core swap, so drift owns the standing check for the
# swap gaps, vasma reinstalls, and hand edits.
singbox_google_state="$(python3 - "$SB_SOURCE_DIR" '__GOOGLE_DOMAINS_JSON__' <<'PY'
import glob
import json
import os
import sys

conf_dir, expected_json = sys.argv[1], sys.argv[2]
expected = set(json.loads(expected_json))
rules = []
for path in sorted(glob.glob(os.path.join(conf_dir, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for rule in (data.get('route') or {}).get('rules', []) or []:
        if rule.get('action') != 'resolve' or rule.get('strategy') != 'ipv4_only':
            continue
        rules.append(set(rule.get('domain_suffix') or []))
if not rules:
    print('missing-rule')
elif len(rules) > 1:
    print('duplicate-rule count=%d' % len(rules))
elif rules[0] == expected:
    print('ok')
else:
    missing = ','.join(sorted(expected - rules[0])) or '-'
    extra = ','.join(sorted(rules[0] - expected)) or '-'
    print('domain-mismatch missing=%s extra=%s' % (missing, extra))
PY
)" || singbox_google_state='tool-error'
if [ "$singbox_google_state" = 'ok' ]; then
    echo 'singbox_google_ipv4=ok'
else
    echo "singbox_google_ipv4=$singbox_google_state"
    drift+=('google-ipv4')
fi

echo '==stale-firewall=='
if [ "$EXPECTED_REALITY_HOST" = 'fq.sciman.top' ]; then
    # ArgoX was temporary on the zz host. A matching named rule on another
    # host is not evidence of the same disabled service, so do not claim it.
    echo 'stale_firewall=not-applicable'
else
    # ArgoX was a temporary Cloudflare tunnel, not part of the proxy stack.
    # vasma's iptables table and the persisted file used to allow the named
    # 30000-30010/8080 rows after its unit was disabled. Match only those named
    # rules, never infer that arbitrary firewall ACCEPT rows are safe to remove.
    if stale_firewall_save="$(iptables-save -t filter 2>/dev/null)"; then
        stale_firewall_rows="$(printf '%s\n' "$stale_firewall_save" |
            grep -F -- '-A INPUT' |
            grep -F -- '-j ACCEPT' |
            grep -E -- '--dport (3000[0-9]|30010|8080)( |$)' |
            grep -F -- '--comment "ArgoX PORT ' || true)"
        stale_firewall_count=0
        [ -n "$stale_firewall_rows" ] && stale_firewall_count="$(printf '%s\n' "$stale_firewall_rows" | wc -l | tr -d '[:space:]')"
        echo "stale_firewall_rules=$stale_firewall_count"
        if [ "$stale_firewall_rows" = '' ]; then
            echo 'stale_firewall=none'
        else
            printf '%s\n' "$stale_firewall_rows" | sed 's/^/stale_firewall_row=/'
            echo 'stale_firewall=argo-leftover'
            drift+=('stale-firewall')
        fi
    else
        # iptables-save itself failed; reporting "none" here would be
        # fail-open, so surface the tool failure as drift instead.
        echo 'stale_firewall=tool-error'
        drift+=('stale-firewall')
    fi
fi

echo '==v2ray-updater=='
UPDATER_SCRIPT="${VPS_DRIFT_UPDATER_SCRIPT:-/usr/local/sbin/vps-launcher-v2ray-agent-update.sh}"
UPDATER_CRON="${VPS_DRIFT_UPDATER_CRON:-/etc/cron.d/vps-launcher-v2ray-agent-update}"
V2RAY_INSTALL_SCRIPT="${VPS_DRIFT_V2RAY_INSTALL_SCRIPT:-/etc/v2ray-agent/install.sh}"
if [ ! -f "$UPDATER_SCRIPT" ]; then
    echo 'v2ray_updater=drift script-missing'
    drift+=('v2ray-updater')
else
    updater_sha="$(sha256sum "$UPDATER_SCRIPT" | awk '{print $1}')"
    if [ "$updater_sha" = '__UPDATER_SHA__' ]; then
        echo 'v2ray_updater=script-ok'
    else
        echo "v2ray_updater=drift script-sha-mismatch actual=$updater_sha"
        drift+=('v2ray-updater')
    fi
fi
if [ ! -f "$UPDATER_CRON" ]; then
    echo 'v2ray_updater_cron=drift missing'
    drift+=('v2ray-updater')
else
    updater_cron_sha="$(sha256sum "$UPDATER_CRON" | awk '{print $1}')"
    if [ "$updater_cron_sha" = '__UPDATER_CRON_SHA__' ]; then
        echo 'v2ray_updater_cron=ok'
    else
        echo "v2ray_updater_cron=drift sha-mismatch actual=$updater_cron_sha"
        drift+=('v2ray-updater')
    fi
fi
if [ ! -f "$V2RAY_INSTALL_SCRIPT" ]; then
    echo 'v2ray_install=drift script-missing'
    drift+=('v2ray-updater')
else
    v2ray_install_sha="$(sha256sum "$V2RAY_INSTALL_SCRIPT" | awk '{print $1}')"
    if [ "$v2ray_install_sha" = '__V2RAY_INSTALL_SHA__' ]; then
        echo 'v2ray_install=ok'
    else
        echo "v2ray_install=drift script-sha-mismatch actual=$v2ray_install_sha"
        drift+=('v2ray-updater')
    fi
fi

echo '==firewall-baseline=='
FIREWALL_RULES="/etc/vps-ssh-launcher/firewall.nft"
FIREWALL_SERVICE="vps-launcher-firewall.service"
firewall_live_state() {
    local nft_json
    nft_json="$(nft -j list table inet vps_launcher_guard 2>/dev/null)" || return 1
    FIREWALL_NFT_JSON="$nft_json" python3 - \
        '__FIREWALL_HOP_START__' '__FIREWALL_HOP_END__' '__FIREWALL_HOP_TARGET__' \
        '__FIREWALL_TCP__' '__FIREWALL_UDP__' '__FIREWALL_BRIDGE_TCP__' <<'PY_FIREWALL'
__LIVE_FIREWALL_PYTHON__
PY_FIREWALL
}
FIREWALL_EXPECTED_UNIT_B64='__FIREWALL_EXPECTED_UNIT_B64__'
firewall_unit_current() {
    local expected actual
    expected="$(printf '%s' "$FIREWALL_EXPECTED_UNIT_B64" | base64 -d)" || return 1
    actual="$(systemctl cat "$FIREWALL_SERVICE" 2>/dev/null)" || return 1
    [ -n "$actual" ] || return 1
    case "$actual" in
        *" (offset)"*) return 1 ;;
    esac
    # `systemctl cat` prefixes each fragment with a "# /path" comment; strip
    # comments together with blank lines or the header never matches. The
    # drop-in "(offset)" marker is detected above on the raw output, and a
    # drop-in's override lines are not comments, so they still mismatch.
    [ "$(printf '%s\n' "$actual" | sed -e '/^#/d' -e '/^$/d')" = "$(printf '%s\n' "$expected" | sed -e '/^#/d' -e '/^$/d')" ]
}
if [ ! -f "$FIREWALL_RULES" ]; then
    echo 'firewall_baseline=drift rules-missing'
    drift+=('firewall-baseline')
elif [ "$(sha256sum "$FIREWALL_RULES" | awk '{print $1}')" != '__FIREWALL_RULES_SHA__' ]; then
    echo 'firewall_baseline=drift rules-sha-mismatch'
    drift+=('firewall-baseline')
elif ! systemctl is-enabled --quiet "$FIREWALL_SERVICE" 2>/dev/null ||
     ! systemctl is-active --quiet "$FIREWALL_SERVICE" 2>/dev/null; then
    echo 'firewall_baseline=drift service-not-active-or-enabled'
    drift+=('firewall-baseline')
elif ! firewall_live_state="$(firewall_live_state)"; then
    echo 'firewall_baseline=drift live-unreadable'
    drift+=('firewall-baseline')
elif [ "$firewall_live_state" != 'exact' ]; then
    echo "firewall_baseline=drift $firewall_live_state"
    drift+=('firewall-baseline')
elif ! firewall_unit_current; then
    echo 'firewall_baseline=drift unit-or-dropin-mismatch'
    drift+=('firewall-baseline')
else
    echo 'firewall_baseline=applied'
fi

if [ "${#drift[@]}" -eq 0 ]; then
    echo 'HARDENING_DRIFT=NONE'
    exit 0
fi
# A lane is appended by every sub-check that observes it, so a host with two
# bad google-ipv4 trees would emit `google-ipv4,google-ipv4` and hand the
# recovery dispatcher a duplicated name. Deduplicate while keeping first-seen
# order: the verdict is a set of lanes, and its consumers (recover, the
# scheduled task, and operators grepping the line) all treat it as one.
seen_drift=' '
unique_drift=()
for lane in "${drift[@]}"; do
    case "$seen_drift" in
        *" $lane "*) continue ;;
    esac
    seen_drift="$seen_drift$lane "
    unique_drift+=("$lane")
done
echo "HARDENING_DRIFT=$(IFS=,; echo "${unique_drift[*]}")"
exit 3
'@.Replace("__OBFS_PORT__", "$ObfsPort").Replace("__EXPECTED_MASQUERADE_URL__", $MasqueradeUrl).Replace("__EXPECTED_REALITY_HOST__", $realityHost).Replace("__CDN_HOST__", $cdnHost).Replace("__MERGED_SUB__", $mergedSub).Replace("__MERGED_STANDBY__", $mergedStandby).Replace("__CDN_CONTRACT_PYTHON__", $cdnContractPython).Replace("__TLS_CIPHERS__", $tlsCiphers).Replace("__VERIFIED_TLS_HELPER__", $verifiedTlsHelper).Replace("__GOOGLE_DOMAINS_JSON__", $googleDomainsJson).Replace("__UPDATER_SHA__", $updaterSha).Replace("__UPDATER_CRON_SHA__", $updaterCronSha).Replace("__V2RAY_INSTALL_SHA__", $expectedV2rayInstallSha).Replace("__FIREWALL_HOP_START__", "$($firewallContract.Hysteria2HopStart)").Replace("__FIREWALL_HOP_END__", "$($firewallContract.Hysteria2HopEnd)").Replace("__FIREWALL_HOP_TARGET__", "$($firewallContract.Hysteria2HopTarget)").Replace("__LIVE_FIREWALL_PYTHON__", $liveFirewallPython).Replace("__FIREWALL_TCP__", $firewallTcpLiteral).Replace("__FIREWALL_UDP__", $firewallUdpLiteral).Replace("__FIREWALL_BRIDGE_TCP__", $firewallBridgeLiteral).Replace("__FIREWALL_RULES_SHA__", $firewallRulesSha).Replace("__FIREWALL_EXPECTED_UNIT_B64__", $firewallExpectedUnitB64).Replace("__TLS_PORTS_HELPER_B64__", $proxyTlsPortsB64)

try {
  Invoke-LauncherRemoteCommand -Python $script:Python -ProjectRoot $repoRoot -Config $Config -Profile $Profile -Command $remoteCommand -RemoteTempPrefix "hardening-drift"
}
catch {
  # The recovery dispatcher deliberately distinguishes exit 3 (drift with a
  # machine-readable verdict) from tool/transport failures. The shared SSH
  # helper throws on any non-zero remote exit, so preserve that protocol here
  # instead of collapsing drift to the dispatcher's generic exit 1.
  if ($_.Exception.Message -match '^Remote command failed with exit code 3\.$') {
    exit 3
  }
  throw
}
