#requires -Version 7
[CmdletBinding()]
param(
  [string]$Config,
  [Parameter(Mandatory = $true)]
  [ValidateSet("bwg", "zz")]
  [string]$Profile,
  [ValidatePattern('^$|^[0-9a-f]{16,64}$')]
  [string]$Token,
  [switch]$Apply
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "lib\project_environment.ps1")

Initialize-LaneScript -ScriptRoot $PSScriptRoot -Config $Config -AllowPyLauncher

# The token names a file that carries every credential, so it is generated
# once on this workstation and reused instead of being echoed by the lane.
$configDir = Split-Path -Parent $Config
# Node names and the direct entry differ per host; everything else (ports,
# paths, credentials) is read from that host's live configs.
#
# The standby entry must terminate TLS with a certificate that actually covers
# its own name: it is the recovery path used exactly when the primary SNI is
# blocked, so a host-verification failure there is not a cosmetic detail. The
# URL therefore points at the host's own subscription port (the vhost that
# actually serves /s/merged/ and the vendored subscription), on the alternate
# name reality_alt_sni_lane.ps1 now also serves there. zz used to publish
# `:12378` while only the REALITY fallback port carried the alternate name, so
# every strict client failed with `no alternative certificate subject name
# matches` even though `curl -k` answered 200.
$lanes = @{
  bwg = @{
    Prefix = "bwg"; Direct = "https://fq.sciman.top:33387"
    Cdn = "https://cdn.sciman.top:2087"
    Standby = "https://static.sciman.top:33387"
    UrlFile = "merged-subscription-url.txt"
  }
  zz  = @{
    Prefix = "zz"; Direct = "https://zz.sciman.top:12378"
    Cdn = "https://zzcdn.sciman.top:2087"
    Standby = "https://static-zz.sciman.top:12378"
    UrlFile = "merged-subscription-url-zz.txt"
  }
}
$lane = $lanes[$Profile]
$tokenStore = Join-Path $configDir "merged-sub-token.txt"

function Protect-MergedSubscriptionFile {
  param(
    [Parameter(Mandatory = $true)]
    [string]$Path
  )

  # Both files this lane writes locally are credentials: the token store names
  # a URL that resolves every lane credential, and the URL file spells that URL
  # out. A plain Set-Content inherits the parent directory ACL, so any local
  # process running as another account could read them. Remove inheritance and
  # keep only LocalSystem, Administrators and the current user, then verify the
  # resulting DACL instead of assuming icacls succeeded.
  if ($IsWindows -eq $false) {
    return
  }
  $secretSids = @(
    [System.Security.Principal.SecurityIdentifier]::new("S-1-5-18").Value
    [System.Security.Principal.SecurityIdentifier]::new("S-1-5-32-544").Value
    [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
  )
  $grantSpecs = @($secretSids | ForEach-Object { "*${_}:F" })
  $icaclsOutput = & icacls $Path /inheritance:r /grant:r @grantSpecs 2>&1
  if ($LASTEXITCODE -ne 0) {
    throw "Failed to set a private ACL on $Path`: $icaclsOutput"
  }
  & icacls $Path /remove "*S-1-3-4" /c /q | Out-Null
  if ($LASTEXITCODE -ne 0) {
    throw "Failed to remove the owner-rights placeholder from $Path"
  }
  $verified = Get-Acl -LiteralPath $Path
  $actualSids = @(
    foreach ($rule in @($verified.Access)) {
      $rule.IdentityReference.Translate(
        [System.Security.Principal.SecurityIdentifier]
      ).Value
    }
  )
  $accessRulesValid = @($verified.Access).Count -eq 3
  foreach ($rule in @($verified.Access)) {
    if ($rule.IsInherited -or
        $rule.AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow -or
        $rule.FileSystemRights -ne [System.Security.AccessControl.FileSystemRights]::FullControl) {
      $accessRulesValid = $false
    }
  }
  if ($verified.AreAccessRulesProtected -ne $true -or
      -not $accessRulesValid -or
      (($actualSids | Sort-Object) -join ",") -ne (($secretSids | Sort-Object) -join ",")) {
    throw "Refusing to keep a credential file with an unverifiable private ACL: $Path"
  }
}

function New-MergedSubscriptionTempFile {
  param(
    [Parameter(Mandatory = $true)]
    [string]$Destination
  )

  # The destination may be new or replaced later. Only the sibling temp file
  # is protected here; a crash can therefore never leave a broadly readable
  # token or URL before the final Move-Item.
  $directory = Split-Path -Parent $Destination
  $name = Split-Path -Leaf $Destination
  $temporary = Join-Path $directory (
    ".${name}.tmp-$([Guid]::NewGuid().ToString('N'))"
  )
  $stream = [IO.File]::Open(
    $temporary,
    [IO.FileMode]::CreateNew,
    [IO.FileAccess]::Write,
    [IO.FileShare]::None
  )
  $stream.Dispose()
  Protect-MergedSubscriptionFile -Path $temporary
  return $temporary
}

function Set-MergedSubscriptionSecret {
  param(
    [Parameter(Mandatory = $true)]
    [string]$Path,
    [Parameter(Mandatory = $true)]
    [string]$Content
  )

  $temporary = New-MergedSubscriptionTempFile -Destination $Path
  try {
    [IO.File]::WriteAllText(
      $temporary,
      $Content,
      [Text.UTF8Encoding]::new($false)
    )
    Protect-MergedSubscriptionFile -Path $temporary
    if ($IsWindows) {
      # A read-only profile cannot delete an existing secret file. On Windows,
      # ReplaceFile moves the protected temp inode into place and keeps the
      # replaced file only for this cleanup interval.
      $backup = Join-Path (
        Split-Path -Parent $Path
      ) ".$((Split-Path -Leaf $Path)).old-$([Guid]::NewGuid().ToString('N'))"
      try {
        [IO.File]::Replace($temporary, $Path, $backup, $true)
      } catch [IO.FileNotFoundException], [IO.DirectoryNotFoundException] {
        [IO.File]::Move($temporary, $Path, $false)
      }
      if (Test-Path -LiteralPath $backup) {
        Remove-Item -LiteralPath $backup -Force
      }
    } else {
      Move-Item -LiteralPath $temporary -Destination $Path -Force
    }
  } finally {
    if (Test-Path -LiteralPath $temporary) {
      Remove-Item -LiteralPath $temporary -Force
    }
  }
  Protect-MergedSubscriptionFile -Path $Path
}

if (-not $Token) {
  if (Test-Path -LiteralPath $tokenStore -PathType Leaf) {
    # Tighten the existing token before reading it. A stale file may still
    # carry inherited AppData permissions; reading first would expose the
    # credential during the repair window.
    Assert-LauncherPrivateSecretFile -Path $tokenStore -Python $script:Python -ProjectRoot $repoRoot
    Protect-MergedSubscriptionFile -Path $tokenStore
    $Token = (Get-Content -LiteralPath $tokenStore -Raw).Trim()
  } else {
    # The path is the only credential protecting every lane's UUID and
    # Hysteria2 password, so it must come from a CSPRNG rather than the
    # non-cryptographic process-state PRNG.
    $tokenBytes = [byte[]]::new(16)
    [Security.Cryptography.RandomNumberGenerator]::Fill($tokenBytes)
    $Token = [Convert]::ToHexString($tokenBytes).ToLowerInvariant()
    Set-MergedSubscriptionSecret -Path $tokenStore -Content $Token
  }
}
if ($Token -notmatch '^[0-9a-f]{16,64}$') {
  throw "Subscription token must be 16..64 hex characters."
}

$applyLiteral = if ($Apply) { "1" } else { "0" }

# One subscription for every lane. vasma only publishes the inbounds it owns,
# so the Hysteria2 obfs lane and the Cloudflare lane never appear there and
# every device needs extra manual imports without this lane. This lane derives
# both of them from the live configs, merges all active lanes into one base64 list and drops it
# under the existing static root, where the 33387 vhost and the Cloudflare
# vhost both serve it without touching vasma's nginx files.
#
# The file name is an operator-held token supplied by the caller, so the
# credential-bearing URL is never printed by this lane. A vasma reinstall can
# rotate the UUID or the Hysteria2 password, which would leave a stale merged
# list; the drift gate compares the published UUID with the live inbound.
$directUri = [uri]$lane.Direct
$remoteCommand = @'
#!/usr/bin/env bash
set -Eeuo pipefail
APPLY="__APPLY__"
NAME_PREFIX="__NAME_PREFIX__"
TOKEN="__TOKEN__"
LOCK_FILE="${VPS_MERGED_SUB_LOCK_FILE:-/run/vps-ssh-launcher-maintenance.lock}"
ROOT="${VPS_MERGED_SUB_ROOT:-/usr/share/nginx/html}"
MERGED_DIR="$ROOT/s/merged"
TARGET="$MERGED_DIR/$TOKEN"
XRAY_CONF="${VPS_MERGED_SUB_XRAY_CONF:-/etc/v2ray-agent/xray/conf}"
SB_CONF="${VPS_MERGED_SUB_SB_CONF:-/etc/v2ray-agent/sing-box/conf/config}"
NGINX_CONF_D="${VPS_MERGED_SUB_NGINX_CONF_DIR:-/etc/nginx/conf.d}"
STATUS_DIR="${VPS_MERGED_SUB_STATUS_DIR:-/var/lib/vps-ssh-launcher/maintenance-status}"
TOKEN_FILE="${VPS_MERGED_SUB_TOKEN_FILE:-/var/lib/vps-ssh-launcher/merged-sub.token}"
BACKUP_PARENT="${VPS_MERGED_SUB_BACKUP_DIR:-/var/backups}"
STATUS_FILE="$STATUS_DIR/merged-sub.status"
# Hostname verification needs the distribution trust store; the lane never
# accepts an unverified standby, so a missing bundle must fail the check
# rather than silently fall back to -k.
CA_BUNDLE="${VPS_MERGED_SUB_CA_BUNDLE:-/etc/ssl/certs/ca-certificates.crt}"

write_status() {
    local result="$1" code="$2" finished tmp
    finished="$(date -u +%FT%TZ)"
    mkdir -m 700 -p "$STATUS_DIR" 2>/dev/null || return 0
    tmp="$(mktemp "$STATUS_FILE.XXXXXX" 2>/dev/null || true)"
    [ -n "$tmp" ] || return 0
    {
        printf 'name=merged-sub\n'
        printf 'finished_at=%s\n' "$finished"
        printf 'result=%s\n' "$result"
        printf 'exit_code=%s\n' "$code"
    } > "$tmp" 2>/dev/null || true
    chmod 600 "$tmp" 2>/dev/null || true
    mv -f -- "$tmp" "$STATUS_FILE" 2>/dev/null || rm -f -- "$tmp"
}

build() {
    python3 - "$XRAY_CONF" "$SB_CONF" "$NGINX_CONF_D" <<'PY'
import glob
import json
import os
import sys
import urllib.parse

xray_conf, sb_conf, nginx_conf_d = sys.argv[1:4]


def quote(value):
    return urllib.parse.quote(str(value), safe='')


def label(value):
    return urllib.parse.quote(str(value), safe='')


reality = None
reality_xhttp = None
reality_alt = None
front_public = None
front_sni = None
xhttp_plain_uuid = None
ws_uuid = None
loopback_fronts = {}
for path in sorted(glob.glob(os.path.join(xray_conf, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for entry in data.get('inbounds', []) or []:
        dokodemo = entry.get('settings') or {}
        if entry.get('protocol') == 'dokodemo-door' and str(dokodemo.get('address')) in ('127.0.0.1', 'localhost'):
            # vasma fronts the REALITY TCP lane with a dokodemo on 443 that
            # forwards to the loopback VLESS inbound. The client must dial the
            # wrapper's port, never the loopback one.
            loopback_fronts[dokodemo.get('port')] = entry.get('port')
        stream = entry.get('streamSettings') or {}
        security = stream.get('security') or 'none'
        network = stream.get('network') or 'tcp'
        clients = (entry.get('settings') or {}).get('clients') or []
        if entry.get('protocol') == 'vless' and security == 'reality' and network == 'tcp' and clients:
            rs = stream.get('realitySettings') or {}
            sids = [sid for sid in (rs.get('shortIds') or []) if sid]
            if sids:
                inner_port = entry.get('port')
                names = [n for n in (rs.get('serverNames') or []) if n]
                reality = {
                    'port': loopback_fronts.get(inner_port, inner_port),
                    'uuid': clients[0].get('id'),
                    'pbk': rs.get('publicKey') or '',
                    'sid': sids[0],
                    'sni': names[0] if names else '',
                    # Vision is a per-client flow, and a hardcoded
                    # `flow=xtls-rprx-vision` would publish Vision for an
                    # inbound that no longer carries it (vasma menu edits and
                    # the zz manual xray lane can both clear it). Publish what
                    # the live inbound actually advertises; the `reality-flow`
                    # drift lane fails the host when it is missing.
                    'flow': clients[0].get('flow') or '',
                    # A second serverName is the alternate hostname from
                    # reality_alt_sni_lane.ps1. Publishing it as its own node
                    # means a client can switch names without fetching the
                    # subscription over the name that just got blocked.
                }
                if len(names) > 1:
                    reality_alt = {
                        'port': reality['port'],
                        'uuid': reality['uuid'],
                        'pbk': reality['pbk'],
                        'sid': reality['sid'],
                        'sni': names[1],
                        'flow': reality['flow'],
                    }
        if entry.get('protocol') == 'vless' and security == 'reality' and network == 'xhttp' and clients:
            rs = stream.get('realitySettings') or {}
            xs = stream.get('xhttpSettings') or {}
            reality_xhttp = {
                'port': entry.get('port'),
                'uuid': clients[0].get('id'),
                'pbk': rs.get('publicKey') or '',
                'sid': [sid for sid in (rs.get('shortIds') or []) if sid][0:1],
                'sni': (rs.get('serverNames') or [''])[0],
                'path': xs.get('path') or '/',
                'host': xs.get('host') or (rs.get('serverNames') or [''])[0],
            }
        if entry.get('protocol') == 'vless' and security != 'reality' and network == 'xhttp' and clients:
            # The loopback plain-XHTTP inbound behind the nginx front: publish
            # its own client uuid instead of the TCP-REALITY one, so a future
            # per-lane-uuid fleet cannot get cross-wired nodes.
            xhttp_plain_uuid = clients[0].get('id')
        if entry.get('protocol') == 'vless' and network == 'ws' and clients:
            ws_uuid = clients[0].get('id')
        if entry.get('protocol') == 'dokodemo-door' and entry.get('tag') in (
            'vps-launcher-xhttp-front', 'zz-xhttp-front',
        ):
            front_public = entry.get('port')

front_conf = ''
for candidate in ('vps-launcher-xhttp-front.conf', 'vps-launcher-zz-xhttp-front.conf'):
    path = os.path.join(nginx_conf_d, candidate)
    if os.path.isfile(path):
        front_conf = path
        break
front_path = None
front_inner = None
if front_conf:
    text = open(front_conf, encoding='utf-8').read()
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('server_name '):
            # A multi-name server_name would render a broken vless URL; the
            # published SNI is the primary (first) name.
            front_sni = line.split(None, 1)[1].rstrip(';').split()[0]
        if line.startswith('location ^~ '):
            front_path = line.split(None, 2)[2].rstrip(' {')
        if line.startswith('proxy_pass http://127.0.0.1:'):
            front_inner = line.rsplit(':', 1)[1].rstrip(';')

hy2_base = None
hy2_obfs = None
for path in sorted(glob.glob(os.path.join(sb_conf, '*.json'))):
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception:
        continue
    for entry in data.get('inbounds', []) or []:
        if entry.get('type') != 'hysteria2':
            continue
        users = entry.get('users') or []
        if not users or not users[0].get('password'):
            continue
        obfs = entry.get('obfs') or {}
        item = {
            'port': entry.get('listen_port'),
            'password': users[0]['password'],
            'sni': (entry.get('tls') or {}).get('server_name') or '',
            'obfs': obfs.get('password') if obfs.get('type') == 'salamander' else None,
        }
        if obfs.get('type') == 'salamander':
            hy2_obfs = item
        else:
            hy2_base = item

cdn_conf = os.path.join(nginx_conf_d, 'vps-launcher-cdn.conf')
cdn_port = None
cdn_host = None
cdn_path = None
if os.path.isfile(cdn_conf):
    text = open(cdn_conf, encoding='utf-8').read()
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('listen ') and line.endswith('ssl;'):
            cdn_port = int(line.split()[1])
        if line.startswith('server_name '):
            cdn_host = line.split(None, 1)[1].rstrip(';')
        if line.startswith('location ^~ '):
            cdn_path = line.split(None, 2)[2].rstrip(' {')

links = []
ports = []
HY2_HOP_RANGE = "20000-20999"


def reality_link(item, suffix=''):
    sn = item['sni']
    # `flow` is a client-side VLESS parameter: Vision must be advertised only
    # when the inbound's own user carries it, otherwise the node fails at the
    # first packet instead of degrading to plain VLESS.
    flow = '&flow=%s' % quote(item['flow']) if item.get('flow') else ''
    # Node names carry no hyphen-separated numeric field: V2Ray-family clients
    # (Rust/Go cores included) split the fragment on '-' and read a trailing
    # numeric component as the node version, so '-reality-vision2' would
    # silently re-label a rotated node. The suffix is therefore '--'.
    return (
        'vless://%s@%s:%s?encryption=none&security=reality&sni=%s&fp=chrome&pbk=%s&sid=%s&type=tcp%s#__PREFIX__--reality-vision%s'
        % (item['uuid'], sn, item['port'], sn, item['pbk'], item['sid'], flow, label(suffix))
    )


if reality:
    ports.append(reality['port'])
    links.append(reality_link(reality))
if reality_alt:
    links.append(reality_link(reality_alt, '--alt'))
if reality_xhttp and reality_xhttp['sid']:
    ports.append(reality_xhttp['port'])
    sn = reality_xhttp['sni']
    links.append(
        'vless://%s@%s:%s?encryption=none&security=reality&sni=%s&fp=chrome&pbk=%s&sid=%s&type=xhttp&host=%s&path=%s&mode=auto#__PREFIX__--xhttp-reality'
        % (
            reality_xhttp['uuid'], sn, reality_xhttp['port'], sn, reality_xhttp['pbk'],
            reality_xhttp['sid'][0], reality_xhttp['host'], quote(reality_xhttp['path']),
        )
    )
if reality and front_public and front_path and front_sni:
    ports.append(front_public)
    links.append(
        'vless://%s@%s:%s?encryption=none&security=tls&sni=%s&fp=chrome&alpn=h2&type=xhttp&host=%s&path=%s&mode=packet-up#__PREFIX__-xhttp-tls'
        % (xhttp_plain_uuid or reality['uuid'], front_sni, front_public, front_sni, front_sni, quote(front_path))
    )
if hy2_base:
    ports.append(hy2_base['port'])
    links.append(
        'hysteria2://%s@%s:%s?sni=%s&alpn=h3#__PREFIX__-hy2-base'
        % (quote(hy2_base['password']), hy2_base['sni'], hy2_base['port'], hy2_base['sni'])
    )
if hy2_obfs:
    ports.append(hy2_obfs['port'])
    # The obfs password follows a '-' in every Hysteria2 URI (obfs-password=<p>).
    # A rotated password is 43 base64url characters, so V2Ray-family importers
    # that regex the node VERSION as /(\d+)/ out of the raw line would take the
    # first digits inside the new password (a 40xxxx=1968.. style date) and
    # re-label the node. trim_trailing_slash() below appends the delimiter the
    # stock build already emits, which keeps that pre-version field empty.
    links.append(
        'hysteria2://%s@%s:%s/?sni=%s&alpn=h3&mport=%s&obfs=salamander&obfs-password=%s#__PREFIX__-hy2-obfs'
        % (
            quote(hy2_obfs['password']), hy2_obfs['sni'], hy2_obfs['port'],
            hy2_obfs['sni'], HY2_HOP_RANGE, quote(hy2_obfs['obfs'] or ''),
        )
    )
if reality and cdn_host and cdn_port and cdn_path:
    ports.append(cdn_port)
    links.append(
        'vless://%s@%s:%s?encryption=none&security=tls&sni=%s&fp=chrome&alpn=http%%2F1.1&type=ws&host=%s&path=%s#__PREFIX__-cdn-ws'
        % (ws_uuid or reality['uuid'], cdn_host, cdn_port, cdn_host, cdn_host, quote(cdn_path))
    )

print(json.dumps({'links': links, 'ports': sorted(set(ports)), 'uuid': (reality or {}).get('uuid') or ''}))
PY
}

# A standby entry whose certificate does not cover its own name is worse than
# no standby at all: the failover table tells the operator to use it precisely
# when the primary is unreachable, and a hostname-verification failure there
# reads as "the fleet is down" instead of "this URL is wrong". Probe the real
# entry with the system CA bundle (no -k) over the same path the URL is
# published on. The value is reported as its own judgement line instead of
# being folded into the lane verdict: a dead standby owned by the alt-SNI lane
# must not make the merged list itself look stale.
standby_state="not-configured"
echo "merged_sub_standby=__STANDBY__"
if [ -n "__STANDBY__" ]; then
    standby_host="$(python3 -c 'import sys,urllib.parse as u; print(u.urlsplit(sys.argv[1]).hostname)' "__STANDBY__")"
    standby_port="$(python3 -c 'import sys,urllib.parse as u; print(u.urlsplit(sys.argv[1]).port or 443)' "__STANDBY__")"
    standby_code="$(curl -sS -m 12 --cacert "$CA_BUNDLE" -o /dev/null -w '%{http_code}' \
        "https://$standby_host:$standby_port/s/merged/$TOKEN" 2>/dev/null || true)"
    [ -n "$standby_code" ] || standby_code=000
    if [ "$standby_code" = '200' ]; then
        standby_state='verified'
    else
        standby_state='unverified'
        echo "merged_sub_standby_failed host=$standby_host port=$standby_port http=$standby_code" >&2
    fi
fi
echo "merged_sub_standby_verify=$standby_state"

state="preview"
facts="$(build)" || { echo 'MERGED_SUB_BUILD_FAILED' >&2; write_status failed 4; exit 4; }
count="$(printf '%s' "$facts" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["links"]))')"
echo "merged_sub_nodes=$count"
dead_ports="$(printf '%s' "$facts" | python3 -c 'import json,sys; print(" ".join(str(x) for x in json.load(sys.stdin)["ports"]))')"
# Capture ss output once, then grep the variable: under pipefail, grep -q
# reading a live pipe can SIGPIPE the writer and flip "listening" into
# "dead", aborting or rolling back a healthy apply (253831a family).
listening_tcp="$(ss -Hltn 2>/dev/null | awk '$4 !~ /^(127\.0\.0\.1|\[::1\]|::1)/ {print $4}' || true)"
listening_udp="$(ss -Hlun 2>/dev/null | awk '$4 !~ /^(127\.0\.0\.1|\[::1\]|::1)/ {print $4}' || true)"
dead=0
for port in $dead_ports; do
    if ! printf '%s\n%s\n' "$listening_tcp" "$listening_udp" | grep -qE ":$port\$"; then
        echo "dead_port=$port" >&2
        dead=1
    fi
done
if [ "$dead" -eq 1 ]; then
    echo 'MERGED_SUB_INCOMPLETE' >&2
    write_status failed 4
    exit 4
fi
if [ "$count" -lt 6 ]; then
    echo 'MERGED_SUB_INCOMPLETE' >&2
    write_status failed 4
    exit 4
fi

published=0
if [ -f "$TARGET" ]; then
    published="$(base64 -d < "$TARGET" 2>/dev/null | grep -cE '^(vless|hysteria2)://' || true)"
fi
echo "merged_sub_published=${published:-0} token_len=${#TOKEN}"

match=0
want="$(printf '%s' "$facts" | python3 -c 'import json,sys; print("\n".join(json.load(sys.stdin)["links"]))' | sed -E "s/#[a-z]+-/#${NAME_PREFIX}-/" | base64 -w0)"
preview_served="$(base64 -d < "$TARGET" 2>/dev/null | grep -cE '^(vless|hysteria2)://' || true)"
preview_http="$(curl -sS -m 8 --cacert "$CA_BUNDLE" --resolve "__DIRECT_HOST__:__DIRECT_PORT__:127.0.0.1" -o /dev/null -w '%{http_code}' \
    "https://__DIRECT_HOST__:__DIRECT_PORT__/s/merged/$TOKEN" 2>/dev/null || true)"
echo "merged_sub_http=${preview_http:-000} served=${preview_served:-0}"
if [ -f "$TARGET" ] && [ "$preview_served" = "$count" ] && [ "$preview_http" = '200' ]; then
    echo 'merged_sub_fetch=healthy'
else
    echo 'merged_sub_fetch=drift'
fi
if [ "$published" = "$count" ]; then
    # $TARGET already holds the base64 text; comparing it re-encoded compared
    # base64(base64(list)) with base64(list) and never matched, so every pass
    # rewrote the file and reported drift.
    have="$(cat "$TARGET" 2>/dev/null || true)"
    [ "$want" = "$have" ] && match=1
fi
echo "merged_sub_current=$match"

if [ "$match" -eq 1 ]; then
    echo 'merged_sub=applied'
    write_status noop 0
    exit 0
fi
echo 'merged_sub=drift'
if [ "$APPLY" != '1' ]; then
    # Read-only drift must not overwrite the last genuine status with
    # result=success; the fleet contract exits read-only passes unwritten.
    exit 0
fi

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "REFUSE busy lock=$LOCK_FILE" >&2
    write_status busy 75
    exit 75
fi

backup_dir="$(mktemp -d "$BACKUP_PARENT/merged-sub.XXXXXX")"
chmod 700 "$backup_dir"
if [ -f "$TARGET" ]; then cp -a "$TARGET" "$backup_dir/previous"; else : > "$backup_dir/absent"; fi
if [ -f "$TOKEN_FILE" ]; then cp -a "$TOKEN_FILE" "$backup_dir/previous-token"; else : > "$backup_dir/absent-token"; fi

rollback() {
    local rc="${1:-1}"
    trap - ERR HUP INT TERM
    set +e
    local failed=0
    if [ -n "${tmp_target:-}" ]; then
        rm -f -- "$tmp_target" || failed=1
    fi
    rm -f -- "$TARGET" || failed=1
    if [ -f "$backup_dir/previous" ]; then
        cp -a "$backup_dir/previous" "$TARGET" || failed=1
    fi
    rm -f -- "$TOKEN_FILE" || failed=1
    if [ -f "$backup_dir/previous-token" ]; then
        cp -a "$backup_dir/previous-token" "$TOKEN_FILE" || failed=1
    fi
    if [ "$failed" -eq 0 ]; then
        echo "ROLLBACK_VERIFIED backup=$backup_dir"
    else
        echo "ROLLBACK_FAILED backup=$backup_dir" >&2
    fi
    write_status failed "$rc"
    exit "$rc"
}
trap rollback ERR
trap 'rollback 129' HUP
trap 'rollback 130' INT
trap 'rollback 143' TERM

mkdir -p "$MERGED_DIR"
chmod 755 "$MERGED_DIR"
# Render into a sibling temp file, then move: a mid-pipeline failure under
# set -e must never leave a truncated live subscription behind (the verify
# path below only guards the window after the write).
tmp_target="$(mktemp "$MERGED_DIR/.merged.XXXXXX")"
if printf '%s' "$facts" | python3 -c 'import json,sys; print("\n".join(json.load(sys.stdin)["links"]))' \
    | sed -E "s/#[a-z]+-/#${NAME_PREFIX}-/" | base64 -w0 > "$tmp_target"; then
    chmod 644 "$tmp_target"
    mv -f -- "$tmp_target" "$TARGET"
else
    echo 'MERGED_SUB_RENDER_FAILED' >&2
    rollback 1
fi
mkdir -p "$STATUS_DIR" "$(dirname "$TOKEN_FILE")"
token_tmp="$(mktemp "$(dirname "$TOKEN_FILE")/.$(basename "$TOKEN_FILE").XXXXXX")"
chmod 600 "$token_tmp"
if printf '%s' "$TOKEN" > "$token_tmp"; then
    mv -f -- "$token_tmp" "$TOKEN_FILE"
else
    rm -f -- "$token_tmp"
    echo 'MERGED_SUB_TOKEN_WRITE_FAILED' >&2
    rollback 1
fi

http="$(curl -sS -m 8 --cacert "$CA_BUNDLE" --resolve "__DIRECT_HOST__:__DIRECT_PORT__:127.0.0.1" -o /dev/null -w '%{http_code}' \
    "https://__DIRECT_HOST__:__DIRECT_PORT__/s/merged/$TOKEN" 2>/dev/null || true)"
served="$(base64 -d < "$TARGET" 2>/dev/null | grep -cE '^(vless|hysteria2)://' || true)"
echo "merged_sub_http=${http:-000} served=$served"
if [ "$http" != '200' ] || [ "$served" != "$count" ]; then
    echo 'MERGED_SUB_VERIFY_FAILED' >&2
    rollback 1
fi
trap - ERR HUP INT TERM
echo "APPLY_BACKUP_DIR=$backup_dir"
echo 'MERGED_SUB_APPLIED'
write_status success 0
'@.Replace("__APPLY__", $applyLiteral).Replace("__TOKEN__", $Token).
  Replace("__NAME_PREFIX__", $lane.Prefix).Replace("__PREFIX__", $lane.Prefix).
  Replace("__DIRECT_HOST__", $directUri.Host).
  Replace("__DIRECT_PORT__", "$($directUri.Port)").
  Replace("__STANDBY__", $lane.Standby)

Invoke-LauncherRemoteCommand -Python $script:Python -ProjectRoot $repoRoot -Config $Config -Profile $Profile -Command $remoteCommand -RemoteTempPrefix "merged-sub" -ViaTempFile

$urlFile = Join-Path $configDir $lane.UrlFile
$urls = @(
  "$($lane.Direct)/s/merged/$Token"
  "$($lane.Cdn)/s/merged/$Token"
  "$($lane.Standby)/s/merged/$Token"
) -join "`n"
Set-MergedSubscriptionSecret -Path $urlFile -Content $urls
Write-Output "merged_sub_url_file=$urlFile"
