#requires -Version 7
# Stage the LF-built Trae plugin (1.0.6-hardened.1, same source as the live artifact)
# on Aliyun under /root/cpa-trae-lf-20261215. Bytes only: no service, config,
# credential or live plugin directory is touched. The file lands under a dot-part
# name, is verified against its expected sha256 on the host, and is renamed into
# place only when the hash matches.
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $repo 'scripts/lib/project_environment.ps1')
Initialize-WindowsProcessEnvironment
$py = Resolve-ProjectPython -ProjectRoot $repo -AllowPyLauncher
$src = Join-Path $env:USERPROFILE 'HG03-work\cpa-review-20261214\out\traework-provider-1.0.6-hardened.1-lf.so'
$sha = '8bf89183172aeacbde27d027839f0673b161a2d6297e9e9baa17db880b9099dd'
$body = @'
set -Eeuo pipefail
umask 077
d=/root/cpa-trae-lf-20261215
mkdir -p "$d"
chmod 700 "$d"
cat > "$d/.traework-provider.so.part"
echo "__SHA__  $d/.traework-provider.so.part" | sha256sum -c - >/dev/null && mv -f "$d/.traework-provider.so.part" "$d/traework-provider.so" && echo "STAGED name=traework-provider.so bytes=$(stat -c %s "$d/traework-provider.so") sha=$(sha256sum "$d/traework-provider.so" | cut -c1-64)"
'@
if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { throw "candidate missing: $src" }
$local = (Get-FileHash -Algorithm SHA256 -LiteralPath $src).Hash.ToLowerInvariant()
if ($local -ne $sha) { throw "local candidate hash mismatch: $local" }
$body = $body.Replace('__SHA__', $sha)
# Invoke-LauncherPython streams the remote output and returns the exit code.
$rc = Invoke-LauncherPython -Python $py -ProjectRoot $repo -LauncherArgs @(
  '--profile', 'aliyun', 'run', '--command', $body, '--stdin-file', $src,
  '--command-timeout', '0', '--command-hard-timeout', '600'
)
if ($rc -ne 0) { throw "staging failed (exit $rc)" }
