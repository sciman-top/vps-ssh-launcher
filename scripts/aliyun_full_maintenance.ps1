#requires -Version 7
[CmdletBinding()]
param(
  [string]$Config,
  [string]$TargetConfig,
  [ValidateSet("Observe", "RunNow")]
  [string]$Mode = "Observe",
  [string]$OutputDirectory,
  [switch]$RunIntegration
)

# Full-chain automated maintenance orchestrator for the Aliyun VPS.
# Observe runs read-only checks (CPA guardrails, monthly system maintenance
# status, and host parameter tuning/health). RunNow executes the monthly
# maintenance wrapper under the shared lock and re-verifies all Aliyun services.

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
. (Join-Path $PSScriptRoot "lib\project_environment.ps1")

if (-not $RunIntegration) {
  throw "Fresh Aliyun maintenance runs require -RunIntegration."
}

Initialize-WindowsProcessEnvironment
$script:Python = Resolve-ProjectPython -ProjectRoot $repoRoot -AllowPyLauncher
if (-not $Config -and $TargetConfig) {
  $Config = $TargetConfig
}
$launcherConfig = Resolve-LauncherConfigPath -ProjectRoot $repoRoot -Config $Config
if (-not (Test-Path -LiteralPath $launcherConfig -PathType Leaf)) {
  throw "Launcher config not found: $launcherConfig"
}
if (-not $TargetConfig) {
  $TargetConfig = $launcherConfig
}
$TargetConfig = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($TargetConfig)
if (-not (Test-Path -LiteralPath $TargetConfig -PathType Leaf)) {
  throw "Target config not found: $TargetConfig"
}
if ((Resolve-Path -LiteralPath $TargetConfig).Path -ne (Resolve-Path -LiteralPath $launcherConfig).Path) {
  throw "Config and TargetConfig must identify the same target file for every Aliyun step."
}

$runsRoot = if ($OutputDirectory) {
  $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
} else {
  $localRunsRoot = Resolve-LauncherUserDataPath -Leaf "full-maintenance-runs" -Scope Local
  if ($localRunsRoot) { $localRunsRoot } else { Join-Path $repoRoot ".full-maintenance-runs" }
}
New-Item -ItemType Directory -Path $runsRoot -Force | Out-Null
$runStarted = [DateTime]::UtcNow
$runId = $runStarted.ToString("yyyyMMddTHHmmssZ") + "-" + [guid]::NewGuid().ToString("N").Substring(0, 8)
$logPath = Join-Path $runsRoot "$runId-aliyun-$($Mode.ToLowerInvariant()).log"
$summaryPath = Join-Path $runsRoot "$runId-aliyun-$($Mode.ToLowerInvariant()).json"
$script:steps = [System.Collections.Generic.List[object]]::new()

function Write-RunLine {
  param([AllowEmptyString()][string]$Line)

  Add-Content -LiteralPath $logPath -Value $Line -Encoding utf8NoBOM
  Write-Output $Line
}

function Invoke-LocalStep {
  param(
    [Parameter(Mandatory = $true)][string]$Name,
    [Parameter(Mandatory = $true)][string]$Path,
    [string[]]$Arguments = @(),
    [switch]$ContinueOnFailure
  )

  $started = [DateTime]::UtcNow
  Write-RunLine "STEP_START name=$Name"
  $output = @()
  $code = 0
  try {
    $output = @(& pwsh -NoProfile -ExecutionPolicy Bypass -File $Path @Arguments 2>&1)
    $code = [int]$LASTEXITCODE
  }
  catch {
    $output += $_.Exception.Message
    $code = 1
  }
  foreach ($line in $output) {
    Write-RunLine ([string]$line)
  }
  $status = if ($code -eq 0) { "PASS" } else { "FAIL" }
  $finished = [DateTime]::UtcNow
  Write-RunLine "STEP_END name=$Name status=$status exit=$code"
  $script:steps.Add([pscustomobject]@{
      name = $Name
      status = $status
      exit_code = $code
      started_at = $started.ToString("o")
      finished_at = $finished.ToString("o")
      duration_seconds = [Math]::Round(($finished - $started).TotalSeconds, 2)
  })
  if ($code -ne 0) {
    if ($ContinueOnFailure) {
      $script:exitCode = 1
      return
    }
    throw "Step $Name failed with exit code $code."
  }
}

function Invoke-RemoteStep {
  param(
    [Parameter(Mandatory = $true)][string]$Name,
    [Parameter(Mandatory = $true)][string]$Command,
    [int]$IdleTimeoutSeconds = 180,
    [int]$HardTimeoutSeconds = 360
  )

  $started = [DateTime]::UtcNow
  Write-RunLine "STEP_START name=$Name"
  $code = 0
  try {
    $result = Invoke-LauncherRemoteCommand `
      -Python $script:Python -ProjectRoot $repoRoot -Config $launcherConfig -Profile "aliyun" `
      -Command $Command -CaptureOutput `
      -IdleTimeoutSeconds $IdleTimeoutSeconds -HardTimeoutSeconds $HardTimeoutSeconds
    $output = @($result.Lines)
    Write-RunLine "REMOTE_OUTPUT_LINES=$($output.Count)"
    foreach ($line in $output) {
      Write-RunLine ([string]$line)
    }
    $errorOutput = @($result.StandardErrorLines)
    if ($errorOutput.Count -gt 0) {
      Write-RunLine "REMOTE_STDERR_LINES=$($errorOutput.Count)"
      foreach ($line in $errorOutput) {
        Write-RunLine ([string]$line)
      }
    }
    $code = [int]$result.ExitCode
  }
  catch {
    Write-RunLine $_.Exception.Message
    $code = 1
  }
  $status = if ($code -eq 0) { "PASS" } else { "FAIL" }
  $finished = [DateTime]::UtcNow
  Write-RunLine "STEP_END name=$Name status=$status exit=$code"
  $script:steps.Add([pscustomobject]@{
      name = $Name
      status = $status
      exit_code = $code
      started_at = $started.ToString("o")
      finished_at = $finished.ToString("o")
      duration_seconds = [Math]::Round(($finished - $started).TotalSeconds, 2)
  })
  if ($code -ne 0) {
    throw "Step $Name failed with exit code $code."
  }
}

$oldIntegration = [Environment]::GetEnvironmentVariable(
  "VPS_SSH_LAUNCHER_RUN_INTEGRATION",
  "Process"
)
$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"
$script:exitCode = 0
try {
  $cpaScript = Join-Path $repoRoot "scripts\cpa_aliyun_guardrails.ps1"
  $systemScript = Join-Path $repoRoot "scripts\system_maintenance_cron.ps1"
  $tuningScript = Join-Path $repoRoot "scripts\aliyun_host_tuning.ps1"

  $probeArgs = @("-Profile", "aliyun", "-Config", $launcherConfig)
  $cpaArgs = @("-Profile", "aliyun", "-Config", $launcherConfig, "-Observe")

  $observeContinue = ($Mode -eq "Observe")
  Invoke-LocalStep -Name "cpa-aliyun-observe-pre" -Path $cpaScript -Arguments $cpaArgs -ContinueOnFailure:$observeContinue
  Invoke-LocalStep -Name "system-maintenance-read" -Path $systemScript -Arguments $probeArgs -ContinueOnFailure:$observeContinue
  Invoke-LocalStep -Name "aliyun-host-tuning-read" -Path $tuningScript -Arguments $probeArgs -ContinueOnFailure:$observeContinue

  if ($Mode -eq "RunNow") {
    Invoke-RemoteStep -Name "system-maintenance-run-now" `
      -Command "bash /usr/local/sbin/monthly-maintenance.sh" `
      -IdleTimeoutSeconds 1200 -HardTimeoutSeconds 1800
    Invoke-LocalStep -Name "cpa-aliyun-observe-post" -Path $cpaScript -Arguments $cpaArgs
    Invoke-LocalStep -Name "aliyun-host-tuning-post" -Path $tuningScript -Arguments $probeArgs
  }
}
catch {
  $script:exitCode = 1
  Write-RunLine "FULL_CHAIN_ERROR $($_.Exception.Message)"
}
finally {
  if ($null -eq $oldIntegration) {
    Remove-Item Env:VPS_SSH_LAUNCHER_RUN_INTEGRATION -ErrorAction SilentlyContinue
  }
  else {
    $env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = $oldIntegration
  }
}

$summary = [ordered]@{
  run_id = $runId
  profile = "aliyun"
  mode = $Mode
  status = if ($script:exitCode -eq 0) { "PASS" } else { "FAIL" }
  duration_seconds = [Math]::Round(([DateTime]::UtcNow - $runStarted).TotalSeconds, 2)
  log = $logPath
  steps = @($script:steps)
}
$summary | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $summaryPath -Encoding utf8NoBOM
Write-Output "FULL_CHAIN_RUN_ID=$runId"
Write-Output "FULL_CHAIN_SUMMARY=$summaryPath"
Write-Output "FULL_CHAIN_LOG=$logPath"
if ($script:exitCode -ne 0) {
  exit $script:exitCode
}
Write-Output "FULL_CHAIN_OK mode=$Mode profile=aliyun"
