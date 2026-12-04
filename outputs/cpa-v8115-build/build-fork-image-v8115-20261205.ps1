#requires -Version 7
# Build the fork-derived CPA image for the v8.1.15 generation (daily-cap overlay
# on upstream v8.1.15 720de54a1). Binary comes from the repo rebuild entry
# (scripts/cpa_fork_rebuild.ps1 -LowMemory) at
# /var/tmp/cpa-v8115-reviewed-output/CLIProxyAPI-8.1.15-daily-cap. Base image
# eceasy/cli-proxy-api:v8.1.15 is digest-pinned and double-verified against the
# Docker Hub tag digest.
param(
  [Parameter(Mandatory = $true)]
  [ValidatePattern("^[0-9a-f]{64}$")]
  [string]$BinarySha256,
  [switch]$Apply
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. (Join-Path $repoRoot 'scripts/lib/project_environment.ps1')
$python = Resolve-ProjectPython -ProjectRoot $repoRoot
$config = Resolve-LauncherConfigPath -ProjectRoot $repoRoot
$mode = if ($Apply) { 'apply' } else { 'dry-run' }
$ImageSuffix = 'daily-cap'
$command = @'
set -Eeuo pipefail
umask 077
MODE='__MODE__'
UPSTREAM_TAG='v8.1.15'
BINARY_SHA='__BINARY__'
FORK_BINARY_SRC=/var/tmp/cpa-v8115-reviewed-output/CLIProxyAPI-8.1.15-daily-cap
IMAGE_SUFFIX='__SUFFIX__'
OVERLAYS='daily-cap'
STAGE=/var/tmp/cpa-v8115-image-build
CONTEXT="$STAGE/image-context"
IMAGE="cli-proxy-api-fork:${UPSTREAM_TAG}-${IMAGE_SUFFIX}"
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }

BASE_REF="eceasy/cli-proxy-api:${UPSTREAM_TAG}"
if ! docker image inspect "$BASE_REF" >/dev/null 2>&1; then
  log "PULL_BASE $BASE_REF"
  docker pull "$BASE_REF"
fi
BASE_DIGEST=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$BASE_REF" | sed -n 's/.*@\(sha256:[0-9a-f]*\)$/\1/p' | head -1)
[ -n "$BASE_DIGEST" ] || { log "BASE_DIGEST_UNRESOLVED"; exit 20; }
HUB_DIGEST=$(curl --fail --silent --max-time 30 "https://hub.docker.com/v2/repositories/eceasy/cli-proxy-api/tags/${UPSTREAM_TAG}" | python3 -c 'import json,sys; d=json.load(sys.stdin); r=d["digest"]; print(r if r.startswith("sha256:") else "sha256:"+r)' 2>/dev/null || true)
if [ -n "$HUB_DIGEST" ] && [ "$HUB_DIGEST" != "$BASE_DIGEST" ]; then
  log "BASE_DIGEST_MISMATCH local=$BASE_DIGEST hub=$HUB_DIGEST"; exit 20
fi
log "BASE_DIGEST_OK $BASE_DIGEST"

mkdir -m 700 -p "$CONTEXT"
[ -s "$FORK_BINARY_SRC" ] || { log "FORK_BINARY_MISSING src=$FORK_BINARY_SRC"; exit 20; }
GOT_SHA=$(sha256sum "$FORK_BINARY_SRC" | cut -d' ' -f1)
[ "$GOT_SHA" = "$BINARY_SHA" ] || { log "FORK_BINARY_SHA_MISMATCH got=$GOT_SHA want=$BINARY_SHA"; exit 20; }
log "FORK_BINARY_SHA_OK $GOT_SHA"

# The gates run on an executable copy: a stage file that arrived by SFTP is
# 0644 and would fail the smoke run for a reason that says nothing about the
# binary (2026-12-05).
install -m 755 "$FORK_BINARY_SRC" "$CONTEXT/CLIProxyAPI-fork"
CANDIDATE="$CONTEXT/CLIProxyAPI-fork"

GLIBC_VIOLATIONS=$(docker run --rm --entrypoint /bin/sh -v "$CANDIDATE":/x:ro "$BASE_REF" \
  -c 'ldd /x 2>/dev/null | grep -oE "GLIBC_2\.(3[7-9]|[4-9][0-9])[0-9.]*" | sort -u' || true)
[ -z "$GLIBC_VIOLATIONS" ] || { log "GLIBC_SYMBOL_ABOVE_2_36 $GLIBC_VIOLATIONS"; exit 20; }
docker run --rm --entrypoint /bin/sh -v "$CANDIDATE":/x:ro "$BASE_REF" \
  -c '/x -h >/dev/null 2>&1 || /x --help >/dev/null 2>&1' || { log 'BOOKWORM_SMOKE_FAILED'; exit 20; }
log 'BOOKWORM_SMOKE_OK'

cat >"$CONTEXT/Dockerfile" <<'DOCKER'
FROM __BASE_REF__@__BASE_DIGEST__
LABEL org.opencontainers.image.base.name="eceasy/cli-proxy-api" \
      org.opencontainers.image.base.digest="__BASE_DIGEST__" \
      org.opencontainers.image.derived-by="vps-ssh-launcher/outputs/cpa-v8115-build/build-fork-image-v8115-20261205.ps1" \
      org.opencontainers.image.fork-binary.sha256="__BINARY_SHA__" \
      org.opencontainers.image.upstream.tag="v8.1.15" \
      org.opencontainers.image.fork.overlays="__OVERLAYS__" \
      org.opencontainers.image.build.site="bwg-isolated-docker"
COPY --chmod=0755 CLIProxyAPI-fork /CLIProxyAPI/CLIProxyAPI
DOCKER
sed -i "s|__BASE_REF__|$BASE_REF|; s|__BASE_DIGEST__|$BASE_DIGEST|; s|__BINARY_SHA__|$BINARY_SHA|; s|__OVERLAYS__|$OVERLAYS|" "$CONTEXT/Dockerfile"
log "CONTEXT_READY image=$IMAGE"

if [ "$MODE" = dry-run ]; then
  log "DRY_RUN_OK would_build=$IMAGE base=$BASE_REF@$BASE_DIGEST binary=$BINARY_SHA"
  exit 0
fi

log "BUILD_BEGIN $IMAGE"
docker build --pull=false --no-cache --label "org.opencontainers.image.created=$(date -u +%FT%TZ)" -t "$IMAGE" "$CONTEXT"

V=$(mktemp -d /root/fork-image-stage-XXXXXXXX)
trap 'rm -rf --one-file-system -- "$V"' EXIT
cid2=$(docker create "$IMAGE")
docker cp "$cid2:/CLIProxyAPI/CLIProxyAPI" "$V/from-built"
docker rm "$cid2" >/dev/null
BUILT_SHA=$(sha256sum "$V/from-built" | cut -d' ' -f1)
[ "$BUILT_SHA" = "$BINARY_SHA" ] || { log "BUILT_BINARY_SHA_MISMATCH got=$BUILT_SHA"; exit 20; }
log "BUILT_BINARY_SHA_OK $BUILT_SHA"

IMAGE_ID=$(docker image inspect --format '{{.Id}}' "$IMAGE")
FORK_LABEL=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.fork-binary.sha256"}}' "$IMAGE")
OVERLAY_LABEL=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.fork.overlays"}}' "$IMAGE")
TAG_LABEL=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.upstream.tag"}}' "$IMAGE")
log "BUILD_OK image=$IMAGE image_id=$IMAGE_ID fork_label=$FORK_LABEL overlays=$OVERLAY_LABEL tag=$TAG_LABEL"
rm -rf --one-file-system "$STAGE"
'@
$command = $command.Replace('__MODE__', $mode).Replace('__BINARY__', $BinarySha256.Trim()).Replace('__SUFFIX__', $ImageSuffix)
if ($command -match '__MODE__|__BINARY__|__SUFFIX__') { throw 'Unfilled placeholder.' }
Invoke-LauncherRemoteCommand -Python $python -ProjectRoot $repoRoot -Config $config -Profile bwg -Command $command -IdleTimeoutSeconds 300 -HardTimeoutSeconds 900
