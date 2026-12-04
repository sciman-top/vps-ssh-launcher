#requires -Version 7
# 2026-12-05 fetch and verify the WorkBuddy provider plugin v1.0.2 on bwg into
# a fresh staging dir. No production path is touched: the file only lands in
# /root/cpa-v8115-build/plugin. Verification chain:
#   zip sha256 == GitHub release asset digest == checksums.txt line
#   checksums.txt sha256 == GitHub asset digest (pinned below)
#   embedded Go buildinfo vcs.revision == reviewed public commit, tree not
#   marked modified. Secrets never printed.
param()
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. (Join-Path $repoRoot 'scripts/lib/project_environment.ps1')
$python = Resolve-ProjectPython -ProjectRoot $repoRoot
$config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot
$command = @'
set -Eeuo pipefail
umask 077
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
BASE=https://github.com/luode0320/cpa-workbuddy-plugin/releases/download/workbuddy-provider-v1.0.2
STAGE=/root/cpa-v8115-build/plugin
ZIP=workbuddy-provider_1.0.2_linux_amd64.zip
ZIP_SHA=7ed385744bdb30b1714973afeba2d4abe9a9de7bccd338672acea0774c357416
SUMS_SHA=0671604d31b2200fa888ca6ff131527a74936e0d72781c7d6a7b0fc93580e19e
REVIEWED_COMMIT=50ed71c6f50e80e1729ae253a86a21b52551a76e
# The staging dir is this script's own exact path and holds only what it
# downloads; reset it so a refused attempt can be repeated.
rm -rf --one-file-system "$STAGE"
mkdir -m 700 -p "$STAGE"
cd "$STAGE"
curl --fail --silent --show-error --location --max-time 240 --output "$ZIP" "$BASE/$ZIP"
curl --fail --silent --show-error --location --max-time 60 --output checksums.txt "$BASE/checksums.txt"
GOT_ZIP=$(sha256sum "$ZIP" | cut -d' ' -f1)
GOT_SUMS=$(sha256sum checksums.txt | cut -d' ' -f1)
[ "$GOT_ZIP" = "$ZIP_SHA" ] || { log "ZIP_SHA_MISMATCH got=$GOT_ZIP"; exit 20; }
[ "$GOT_SUMS" = "$SUMS_SHA" ] || { log "CHECKSUMS_FILE_SHA_MISMATCH got=$GOT_SUMS"; exit 20; }
grep -q "^$ZIP_SHA  $ZIP\$" checksums.txt || { log CHECKSUMS_LINE_MISSING; exit 20; }
log "ZIP_VERIFIED sha=$GOT_ZIP (asset digest == checksums.txt)"
python3 - "$ZIP" <<'PY'
import hashlib, re, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as archive:
    members = [n for n in archive.namelist() if n.endswith(".so")]
    if members != ["workbuddy-provider.so"]:
        raise SystemExit("ZIP_MEMBERS_UNEXPECTED %r" % archive.namelist())
    data = archive.read(members[0])
digest = hashlib.sha256(data).hexdigest()
if data[:4] != b"\x7fELF" or data[4] != 2:
    raise SystemExit("NOT_ELF64")
revision = re.search(rb"vcs\.revision=([0-9a-f]{40})", data)
modified = re.search(rb"vcs\.modified=(\w+)", data)
path = re.search(rb"(?:^|\n)path\t([\x21-\x7e]+)", data)
toolchain = re.search(rb"go1\.\d+(?:\.\d+)?", data[data.find(b"\xff Go buildinf:"):][:4096])
print("SO_SHA256 " + digest)
print("SO_SIZE %d" % len(data))
print("SO_MODULE " + (path.group(1).decode() if path else "unknown"))
print("SO_TOOLCHAIN " + (toolchain.group(0).decode() if toolchain else "unknown"))
print("SO_VCS_REVISION " + (revision.group(1).decode() if revision else "missing"))
print("SO_VCS_MODIFIED " + (modified.group(1).decode() if modified else "absent"))
PY
python3 - "$ZIP" "$REVIEWED_COMMIT" <<'PY'
import os, re, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as archive:
    data = archive.read("workbuddy-provider.so")
revision = re.search(rb"vcs\.revision=([0-9a-f]{40})", data)
modified = re.search(rb"vcs\.modified=true", data)
if not revision or revision.group(1).decode() != sys.argv[2]:
    raise SystemExit("SO_VCS_REVISION_MISMATCH got=%s" % (revision.group(1).decode() if revision else None))
if modified:
    raise SystemExit("SO_BUILT_FROM_DIRTY_TREE")
# Only the verified bytes land on disk: the one known member is written by
# its name, never through archive-path extraction.
with open("workbuddy-provider.so", "wb") as out:
    out.write(data)
os.chmod("workbuddy-provider.so", 0o755)
print("SO_PROVENANCE_OK commit=" + sys.argv[2])
PY
ls -la "$STAGE"
echo PLUGIN_FETCH_OK
'@
Invoke-LauncherRemoteCommand -Python $python -ProjectRoot $repoRoot -Config $config -Profile bwg -Command $command -IdleTimeoutSeconds 300 -HardTimeoutSeconds 600
