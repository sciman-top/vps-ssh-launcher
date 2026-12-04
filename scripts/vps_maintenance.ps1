#requires -Version 7
[CmdletBinding()]
param(
  [string]$Config,
  [string]$TargetConfig,
  [ValidatePattern('^[A-Za-z0-9_.-]+$')]
  [string]$Profile = "bwg",
  [string]$OutputDirectory,
  [switch]$RunIntegration,
  [switch]$Apply,
  [switch]$RemoteWrite,
  [switch]$AutoApply,
  [switch]$VerifyHealth,
  [switch]$LaneAcceptance,
  [switch]$PlanOnly
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
. (Join-Path $PSScriptRoot "lib\project_environment.ps1")

function Resolve-MaintenancePolicyPath {
  param([string]$Value)

  if ($Value) {
    return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Value)
  }
  $path = Resolve-LauncherUserDataPath -Leaf "maintenance.toml"
  if (-not $path) {
    throw "APPDATA is unavailable; pass -Config explicitly."
  }
  return $path
}

function Resolve-MaintenanceTargetPath {
  param([string]$Value)

  if ($Value) {
    return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Value)
  }
  $path = Resolve-LauncherUserDataPath -Leaf "target.json"
  if (-not $path) {
    throw "APPDATA is unavailable; pass -TargetConfig explicitly."
  }
  return $path
}

function Invoke-VpsMaintenanceCli {
  param(
    [Parameter(Mandatory = $true)]
    [hashtable]$Python,
    [Parameter(Mandatory = $true)]
    [string[]]$Arguments,
    [Parameter(Mandatory = $true)]
    [string]$LogPath
  )

  $output = @(& $Python.Exe @($Python.Args + @(
        "-m",
        "vps_ssh_launcher.maintenance_cli"
      ) + $Arguments) 2>&1)
  $exitCode = $LASTEXITCODE
  $output | ForEach-Object {
    $line = [string]$_
    Add-Content -LiteralPath $LogPath -Value $line -Encoding utf8NoBOM
    [Console]::WriteLine($line)
  }
  return $exitCode
}

if ($Apply -and $AutoApply) {
  throw "-Apply and -AutoApply are mutually exclusive."
}
if ($AutoApply -and $RemoteWrite) {
  throw "-AutoApply cannot be combined with -RemoteWrite; it supplies the policy-gated remote-write boundary."
}
if ($Apply -and -not $RemoteWrite) {
  throw "-Apply requires -RemoteWrite; default execution is dry-run only."
}
if ($RemoteWrite -and -not $Apply) {
  throw "-RemoteWrite requires -Apply."
}
if (-not $RunIntegration) {
  throw "Fresh maintenance runs require -RunIntegration."
}
if ($LaneAcceptance -and $Profile -ne "bwg") {
  throw "-LaneAcceptance is restricted to bwg."
}
if ($PlanOnly -and ($Apply -or $AutoApply -or $VerifyHealth -or $LaneAcceptance)) {
  throw "-PlanOnly cannot be combined with -Apply, -AutoApply, -VerifyHealth, or -LaneAcceptance."
}

# A vasma reinstall or a menu reconfigure silently restores the stock REALITY
# shortIds, decoy page, nginx stealth, XHTTP front and Hysteria2 masquerade
# while every service stays active and every subscription keeps working. The
# read-only drift gate is the only thing that notices, so every maintenance
# pass runs it instead of waiting for the next manual audit. Both checks are
# read-only: the drift gate takes no lock and restarts nothing, and the
# acceptance lane only performs client handshakes from the host itself.
function Invoke-ProxyLaneChecks {
  param(
    [Parameter(Mandatory = $true)][string]$Profile,
    [Parameter(Mandatory = $true)][string]$TargetPath,
    [Parameter(Mandatory = $true)][string]$LogPath,
    [Parameter(Mandatory = $true)][string]$ScriptRoot,
    [switch]$WithAcceptance
  )

  $writeLog = {
    param($Lines)
    $Lines | ForEach-Object {
      Add-Content -LiteralPath $LogPath -Value ([string]$_) -Encoding utf8NoBOM
      [Console]::WriteLine([string]$_)
    }
  }

  $driftOutput = @(& pwsh -NoProfile -ExecutionPolicy Bypass `
      -File (Join-Path $ScriptRoot "proxy_hardening_drift.ps1") `
      -Profile $Profile -Config $TargetPath 2>&1)
  $driftExit = $LASTEXITCODE
  & $writeLog $driftOutput
  $driftVerdict = Get-LauncherVerdictLine -Output $driftOutput -Prefix "HARDENING_DRIFT=" -Fallback "HARDENING_DRIFT=unknown"
  if ($driftExit -ne 0) {
    throw "Proxy hardening drift on ${Profile} ($driftVerdict); re-run the named lanes. See $LogPath"
  }

  if (-not $WithAcceptance) {
    return
  }

  $acceptArguments = @(
    "-NoProfile", "-ExecutionPolicy", "Bypass",
    "-File", (Join-Path $ScriptRoot "proxy_lane_acceptance.ps1"),
    "-Profile", $Profile, "-Config", $TargetPath
  )
  # The obfs lane stays out of the vasma subscription, so its password lives
  # beside target.json instead of in the task arguments; the read path falls
  # back to the v1 key-reuse file (replay paths stay fail-closed on v2).
  $obfsPasswordFile = Resolve-LaneObfsPasswordFile -ConfigPath $TargetPath -Profile $Profile
  if ($obfsPasswordFile) {
    $acceptArguments += @("-ObfsPasswordFile", $obfsPasswordFile)
  }
  # Daily BWG observation covers the same public REALITY path used by clients.
  if ($Profile -eq "bwg") {
    $acceptArguments += @(
      "-PublicName", "fq.sciman.top",
      "-RealityPublicPort", "443"
    )
  }
  $acceptOutput = @(& pwsh @acceptArguments 2>&1)
  $acceptExit = $LASTEXITCODE
  & $writeLog $acceptOutput
  $verdict = Get-LauncherVerdictLine -Output $acceptOutput -Prefix "ACCEPTANCE_RESULT=" -Fallback "ACCEPTANCE_RESULT=unknown"
  if ($acceptExit -ne 0 -or $verdict -ne "ACCEPTANCE_RESULT=PASS") {
    throw "Proxy lane acceptance was not PASS on ${Profile} ($verdict). See $LogPath"
  }
}

# The bwg observe pass also captures the read-only CPA natural-traffic audit
# (cache hit ratios, SSE p50/p90, lane pressure over the trailing 24h). Its
# WARN lines are advisory signals a human judges (cache-cold, admit-peak
# band); they stay out of the verdict and the task exit code by design.
function Invoke-TrafficAuditObservation {
  param(
    [Parameter(Mandatory = $true)][hashtable]$Python,
    [Parameter(Mandatory = $true)][string]$Profile,
    [Parameter(Mandatory = $true)][string]$ScriptRoot,
    [Parameter(Mandatory = $true)][string]$LogPath
  )

  $writeLog = {
    param($Lines)
    $Lines | ForEach-Object {
      Add-Content -LiteralPath $LogPath -Value ([string]$_) -Encoding utf8NoBOM
      [Console]::WriteLine([string]$_)
    }
  }

  $output = @(& $Python.Exe @($Python.Args + @(
        (Join-Path $ScriptRoot "cpa_natural_traffic_audit.py"),
        "--ssh-profile", $Profile,
        "--hours", "24"
      )) 2>&1)
  $auditExit = $LASTEXITCODE
  & $writeLog $output
  & $writeLog @("TRAFFIC_AUDIT_EXIT=$auditExit")
  return [pscustomobject]@{
    ExitCode = $auditExit
    Warnings = @($output | Where-Object { ([string]$_).StartsWith("WARN:") }).Count
  }
}

# The S4U scheduled run executes in a non-interactive session (no toast or
# popup can display there), so this fixed-path ledger plus the task's
# non-zero exit code are the red-state surfaces; interactive manual runs see
# the thrown error directly in their terminal.
function Write-ObserveLedger {
  param(
    [Parameter(Mandatory = $true)][string]$RunsRoot,
    [Parameter(Mandatory = $true)][string]$Profile,
    [Parameter(Mandatory = $true)][ValidateSet("GREEN", "RED")][string]$Verdict,
    [Parameter(Mandatory = $true)][string]$Reason,
    [Parameter(Mandatory = $true)][string]$LogPath,
    [Parameter(Mandatory = $true)][string]$RunId,
    [int]$TrafficAuditExit = -1,
    [int]$TrafficAuditWarnings = -1
  )

  $ledger = [ordered]@{
    verdict = $Verdict
    reason = $Reason
    profile = $Profile
    run_id = $RunId
    completed_at_utc = [DateTime]::UtcNow.ToString("o")
    log_path = $LogPath
    traffic_audit_exit = $TrafficAuditExit
    traffic_audit_warnings = $TrafficAuditWarnings
  }
  $path = Join-Path $RunsRoot "latest-$Profile-observe.json"
  try {
    $ledger | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $path -Encoding utf8NoBOM
  }
  catch {
    Write-Warning "Failed to write the observe ledger ${path}: $($_.Exception.Message)"
  }
}

Initialize-WindowsProcessEnvironment
$policyPath = Resolve-MaintenancePolicyPath -Value $Config
$targetPath = Resolve-MaintenanceTargetPath -Value $TargetConfig
if (-not (Test-Path -LiteralPath $policyPath -PathType Leaf)) {
  throw "Maintenance policy not found: $policyPath"
}
if (-not (Test-Path -LiteralPath $targetPath -PathType Leaf)) {
  throw "Target config not found: $targetPath"
}

$python = Resolve-ProjectPython -ProjectRoot $repoRoot
$runsRoot = if ($OutputDirectory) {
  $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
} else {
  # Resolve lazily: an explicit -OutputDirectory must not depend on the
  # user-data root existing on this host.
  $localRunsRoot = Resolve-LauncherUserDataPath -Leaf "maintenance-runs" -Scope Local
  if ($localRunsRoot) { $localRunsRoot } else { Join-Path $repoRoot ".maintenance-runs" }
}
New-Item -ItemType Directory -Path $runsRoot -Force | Out-Null
$runId = [DateTime]::UtcNow.ToString("yyyyMMddTHHmmssZ") + "-" + [guid]::NewGuid().ToString("N").Substring(0, 8)
$logPath = Join-Path $runsRoot "$runId-$Profile.log"
$planPath = Join-Path $runsRoot "$runId-$Profile-plan.json"
$trafficAuditExit = -1
$trafficAuditWarnings = -1

$oldIntegration = [Environment]::GetEnvironmentVariable(
  "VPS_SSH_LAUNCHER_RUN_INTEGRATION",
  "Process"
)
$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"
try {
  Push-Location $repoRoot
  try {
    $planArgs = @(
      "--config", $policyPath,
      "--json",
      "plan",
      "--live-inventory",
      "--run-integration",
      "--target-config", $targetPath,
      "--profile", $Profile,
      "--output", $planPath
    )
    $planExit = Invoke-VpsMaintenanceCli -Python $python -Arguments $planArgs -LogPath $logPath
    if ($planExit -ne 0) {
      throw "Maintenance plan was not admissible; exit code $planExit. See $logPath"
    }

    if ($PlanOnly) {
      # -PlanOnly is for orchestrators (e.g. bwg_full_maintenance.ps1) that run
      # CPA doctor, drift, and acceptance as their own explicit steps. Skip the
      # piggybacked observe checks and do not overwrite the full-observe ledger.
      Write-Output "MAINTENANCE_RUN_OK profile=$Profile plan=$planPath log=$logPath apply=False auto_apply=False plan_only=True"
      return
    }

    if ($Apply -or $AutoApply) {
      # The review step reuses the redacted snapshot that live planning wrote
      # beside the plan. Manual Apply remains --remote-write plus the policy
      # boundary; unattended Apply keeps its explicit --unattended gate.
      $planName = [IO.Path]::GetFileNameWithoutExtension($planPath)
      if ($planName -notmatch '^[A-Za-z0-9._-]+$') {
        throw "The generated maintenance plan has an invalid file name."
      }
      $reviewInventoryPath = Join-Path (Split-Path -Parent $planPath) "$planName-inventory.json"
      if (-not (Test-Path -LiteralPath $reviewInventoryPath -PathType Leaf)) {
        throw "The maintenance review inventory is missing: $reviewInventoryPath"
      }
      $inventoryState = Get-Item -LiteralPath $reviewInventoryPath -Force
      if (($inventoryState.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "The maintenance review inventory must not be a symlink or junction."
      }
      # The review must be a SECOND, independent plan: reusing $planPath meant the
      # reviewed plan was never written at all ("plan" without --output persists
      # state only), so the fingerprint comparison below compared the live plan
      # with the inventory that live plan had just been built from -- a check
      # that can never fail. Recompute from the saved snapshot and require an
      # identical plan identity before applying anything.
      $livePlan = Get-Content -LiteralPath $planPath -Raw | ConvertFrom-Json
      if ([string]$livePlan.plan_id -notmatch '^plan-[0-9a-f]{16}$') {
        throw "The generated maintenance plan has an invalid plan_id."
      }
      $reviewedInventory = Get-Content -LiteralPath $reviewInventoryPath -Raw | ConvertFrom-Json
      if ([string]$livePlan.inventory_fingerprint -ne [string]$reviewedInventory.fingerprint) {
        throw "The live plan does not match its saved inventory fingerprint."
      }
      $reviewPlanPath = Join-Path (Split-Path -Parent $planPath) "$planName-review.json"
      if (Test-Path -LiteralPath $reviewPlanPath) {
        throw "The maintenance review plan output already exists: $reviewPlanPath"
      }
      $reviewArgs = @(
        "--config", $policyPath,
        "--json",
        "plan",
        "--inventory-file", $reviewInventoryPath,
        "--profile", $Profile,
        "--output", $reviewPlanPath
      )
      $reviewExit = Invoke-VpsMaintenanceCli -Python $python -Arguments $reviewArgs -LogPath $logPath
      if ($reviewExit -ne 0) {
        throw "Maintenance review plan was not admissible; exit code $reviewExit. See $logPath"
      }
      $reviewPlanState = Get-Item -LiteralPath $reviewPlanPath -Force -ErrorAction SilentlyContinue
      if ($null -eq $reviewPlanState) {
        throw "The maintenance review plan was not written: $reviewPlanPath"
      }
      if (($reviewPlanState.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "The maintenance review plan must not be a symlink or junction."
      }
      $reviewedPlan = Get-Content -LiteralPath $reviewPlanPath -Raw | ConvertFrom-Json
      if ([string]$reviewedPlan.plan_id -notmatch '^plan-[0-9a-f]{16}$') {
        throw "The reviewed maintenance plan has an invalid plan_id."
      }
      if ([string]$reviewedPlan.plan_id -ne [string]$livePlan.plan_id) {
        throw (
          "The reviewed plan does not reproduce the live plan " +
          "(review=$($reviewedPlan.plan_id) live=$($livePlan.plan_id)); " +
          "the inventory changed between collection and review."
        )
      }
      if ([string]$reviewedPlan.inventory_fingerprint -ne [string]$reviewedInventory.fingerprint) {
        throw "The review plan does not match its saved inventory fingerprint."
      }
      $applyArgs = @(
        "--config", $policyPath,
        "--json",
        "apply",
        "--plan-id", [string]$reviewedPlan.plan_id,
        "--yes",
        "--remote-write",
        "--run-integration",
        "--target-config", $targetPath,
        "--profile", $Profile
      )
      if ($AutoApply) {
        $applyArgs += "--unattended"
      }
      $applyExit = Invoke-VpsMaintenanceCli -Python $python -Arguments $applyArgs -LogPath $logPath
      if ($applyExit -ne 0) {
        throw "Maintenance apply was not verified; exit code $applyExit. See $logPath"
      }
    }
    # Existing S4U task definitions may require elevation to change. Keep the
    # daily observe path covered through its existing script entrypoint too.
    if ($VerifyHealth -or ($Profile -eq "bwg" -and -not ($Apply -or $AutoApply))) {
      if ($Profile -ne "bwg") { throw "-VerifyHealth is restricted to bwg." }
      $healthOutput = @(& pwsh -NoProfile -File (Join-Path $PSScriptRoot "cpa_bwg_guardrails.ps1") `
        -Profile bwg -Config $targetPath 2>&1)
      $healthExit = $LASTEXITCODE
      $healthOutput | ForEach-Object {
        Add-Content -LiteralPath $logPath -Value ([string]$_) -Encoding utf8NoBOM
        [Console]::WriteLine([string]$_)
      }
      if ($healthExit -ne 0) { throw "BWG strict health verification failed; exit code $healthExit. See $logPath" }
    }

    # Read-only trailing-24h traffic observation, bwg-only (CPA lives on bwg)
    # and observe-only (apply runs stay lean and verify through their own
    # apply/verify path). Runs after the strict doctor so the gate stays
    # first; a tool error here is recorded, never fatal.
    if ($Profile -eq "bwg" -and -not ($Apply -or $AutoApply)) {
      $audit = Invoke-TrafficAuditObservation -Python $python -Profile $Profile `
        -ScriptRoot $PSScriptRoot -LogPath $logPath
      $trafficAuditExit = $audit.ExitCode
      $trafficAuditWarnings = $audit.Warnings
    }

    # Observe passes already carry the daily task's integration grant, so the
    # lane checks ride along; -Apply runs stay lean and verify through their
    # own apply/verify path.
    if ($LaneAcceptance -or -not ($Apply -or $AutoApply)) {
      Invoke-ProxyLaneChecks -Profile $Profile -TargetPath $targetPath -LogPath $logPath `
        -ScriptRoot $PSScriptRoot `
        -WithAcceptance:($LaneAcceptance -or ($Profile -eq "bwg" -and -not ($Apply -or $AutoApply)))
    }

    Write-ObserveLedger -RunsRoot $runsRoot -Profile $Profile -Verdict GREEN `
      -Reason "all_steps_ok" -LogPath $logPath -RunId $runId `
      -TrafficAuditExit $trafficAuditExit -TrafficAuditWarnings $trafficAuditWarnings
  } finally {
    Pop-Location
  }
} catch {
  Write-ObserveLedger -RunsRoot $runsRoot -Profile $Profile -Verdict RED `
    -Reason $_.Exception.Message -LogPath $logPath -RunId $runId `
    -TrafficAuditExit $trafficAuditExit -TrafficAuditWarnings $trafficAuditWarnings
  throw
} finally {
  if ($null -eq $oldIntegration) {
    Remove-Item Env:VPS_SSH_LAUNCHER_RUN_INTEGRATION -ErrorAction SilentlyContinue
  } else {
    $env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = $oldIntegration
  }
}

Write-Output "MAINTENANCE_RUN_OK profile=$Profile plan=$planPath log=$logPath apply=$($Apply.IsPresent) auto_apply=$($AutoApply.IsPresent)"
