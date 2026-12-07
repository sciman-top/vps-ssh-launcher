#requires -Version 7
# Build the fork-derived CPA image for the v8.1.17 generation with the handshake
# overload-retry overlay (daily-cap + overload-retry on upstream v8.1.17
# b2e9927fc1f8be7e4c801f1bec58a8fe6c2a3f00). The upstream tag is unchanged from the
# running image; the overlay suffix is what tells the two generations apart.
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
$command = @'
set -Eeuo pipefail
umask 077
MODE='__MODE__'
UPSTREAM_TAG='v8.1.17'
BINARY_SHA='__BINARY__'
FORK_BINARY_SRC='/var/tmp/cpa-v8117-overload-retry-output/CLIProxyAPI-8.1.17-daily-cap-overload-retry'
IMAGE_SUFFIX='daily-cap-overload-retry'
OVERLAYS='daily-cap+overload-retry'
STAGE=/var/tmp/cpa-v8117-overload-retry-image-build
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
# The running image was derived from this exact base; a repointed tag must not
# silently change the base under the same upstream version.
RUNNING_BASE_DIGEST=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.base.digest"}}' "$(docker inspect --format '{{.Image}}' cli-proxy-api)" 2>/dev/null || true)
if [ -n "$RUNNING_BASE_DIGEST" ] && [ "$RUNNING_BASE_DIGEST" != "$BASE_DIGEST" ]; then
  log "BASE_DIGEST_DRIFT running=$RUNNING_BASE_DIGEST local=$BASE_DIGEST"; exit 20
fi
log "BASE_DIGEST_OK $BASE_DIGEST base_matches_running=$([ -n "$RUNNING_BASE_DIGEST" ] && echo yes || echo unknown)"

mkdir -m 700 -p "$CONTEXT"
[ -s "$FORK_BINARY_SRC" ] || { log "FORK_BINARY_MISSING src=$FORK_BINARY_SRC"; exit 20; }
GOT_SHA=$(sha256sum "$FORK_BINARY_SRC" | cut -d' ' -f1)
[ "$GOT_SHA" = "$BINARY_SHA" ] || { log "FORK_BINARY_SHA_MISMATCH got=$GOT_SHA want=$BINARY_SHA"; exit 20; }
log "FORK_BINARY_SHA_OK $GOT_SHA"

install -m 755 "$FORK_BINARY_SRC" "$CONTEXT/CLIProxyAPI-fork"
CANDIDATE="$CONTEXT/CLIProxyAPI-fork"

GLIBC_VIOLATIONS=$(docker run --rm --entrypoint /bin/sh -v "$CANDIDATE":/x:ro "$BASE_REF" \
  -c 'ldd /x 2>/dev/null | grep -oE "GLIBC_2\.(3[7-9]|[4-9][0-9])[0-9.]*" | sort -u' || true)
[ -z "$GLIBC_VIOLATIONS" ] || { log "GLIBC_SYMBOL_ABOVE_2_36 $GLIBC_VIOLATIONS"; exit 20; }
docker run --rm --entrypoint /bin/sh -v "$CANDIDATE":/x:ro "$BASE_REF" \
  -c '/x -h >/dev/null 2>&1 || /x --help >/dev/null 2>&1' || { log 'BOOKWORM_SMOKE_FAILED'; exit 20; }
log 'BOOKWORM_SMOKE_OK'

# The overlay identity is compiled into the binary; read it back from the candidate so a
# wrong upload (the plain daily-cap build, for instance) cannot become this image.
COMMIT_LINE=$(docker run --rm --entrypoint /bin/sh -v "$CANDIDATE":/x:ro "$BASE_REF" \
  -c '/x --version 2>&1 || /x -v 2>&1 || true' | tr -d '\r')
case "$COMMIT_LINE" in
  *"$OVERLAYS"*) log "OVERLAY_IDENTITY_OK" ;;
  *) log "OVERLAY_IDENTITY_MISSING want=$OVERLAYS got=$(printf '%s' "$COMMIT_LINE" | head -c 300)"; exit 20 ;;
esac

cat >"$CONTEXT/Dockerfile" <<'DOCKER'
FROM __BASE_REF__@__BASE_DIGEST__
LABEL org.opencontainers.image.base.name="eceasy/cli-proxy-api" \
      org.opencontainers.image.base.digest="__BASE_DIGEST__" \
      org.opencontainers.image.derived-by="vps-ssh-launcher/outputs/cpa-v8117-overload-retry-build/build-fork-image-v8117-overload-retry-20261207.ps1" \
      org.opencontainers.image.fork-binary.sha256="__BINARY_SHA__" \
      org.opencontainers.image.upstream.tag="v8.1.17" \
      org.opencontainers.image.fork.overlays="__OVERLAYS__" \
      org.opencontainers.image.build.site="local-wsl"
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
$command = $command.Replace('__MODE__', $mode).Replace('__BINARY__', $BinarySha256.Trim())
if ($command -match '__MODE__|__BINARY__') { throw 'Unfilled placeholder.' }
Invoke-LauncherRemoteCommand -Python $python -ProjectRoot $repoRoot -Config $config -Profile bwg -Command $command -IdleTimeoutSeconds 300 -HardTimeoutSeconds 900
