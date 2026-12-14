#requires -Version 7
# Stage the two hardened plugin candidates on Aliyun under /root/cpa-plugins-20261214.
# Bytes only: no service, config, credential or live plugin directory is touched.
# Each file lands under a dot-part name, is verified against its expected sha256
# on the host, and is renamed into place only when the hash matches.
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $repo 'scripts/lib/project_environment.ps1')
Initialize-WindowsProcessEnvironment
$py = Resolve-ProjectPython -ProjectRoot $repo -AllowPyLauncher
$src = Join-Path $env:USERPROFILE 'HG03-work\cpa-review-20261214\out'
$items = @(
  @{ File = 'workbuddy-provider-1.2.0-hardened.2.so'; Name = 'workbuddy-provider.so'; Sha = '5594365b1616bc62e457cdae3b9d0284dadce53789d6ee2c3996f804dd8cd6f6' },
  @{ File = 'traework-provider-1.0.6-hardened.1.so'; Name = 'traework-provider.so'; Sha = '25239f84755562170896e4f89ff2882487e1881c1e7f1368bdc7e63af84f31f9' }
)
$template = @'
set -Eeuo pipefail
umask 077
d=/root/cpa-plugins-20261214
mkdir -p "$d"
chmod 700 "$d"
cat > "$d/.__NAME__.part"
echo "__SHA__  $d/.__NAME__.part" | sha256sum -c - >/dev/null && mv -f "$d/.__NAME__.part" "$d/__NAME__" && echo "STAGED name=__NAME__ bytes=$(stat -c %s "$d/__NAME__") sha=$(sha256sum "$d/__NAME__" | cut -c1-64)"
'@
foreach ($item in $items) {
  $path = Join-Path $src $item.File
  if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "candidate missing: $path" }
  $local = (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLowerInvariant()
  if ($local -ne $item.Sha) { throw "local candidate hash mismatch for $($item.File): $local" }
  $cmd = $template.Replace('__NAME__', $item.Name).Replace('__SHA__', $item.Sha)
  # Invoke-LauncherPython streams the remote output and returns the exit code.
  $rc = Invoke-LauncherPython -Python $py -ProjectRoot $repo -LauncherArgs @(
    '--profile', 'aliyun', 'run', '--command', $cmd, '--stdin-file', $path,
    '--command-timeout', '0', '--command-hard-timeout', '600'
  )
  if ($rc -ne 0) { throw "staging failed for $($item.File) (exit $rc)" }
}
