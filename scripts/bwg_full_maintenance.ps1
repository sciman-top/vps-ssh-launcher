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

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
. (Join-Path $PSScriptRoot "lib\project_environment.ps1")

if (-not $RunIntegration) {
  throw "Fresh BWG maintenance runs require -RunIntegration."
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
$maintenanceConfig = Resolve-LauncherUserDataPath -Leaf "maintenance.toml"
if (-not $maintenanceConfig) {
  throw "APPDATA is unavailable; the BWG control-plane policy path cannot be resolved."
}
$TargetConfig = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($TargetConfig)
if (-not (Test-Path -LiteralPath $TargetConfig -PathType Leaf)) {
  throw "Target config not found: $TargetConfig"
}
if ((Resolve-Path -LiteralPath $TargetConfig).Path -ne (Resolve-Path -LiteralPath $launcherConfig).Path) {
  throw "Config and TargetConfig must identify the same target file for every BWG step."
}

$runsRoot = if ($OutputDirectory) {
  $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
} else {
  # Resolve lazily: an explicit -OutputDirectory must not depend on the
  # user-data root existing on this host.
  $localRunsRoot = Resolve-LauncherUserDataPath -Leaf "full-maintenance-runs" -Scope Local
  if ($localRunsRoot) { $localRunsRoot } else { Join-Path $repoRoot ".full-maintenance-runs" }
}
New-Item -ItemType Directory -Path $runsRoot -Force | Out-Null
$runStarted = [DateTime]::UtcNow
$runId = $runStarted.ToString("yyyyMMddTHHmmssZ") + "-" + [guid]::NewGuid().ToString("N").Substring(0, 8)
$logPath = Join-Path $runsRoot "$runId-bwg-$($Mode.ToLowerInvariant()).log"
$summaryPath = Join-Path $runsRoot "$runId-bwg-$($Mode.ToLowerInvariant()).json"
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
    # Invoke through pwsh so an array of named arguments is parsed as script
    # parameters. Calling a .ps1 directly with array splatting treats the
    # strings as positional arguments on PowerShell 7.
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
    # Capture mode returns the remote exit code instead of throwing, so a
    # lane-specific code such as 75 (busy) survives into the step summary.
    $result = Invoke-LauncherRemoteCommand `
      -Python $script:Python -ProjectRoot $repoRoot -Config $launcherConfig -Profile "bwg" `
      -Command $Command -CaptureOutput `
      -IdleTimeoutSeconds $IdleTimeoutSeconds -HardTimeoutSeconds $HardTimeoutSeconds
    $output = @($result.Lines)
    Write-RunLine "REMOTE_OUTPUT_LINES=$($output.Count)"
    foreach ($line in $output) {
      Write-RunLine ([string]$line)
    }
    $errorOutput = @($result.StandardErrorLines)
    if ($errorOutput.Count -gt 0) {
      # Capture mode keeps stderr separate so a fail-closed marker cannot be
      # parsed as stdout. Preserve it in this run log rather than dropping it.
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
  $maintenanceScript = Join-Path $repoRoot "scripts\vps_maintenance.ps1"
  $cpaScript = Join-Path $repoRoot "scripts\cpa_bwg_guardrails.ps1"
  $v2rayScript = Join-Path $repoRoot "scripts\v2ray_agent_script_update_cron.ps1"
  $renewTlsScript = Join-Path $repoRoot "scripts\v2ray_agent_renewtls_cron.ps1"
  $vasmaScript = Join-Path $repoRoot "scripts\vasma_kernel_update_cron.ps1"
  $proxyDriftScript = Join-Path $repoRoot "scripts\proxy_hardening_drift.ps1"
  $proxyAcceptScript = Join-Path $repoRoot "scripts\proxy_lane_acceptance.ps1"
  $systemScript = Join-Path $repoRoot "scripts\system_maintenance_cron.ps1"
  $googleScript = Join-Path $repoRoot "scripts\google_ipv4_routing.ps1"

  # Use -PlanOnly so vps_maintenance.ps1 does not duplicate the CPA doctor,
  # proxy drift, and lane acceptance steps that this orchestrator runs explicitly.
  $maintenanceArgs = @(
    "-Profile", "bwg",
    "-RunIntegration",
    "-PlanOnly",
    "-Config", $maintenanceConfig,
    "-TargetConfig", $TargetConfig
  )
  $probeArgs = @("-Profile", "bwg", "-Config", $launcherConfig)
  $acceptArgs = @(
    "-Profile", "bwg",
    "-Config", $launcherConfig,
    "-PublicName", "fq.sciman.top",
    "-RealityPublicPort", "443"
  )
  $obfsPasswordFile = Resolve-LaneObfsPasswordFile -ConfigPath $launcherConfig -Profile "bwg"
  if ($obfsPasswordFile) {
    $acceptArgs += @("-ObfsPasswordFile", $obfsPasswordFile)
  }

  $observeContinue = ($Mode -eq "Observe")
  Invoke-LocalStep -Name "control-plane-plan" -Path $maintenanceScript -Arguments $maintenanceArgs -ContinueOnFailure:$observeContinue
  Invoke-LocalStep -Name "cpa-doctor-pre" -Path $cpaScript -Arguments $probeArgs -ContinueOnFailure:$observeContinue
  Invoke-LocalStep -Name "v2ray-agent-read" -Path $v2rayScript -Arguments $probeArgs -ContinueOnFailure:$observeContinue
  Invoke-LocalStep -Name "renewtls-read" -Path $renewTlsScript -Arguments $probeArgs -ContinueOnFailure:$observeContinue
  # Read-only mode of vasma_kernel_update_cron.ps1 inspects both xray and
  # sing-box wrappers, pin freshness, cron lines, and logs in one SSH pass.
  Invoke-LocalStep -Name "vasma-kernel-read" -Path $vasmaScript -Arguments ($probeArgs + @("-Kernel", "xray")) -ContinueOnFailure:$observeContinue
  Invoke-LocalStep -Name "proxy-hardening-read" -Path $proxyDriftScript -Arguments $probeArgs -ContinueOnFailure:$observeContinue
  Invoke-LocalStep -Name "system-maintenance-read" -Path $systemScript -Arguments $probeArgs -ContinueOnFailure:$observeContinue
  Invoke-LocalStep -Name "google-ipv4-read" -Path $googleScript -Arguments $probeArgs -ContinueOnFailure:$observeContinue

  if ($Mode -eq "RunNow") {
    Invoke-RemoteStep -Name "system-maintenance-run-now" `
      -Command "bash /usr/local/sbin/monthly-maintenance.sh" `
      -IdleTimeoutSeconds 1200 -HardTimeoutSeconds 1800
    Invoke-RemoteStep -Name "v2ray-agent-update-run-now" `
      -Command "bash /usr/local/sbin/vps-launcher-v2ray-agent-update.sh --apply" `
      -IdleTimeoutSeconds 180 -HardTimeoutSeconds 360
    Invoke-LocalStep -Name "cpa-doctor-post" -Path $cpaScript -Arguments $probeArgs
    Invoke-LocalStep -Name "proxy-hardening-post" -Path $proxyDriftScript -Arguments $probeArgs
    Invoke-LocalStep -Name "proxy-lane-acceptance" -Path $proxyAcceptScript -Arguments $acceptArgs
    Invoke-LocalStep -Name "control-plane-final-inventory" -Path $maintenanceScript -Arguments $maintenanceArgs
  }
  else {
    # Observe performs no remote writes; run lane acceptance once and skip
    # duplicate post-mutation doctor/inventory passes.
    Invoke-LocalStep -Name "proxy-lane-acceptance" -Path $proxyAcceptScript -Arguments $acceptArgs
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
  profile = "bwg"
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
Write-Output "FULL_CHAIN_OK mode=$Mode profile=bwg"
