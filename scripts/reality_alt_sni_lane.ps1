#requires -Version 7
[CmdletBinding()]
param(
  [string]$Config,
  [Parameter(Mandatory = $true)]
  [ValidateSet("bwg", "zz")]
  [string]$Profile,
  [string]$AltName,
  [switch]$Apply
)

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
. (Join-Path $PSScriptRoot "lib\project_environment.ps1")
# Every managed vhost must present the same TLS 1.2 cipher set as the REALITY
# fallback target; otherwise a single ClientHello per IP:port separates the
# lane ports from the decoy site. The contract lives in one place so the four
# projectors cannot drift apart.
. (Join-Path $PSScriptRoot "lib\proxy_tls_contract.ps1")
$tlsCiphers = Get-ProxyTlsCipherSuite

Initialize-WindowsProcessEnvironment
$script:Python = Resolve-ProjectPython -ProjectRoot $repoRoot -AllowPyLauncher
$Config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot -Config $Config
if (-not (Test-Path -LiteralPath $Config)) {
  throw "Config file not found: $Config"
}

# One hostname per host, kept inside the primary SNI's zone so the existing
# wildcard certificate already covers it. A different registrable domain would
# have to be added here once the user owns and points one.
$defaultAlt = @{ bwg = "static.sciman.top"; zz = "static-zz.sciman.top" }[$Profile]
if (-not $AltName) { $AltName = $defaultAlt }
if ($AltName -notmatch '^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$') {
  throw "-AltName must be a lowercase hostname without shell syntax."
}

# Every direct lane currently shares one SNI. An exact-hostname block of that
# name takes five of the six lanes down at once, and only the CDN lane is left.
# Adding a second name to the same REALITY inbounds keeps the existing clients
# untouched while giving every client a switchable name on a direct path.
# It does not survive an IP block or a whole-zone block; the CDN lane stays the
# answer for the first and nothing local answers the second.
$applyLiteral = if ($Apply) { "1" } else { "0" }

$proxyTlsPortsPath = Join-Path $PSScriptRoot "lib\proxy_tls_ports.py"
$proxyTlsPortsB64 = [Convert]::ToBase64String(
  [Text.Encoding]::UTF8.GetBytes((Get-Content -Raw -LiteralPath $proxyTlsPortsPath))
)

$remoteCommand = @'
#!/usr/bin/env bash
set -Eeuo pipefail
ALT="__ALT_NAME__"
APPLY="__APPLY__"
XRAY_BIN="${VPS_ALT_SNI_XRAY_BIN:-/etc/v2ray-agent/xray/xray}"
XRAY_CONF="${VPS_ALT_SNI_XRAY_CONF:-/etc/v2ray-agent/xray/conf}"
SB_SOURCE_DIR="${VPS_ALT_SNI_SB_SOURCE_DIR:-/etc/v2ray-agent/sing-box/conf/config}"
NGINX_CONF_D="${VPS_ALT_SNI_NGINX_DIR:-/etc/nginx/conf.d}"
NGINX_ROOT="${VPS_ALT_SNI_NGINX_ROOT:-/usr/share/nginx/html}"
VHOST="$NGINX_CONF_D/vps-launcher-alt-sni.conf"
MARKER="/etc/v2ray-agent/.vps-launcher-alt-sni"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

# The plan carries uuid/publicKey/shortId material; keep it root-only while
# it lives in /tmp (the early-failure trap, the dry-run exit, the restore
# trap, and cleanup() all remove it afterwards). mktemp creates the file
# 0600; a fixed path with a shell redirection would land 0644 because the
# redirection is set up before any umask inside the subshell could apply.
PLAN_FILE="$(mktemp /tmp/alt-sni-plan.XXXXXX)"
trap 'rm -f -- "${PLAN_FILE:-}"' EXIT
python3 - "$XRAY_CONF" "$ALT" <<'PY' > "$PLAN_FILE"
import glob
import json
import os
import sys

conf_dir, alt = sys.argv[1:3]
front = {}
targets = []
for path in sorted(glob.glob(os.path.join(conf_dir, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for entry in data.get('inbounds', []) or []:
        settings = entry.get('settings') or {}
        if entry.get('protocol') == 'dokodemo-door' and str(settings.get('address')) in ('127.0.0.1', 'localhost'):
            front[settings.get('port')] = entry.get('port')
    for entry in data.get('inbounds', []) or []:
        stream = entry.get('streamSettings') or {}
        if stream.get('security') != 'reality':
            continue
        rs = stream.get('realitySettings') or {}
        names = [n for n in (rs.get('serverNames') or []) if n]
        clients = (entry.get('settings') or {}).get('clients') or []
        if not names or not clients:
            continue
        target = str(rs.get('target') or '')
        targets.append({
            'file': path,
            'serverNames': names,
            'target': target,
            'targetPort': int(target.rsplit(':', 1)[1]) if target.count(':') == 1 else 443,
            'port': entry.get('port'),
            'front': front.get(entry.get('port')),
            'network': stream.get('network') or 'tcp',
            'uuid': clients[0].get('id') or '',
            'pbk': rs.get('publicKey') or '',
            'sid': next((s for s in (rs.get('shortIds') or []) if s), ''),
            'hasAlt': alt in names,
        })
print(json.dumps({'alt': alt, 'targets': targets}, indent=2))
PY

echo "==reality-alt-sni-discovery=="
python3 - "$PLAN_FILE" <<'PY'
import json
import sys

plan = json.load(open(sys.argv[1]))
targets = plan['targets']
if not targets:
    print('reality_inbounds=none')
    raise SystemExit(2)
print('reality_inbounds=%d' % len(targets))
for t in targets:
    print('sni_list=%s target=%s port=%s front=%s alt_present=%s' % (
        ','.join(t['serverNames']), t['target'] or 'none', t['port'], t['front'], t['hasAlt']))
PY

ALT_PORT="$(python3 -c 'import json,sys; t=json.load(open(sys.argv[1]))["targets"]; print(t[0]["targetPort"])' "$PLAN_FILE")"
echo "alt_serving_port=$ALT_PORT"

PUBLIC_IP="$(curl -s -4 -m 8 https://api.ipify.org || true)"
ALT_DNS="$(getent ahostsv4 "$ALT" 2>/dev/null | awk '{print $1}' | sort -u | head -1 || true)"
# Report presence, not values: the public IP must not leak into evidence
# output (redaction-first).
echo "public_ip_detected=$([ -n "$PUBLIC_IP" ] && echo yes || echo no) alt_dns_resolved=$([ -n "$ALT_DNS" ] && echo yes || echo no)"
if [ -z "$ALT_DNS" ]; then
    echo "ALT_SNI_DNS_MISSING name=$ALT" >&2
    exit 2
fi
if [ -n "$PUBLIC_IP" ] && [ "$ALT_DNS" != "$PUBLIC_IP" ]; then
    # Mask to /16: enough to diagnose "points somewhere else" without
    # printing the full address into logs.
    echo "ALT_SNI_DNS_MISMATCH name=$ALT resolves=$(printf '%s' "$ALT_DNS" | awk -F. '{print $1"."$2".x.x"}') expected=$(printf '%s' "$PUBLIC_IP" | awk -F. '{print $1"."$2".x.x"}')" >&2
    exit 2
fi

if [ "$APPLY" != '1' ]; then
    echo 'ALT_SNI_DRY_RUN=1'
    echo 'ALT_SNI_PLAN=add-server-name,write-vhost,restart-xray,reload-nginx,verify-lane'
    rm -f -- "$PLAN_FILE"
    exit 0
fi

# The shared maintenance lock, not a lane-private one: this payload rewrites
# xray serverNames, the vhosts and then restarts xray. A private lock let it run
# concurrently with every other lane (kernel/cron/firewall ones all take the
# shared lock) and two writers could rewrite xray/nginx at the same time.
# VPS_ALT_SNI_LOCK_FILE stays overridable for tests.
LOCK_FILE="${VPS_ALT_SNI_LOCK_FILE:-/run/vps-ssh-launcher-maintenance.lock}"
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "REFUSE busy lock=$LOCK_FILE" >&2
    exit 75
fi


# The standby vhost is part of the same contract: if the alternate name reaches
# only the REALITY fallback port, the published recovery URL still dies on
# hostname verification. Compute the subscription port here so the noop branch
# can tell "fully applied" from "half applied".
# The standby vhost is part of the same contract: if the alternate name reaches
# only the REALITY fallback port, the published recovery URL still dies on
# hostname verification. The port comes from the shared derivation
# (scripts/lib/proxy_tls_ports.py) instead of scraping subscribe.conf: a host
# can serve its subscription from a snippet this lane never read, and the
# 2026-11-15 review found zz's subscription port had no vhost for this name
# while every other check stayed green.
standby_port=""
standby_rc=0
standby_out="$(printf '%s' '__TLS_PORTS_HELPER_B64__' | base64 -d | python3 - "$XRAY_CONF" "$SB_SOURCE_DIR" "$NGINX_CONF_D" "vps-launcher-stealth,alone,reality-handshake")" || standby_rc=$?
if [ "$standby_rc" -eq 5 ]; then
    # Refusing is the whole point: the name is already mounted on that port by
    # another vhost, and a second server_name for it would be served by
    # whichever block nginx loads first.
    printf '%s\n' "$standby_out" | grep -v '^standby=' >&2 || true
    echo 'REFUSE standby_name_already_owned' >&2
    exit 5
elif [ "$standby_rc" -ne 0 ]; then
    echo 'REFUSE standby_derivation_failed' >&2
    exit 4
fi
standby_port=''
if printf '%s\n' "$standby_out" | grep -qx "port=$ALT_PORT"; then
    if printf '%s\n' "$standby_out" | grep -qx "serve=$ALT|$ALT_PORT"; then
        printf 'STANDBY_NAME_TAKEN name=%s port=%s\n' "$ALT" "$ALT_PORT" >&2
        echo 'REFUSE standby_name_already_owned' >&2
        exit 5
    fi
else
    standby_port="$(printf '%s\n' "$standby_out" | sed -n 's/^serve=[^|]*|//p' | head -1)"
fi
STANDBY_VHOST=""
if [ -n "$standby_port" ]; then
    STANDBY_VHOST="$NGINX_CONF_D/vps-launcher-alt-sni-sub.conf"
fi

# Idempotent rerun: when every REALITY inbound already carries the alt name
# and both vhosts already serve it, do not bounce xray again - (re)write the
# marker the drift gate keys on and leave the running state untouched. An
# operator who genuinely wants a re-apply can delete the alt entries or the
# marker and rerun. A host that already had the fallback vhost before the
# standby server existed must NOT short-circuit here: that is exactly the
# half-applied state this branch is meant to converge.
all_applied="$(python3 -c 'import json,sys; t=json.load(open(sys.argv[1]))["targets"]; print(1 if t and all(t0.get("hasAlt") for t0 in t) else 0)' "$PLAN_FILE")" || all_applied=0
standby_applied=1
if [ -n "$STANDBY_VHOST" ] && ! grep -qs "server_name $ALT;" "$STANDBY_VHOST"; then
    standby_applied=0
fi
# The TLS surface is part of the projection too. A vhost that still serves the
# name but carries no ssl_ciphers negotiates the nginx default, which is the
# fingerprint this lane's template now removes; short-circuiting on the name
# alone would leave that host permanently divergent.
cipher_applied=1
if ! grep -qF -- "ssl_ciphers __TLS_CIPHERS__;" "$VHOST"; then
    cipher_applied=0
fi
if [ -n "$STANDBY_VHOST" ] && [ "$standby_applied" = 1 ] &&
   ! grep -qF -- "ssl_ciphers __TLS_CIPHERS__;" "$STANDBY_VHOST"; then
    cipher_applied=0
fi
if [ "$all_applied" = 1 ] && [ "$standby_applied" = 1 ] && [ "$cipher_applied" = 1 ] &&
   grep -qs "server_name $ALT;" "$VHOST"; then
    printf '%s\n' "$ALT" > "$MARKER"
    chmod 644 "$MARKER"
    echo 'alt_sni_lane=noop-already-applied'
    rm -f -- "$PLAN_FILE"
    exit 0
fi

BACKUP="$XRAY_CONF/backup-alt-sni-$STAMP"
mkdir -p "$BACKUP"
TOUCHED=()
restore() {
    local rc=$?
    trap - EXIT
    if [ "$rc" -ne 0 ]; then
        echo "ALT_SNI_ROLLBACK reason=exit_$rc" >&2
        # The proof client outlives nothing: a rollback that left it running
        # would strand an idle xray with a credential-bearing scratch config.
        if [ -n "${CLIENT_PID:-}" ]; then
            kill "$CLIENT_PID" 2>/dev/null || true
            wait "$CLIENT_PID" 2>/dev/null || true
        fi
        for f in "${TOUCHED[@]:-}"; do
            [ -n "$f" ] || continue
            if [ -f "$BACKUP/$(basename "$f")" ]; then cp -a "$BACKUP/$(basename "$f")" "$f"; fi
        done
        if [ -f "$BACKUP/$(basename "$VHOST")" ]; then cp -a "$BACKUP/$(basename "$VHOST")" "$VHOST"; else rm -f -- "$VHOST"; fi
        # The standby vhost is created by this same run; restoring it means
        # removing the file when it did not exist before, never leaving a
        # second name served on the subscription port after a failed apply.
        if [ -n "${STANDBY_VHOST:-}" ]; then
            if [ -f "$BACKUP/$(basename "$STANDBY_VHOST")" ]; then
                cp -a "$BACKUP/$(basename "$STANDBY_VHOST")" "$STANDBY_VHOST"
            else
                rm -f -- "$STANDBY_VHOST"
            fi
        fi
        rm -f -- "$MARKER"
        rm -f -- "$PLAN_FILE"
        if [ -n "${WORK:-}" ]; then rm -rf -- "$WORK"; fi
        nginx -t >/dev/null 2>&1 && systemctl reload nginx >/dev/null 2>&1 || true
        systemctl restart xray >/dev/null 2>&1 || true
        echo 'ALT_SNI_APPLY_FAILED'
    fi
    exit "$rc"
}
trap restore EXIT
# The transport kills the session on its timeouts: sshd then Hangups the
# payload, and an untrapped HUP dies without ever running the EXIT trap -
# exactly how the 2026-11-03 proof clients were left orphaned on both
# machines. Route the catchable signals through `exit` so restore stays the
# single rollback path; SIGKILL stays out of contract like every other lane.
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# 1. Serve the alt name from the same strict vhost the REALITY fallback uses.
if [ -f "$VHOST" ]; then cp -a "$VHOST" "$BACKUP/$(basename "$VHOST")"; fi
# Pick a certificate/key pair that actually covers ALT. Taking the first pair
# from conf.d can select an unrelated vhost and leave the new SNI serving the
# wrong certificate while nginx -t still passes.
tls_material="$(python3 - "$NGINX_CONF_D" "$ALT" <<'PY'
import glob
import os
import re
import subprocess
import sys

conf_dir, host = sys.argv[1:3]
cert_re = re.compile(r'^\s*ssl_certificate\s+([^;]+);')
key_re = re.compile(r'^\s*ssl_certificate_key\s+([^;]+);')
for path in sorted(glob.glob(os.path.join(conf_dir, '*.conf'))):
    certs = []
    keys = []
    try:
        lines = open(path, encoding='utf-8').read().splitlines()
    except OSError:
        continue
    for line in lines:
        match = cert_re.match(line)
        if match:
            certs.append(match.group(1).strip())
        match = key_re.match(line)
        if match:
            keys.append(match.group(1).strip())
    for cert, key in zip(certs, keys):
        if not os.path.isfile(cert) or not os.path.isfile(key):
            continue
        try:
            result = subprocess.run(
                ['openssl', 'x509', '-in', cert, '-noout', '-checkhost', host],
                capture_output=True, text=True, check=False,
            )
        except OSError:
            continue
        if result.returncode == 0 and 'does match' in result.stdout:
            print(cert)
            print(key)
            raise SystemExit(0)
PY
)"
CERT="$(printf '%s\n' "$tls_material" | sed -n '1p')"
KEY="$(printf '%s\n' "$tls_material" | sed -n '2p')"
if [ -z "$CERT" ] || [ -z "$KEY" ]; then
    echo 'ALT_SNI_CERT_NOT_FOUND' >&2
    exit 3
fi
# The fallback vhost binds the same port family as nginx itself. When that
# port is dual-stack, an IPv4-only alt vhost would send alt-name clients to
# the [::] default_server and get ssl_reject_handshake.
ALT_V6_LISTEN=""
alt_tcp_dump="$(ss -Hltn 2>/dev/null || true)"
if printf '%s\n' "$alt_tcp_dump" | awk '{print $4}' | grep -qx "\[::\]:$ALT_PORT"; then
    ALT_V6_LISTEN="    listen [::]:$ALT_PORT ssl;"
fi
TMPV="$(mktemp "$NGINX_CONF_D/.alt-sni.XXXXXX")"
cat > "$TMPV" <<NGINX
# Second SNI for the direct REALITY lanes. Kept beside the vasma-generated
# files so a vasma reinstall leaves it intact; proxy_hardening_drift.ps1
# reports reality-alt-sni when it disappears or the xray side loses the name.
server {
    listen $ALT_PORT ssl;
$ALT_V6_LISTEN
    http2 on;
    server_name $ALT;
    ssl_certificate $CERT;
    ssl_certificate_key $KEY;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers __TLS_CIPHERS__;
    ssl_prefer_server_ciphers on;
    root $NGINX_ROOT;
    access_log off;
    location / {
        try_files \$uri \$uri/ =404;
    }
}
NGINX
chmod 644 "$TMPV"
mv -f -- "$TMPV" "$VHOST"

# 1b. Serve the same name on the subscription port as well.
#
# The failover runbook hands operators the alternate name as the recovery
# subscription entry, and until 2026-11-09 the zz entry pointed at a port where
# no vhost for that name exists at all: the handshake landed on the single-name
# zz.sciman.top leaf and every strict client failed with "no alternative
# certificate subject name matches" while curl -k still answered 200.
# Publishing the name only on the REALITY fallback port left the recovery path
# dependent on a port the operator has to guess.
#
# The extra server is deliberately the plain decoy/static root: the merged
# subscription is a static file under /s/merged/, so this introduces no proxy
# and no extra credential surface, and the fallback port keeps serving it too.
if [ -n "$standby_port" ]; then
    # Back the file up before rendering: the EXIT trap restores what this run
    # replaced, and removes the file only when it genuinely did not exist.
    if [ -f "$STANDBY_VHOST" ]; then cp -a "$STANDBY_VHOST" "$BACKUP/$(basename "$STANDBY_VHOST")"; fi
    STANDBY_V6_LISTEN=""
    standby_tcp_dump="$(ss -Hltn 2>/dev/null || true)"
    if printf '%s\n' "$standby_tcp_dump" | awk '{print $4}' | grep -qx "\[::\]:$standby_port"; then
        STANDBY_V6_LISTEN="    listen [::]:$standby_port ssl;"
    fi
    TMPV_SUB="$(mktemp "$NGINX_CONF_D/.alt-sni-sub.XXXXXX")"
    cat > "$TMPV_SUB" <<NGINX
# Second SNI on the subscription port. Managed by
# vps-ssh-launcher scripts/reality_alt_sni_lane.ps1; re-run the lane instead of
# editing it. The merged subscription lives in the shared static root, so this
# vhost only has to serve the same decoy site under the alternate name.
server {
    listen $standby_port ssl;
$STANDBY_V6_LISTEN
    http2 on;
    server_name $ALT;
    ssl_certificate $CERT;
    ssl_certificate_key $KEY;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers __TLS_CIPHERS__;
    ssl_prefer_server_ciphers on;
    root $NGINX_ROOT;
    access_log off;
    location / {
        try_files \$uri \$uri/ =404;
    }
}
NGINX
    chmod 644 "$TMPV_SUB"
    mv -f -- "$TMPV_SUB" "$STANDBY_VHOST"
    echo "alt_sni_standby_vhost=$STANDBY_VHOST port=$standby_port"
else
    echo 'alt_sni_standby_vhost=not-applicable'
fi

# 2. Add the alt name to every REALITY inbound, config by config.
xray_config_changed=0
while IFS= read -r f; do
    [ -n "$f" ] || continue
    cp -a "$f" "$BACKUP/$(basename "$f")"
    TOUCHED+=("$f")
    mut_rc=0
    mut_out="$(python3 - "$f" "$ALT" <<'PY'
import json
import sys

path, alt = sys.argv[1:3]
data = json.load(open(path, encoding='utf-8'))
changed = False
for entry in data.get('inbounds', []) or []:
    rs = (entry.get('streamSettings') or {}).get('realitySettings')
    if not rs:
        continue
    names = [n for n in (rs.get('serverNames') or []) if n]
    if alt not in names:
        names.append(alt)
        rs['serverNames'] = names
        changed = True
if changed:
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, indent=4, ensure_ascii=False)
        fh.write('\n')
    print('changed')
PY
)" || mut_rc=$?
if [ "$mut_rc" -ne 0 ]; then
    echo "alt_sni_mutator_failed file=$f rc=$mut_rc" >&2
    exit 5
fi
if [ "$mut_out" = 'changed' ]; then
    xray_config_changed=1
fi
done < <(python3 -c 'import json,sys; print("\n".join(sorted({t["file"] for t in json.load(open(sys.argv[1]))["targets"]})))' "$PLAN_FILE")

nginx -t
"$XRAY_BIN" run -test -confdir "$XRAY_CONF" > /dev/null
systemctl reload nginx
# A vhost-only converge must not bounce every lane on the host: restart xray
# only when the mutator actually rewrote an inbound (or xray is down). This
# mirrors cdn_fallback_lane's guard and the runbook's "only vhosts, no xray
# restart" for the half-applied state.
if [ "$xray_config_changed" -eq 1 ] || ! systemctl is-active --quiet xray; then
    systemctl restart xray
else
    echo 'xray_restart=skipped(unchanged inbounds)'
fi

for _ in $(seq 1 20); do
    ss -Hltn 2>/dev/null | awk '{print $4}' | grep -qE ":$ALT_PORT\$" && break
    sleep 0.5
done
ss -Hltn 2>/dev/null | awk '{print $4}' | grep -qE ":$ALT_PORT\$" || {
    echo "alt_port_not_listening port=$ALT_PORT" >&2
    exit 4
}

# 3. Prove the fallback actually serves a certificate that covers the alt name.
# `openssl s_client` still prints "Verify return code: 0" when nginx rejects the
# name and sends no certificate, so the served leaf itself is the evidence.
ZONE="${ALT#*.}"
HS_OK=0
for _ in $(seq 1 10); do
    SERVED="$(timeout 8 openssl s_client -connect "127.0.0.1:$ALT_PORT" -servername "$ALT" </dev/null 2>/dev/null \
        | openssl x509 -noout -ext subjectAltName 2>/dev/null || true)"
    if printf '%s' "$SERVED" | grep -q "DNS:\*\.$ZONE"; then
        HS_OK=1
        break
    fi
    sleep 1
done
if [ "$HS_OK" -ne 1 ]; then
    echo "alt_sni_handshake_failed name=$ALT port=$ALT_PORT" >&2
    exit 5
fi
echo "alt_sni_handshake=ok name=$ALT port=$ALT_PORT"

# 3b. Prove the standby name on the subscription port, with the same rule the
# failover runbook depends on: a client that verifies hostnames must succeed.
# An `openssl s_client` that merely "connected" is not enough here - the bug
# this branch exists to prevent was exactly a successful handshake carrying a
# certificate for a different name.
if [ -n "$standby_port" ]; then
    STANDBY_OK=0
    for _ in $(seq 1 10); do
        SERVED_STANDBY="$(timeout 8 openssl s_client -connect "127.0.0.1:$standby_port" -servername "$ALT" </dev/null 2>/dev/null \
            | openssl x509 -noout -checkhost "$ALT" 2>/dev/null || true)"
        if printf '%s' "$SERVED_STANDBY" | grep -q 'does match'; then
            STANDBY_OK=1
            break
        fi
        sleep 1
    done
    if [ "$STANDBY_OK" -ne 1 ]; then
        echo "alt_sni_standby_handshake_failed name=$ALT port=$standby_port" >&2
        exit 8
    fi
    echo "alt_sni_standby_handshake=ok name=$ALT port=$standby_port"
fi

# 4. Prove a real REALITY client works through the alt name end to end.
WORK="$(mktemp -d)"
CLIENT_PID=""
cleanup() { rm -rf -- "$WORK" "$PLAN_FILE"; }
# The restore EXIT trap stays armed through the proof and the marker write:
# a failure here must roll the lane back, otherwise the apply is left
# half-done and invisible to the drift gate (configs changed, no marker).
PROOF_PORT=28191
while ss -Hltn 2>/dev/null | awk '{print $4}' | grep -qE ":$PROOF_PORT\$"; do
    # A fixed proof port colliding with an unrelated local listener would
    # read as a dead lane and roll back a healthy apply; walk forward
    # instead (the acceptance harness fixed the same class ephemerally).
    PROOF_PORT=$((PROOF_PORT + 1))
    if [ "$PROOF_PORT" -gt 28196 ]; then
        echo 'ALT_SNI_PROOF_PORT_EXHAUSTED' >&2
        exit 6
    fi
done
python3 - "$PLAN_FILE" "$WORK/client.json" "$PROOF_PORT" <<'PY'
import json
import sys

plan = json.load(open(sys.argv[1]))
out = sys.argv[2]
proof_port = int(sys.argv[3])
# The proof client speaks raw-tcp Vision only; never point it at an
# XHTTP REALITY inbound even when that one carries the fallback front,
# or a healthy apply would be rolled back on a false negative.
tcp_targets = [t for t in plan['targets'] if t.get('network', 'tcp') == 'tcp']
chosen = next((t for t in tcp_targets if t['front']), tcp_targets[0] if tcp_targets else None)
if chosen is None:
    print('ALT_SNI_NO_VISION_TARGET', file=sys.stderr)
    raise SystemExit(7)
cfg = {
    "log": {"loglevel": "warning"},
    "inbounds": [{"tag": "socks", "listen": "127.0.0.1", "port": proof_port, "protocol": "socks",
                  "settings": {"udp": False}}],
    "outbounds": [{
        "tag": "proxy", "protocol": "vless",
        "settings": {"vnext": [{"address": "127.0.0.1", "port": int(chosen['front'] or chosen['port']),
                                "users": [{"id": chosen['uuid'], "flow": "xtls-rprx-vision",
                                           "encryption": "none"}]}]},
        "streamSettings": {"network": "tcp", "security": "reality",
                           "realitySettings": {"serverName": plan['alt'], "fingerprint": "chrome",
                                               "publicKey": chosen['pbk'], "shortId": chosen['sid'],
                                               "spiderX": "/"}}}],
    "routing": {"rules": [{"type": "field", "inboundTag": ["socks"], "outboundTag": "proxy"}]},
}
json.dump(cfg, open(out, 'w', encoding='utf-8'))
PY
"$XRAY_BIN" run -config "$WORK/client.json" > "$WORK/client.log" 2>&1 &
CLIENT_PID=$!
for _ in $(seq 1 20); do
    ss -Hltn 2>/dev/null | awk '{print $4}' | grep -qx "127.0.0.1:$PROOF_PORT" && break
    sleep 0.5
done
EGRESS="$(curl -s -m 20 -x socks5h://127.0.0.1:$PROOF_PORT https://api.ipify.org || true)"
kill "$CLIENT_PID" 2>/dev/null || true
wait "$CLIENT_PID" 2>/dev/null || true
if [ -z "$EGRESS" ]; then
    echo 'alt_sni_lane=dead' >&2
    exit 6
fi
echo 'alt_sni_lane=ok'

# The drift gate keys off this marker: it is what turns "the lane was never
# applied here" into "the lane regressed here".
printf '%s\n' "$ALT" > "$MARKER"
chmod 644 "$MARKER"
# Marker written: the apply is committed. Best-effort teardown of the proof
# client's scratch dir; a teardown failure must not flip the outcome, and the
# restore trap stays armed with rc=0 so it never acts on success.
cleanup || true
echo "APPLY_BACKUP_DIR=$BACKUP"
echo 'ALT_SNI_APPLIED'
'@.Replace("__ALT_NAME__", $AltName).Replace("__APPLY__", $applyLiteral).Replace("__TLS_CIPHERS__", $tlsCiphers).Replace("__TLS_PORTS_HELPER_B64__", $proxyTlsPortsB64)

Invoke-LauncherRemoteCommand -Python $script:Python -ProjectRoot $repoRoot -Config $Config -Profile $Profile -Command $remoteCommand -RemoteTempPrefix "alt-sni"
