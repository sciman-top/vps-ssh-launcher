#requires -Version 7
# Seconds-level pre-flight before the gate suite (2026-12-16 upgrade-cycle
# analysis, candidate 5): run the cheapest gate legs on the files you actually
# changed, so a formatting drift, a lint regression or an affected-test
# failure stops costing a 4-6 minute full-gate rerun to discover.
#
# This is a filter, not a gate. It proves nothing about the untouched tree
# and never replaces scripts/run_gates.ps1: leg order, receipts and the
# authoritative pass/fail stay there. Scope rules mirror the Focused profile
# where they exist:
#   - static legs (ruff check / ruff format --check / mypy) run on changed
#     Python files only, and only when there are any;
#   - pytest targets are the changed test files, plus every
#     tests/test_*<stem>*.py match for a changed source file
#     (vps_ssh_launcher/**, scripts/**, the root entrypoints); a changed
#     tests support module (conftest, fixture helpers) widens to the whole
#     tests tree because it can change collection for every test;
#   - the stem mapping is deliberately dumb, so -Tests appends explicit
#     targets for its known blind spots (e.g. cpa_*_guardrails.ps1 maps to
#     test_cpa_guardrails_script.py only by human knowledge);
#   - git diff --check always runs when the tree is dirty.
# Judge the run by the printed markers, never the exit code alone: piping
# this script's output through tail loses the exit code (2026-12-07 lesson).
param(
  # Explicit pytest path additions for targets the stem mapping cannot see.
  [string[]]$Tests = @()
)

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
. (Join-Path $PSScriptRoot "lib\project_environment.ps1")

function Invoke-PrecheckLeg {
  param(
    [Parameter(Mandatory = $true)][string]$Id,
    [Parameter(Mandatory = $true)][string[]]$Command,
    [int[]]$ToleratedExitCodes = @()
  )

  # Out-Host keeps the child's stdout off this function's output stream: a
  # native command's lines returned alongside the boolean would make
  # `-not (Invoke-PrecheckLeg ...)` see a truthy multi-element array and
  # silently swallow every failure.
  & $Command[0] @($Command | Select-Object -Skip 1) | Out-Host
  $exitCode = $LASTEXITCODE
  if ($exitCode -eq 0 -or $ToleratedExitCodes -contains $exitCode) {
    Write-Host ("==> precheck:{0} OK (exit {1})" -f $Id, $exitCode)
    return $true
  }
  Write-Host ("==> precheck:{0} FAIL (exit {1})" -f $Id, $exitCode)
  return $false
}

Push-Location $repoRoot
try {
  # Changed files from the working tree: staged, unstaged and untracked.
  # Indexed renames report "old -> new"; only the new side exists on disk.
  # Deleted paths are dropped: there is nothing left to check on them.
  $changed = @()
  foreach ($line in @(& git -C $repoRoot status --porcelain -uall)) {
    if ([string]::IsNullOrWhiteSpace($line)) { continue }
    $path = $line.Substring(3)
    if ($path.StartsWith('"') -and $path.EndsWith('"')) {
      $path = $path.Substring(1, $path.Length - 2)
    }
    if ($path -match " -> ") {
      $path = ($path -split " -> ", 2)[-1]
    }
    if (Test-Path -LiteralPath (Join-Path $repoRoot $path) -PathType Leaf) {
      $changed += ($path -replace "\\", "/")
    }
  }

  if ($changed.Count -eq 0) {
    Write-Host "PRECHECK_RESULT=PASS (working tree clean)"
    Write-Host "PRECHECK_EXIT=0"
    return
  }

  $python = Resolve-ProjectPython -ProjectRoot $repoRoot
  $pythonExe = $python.Exe

  $pyTargets = @($changed | Where-Object { $_ -match "\.py$" })
  $testChanged = @($pyTargets | Where-Object {
    ($_ -match "^tests/") -and (
      (Split-Path -Leaf $_) -like "test_*.py" -or
      (Split-Path -Leaf $_) -like "*_test.py"
    )
  })
  # A support module (conftest, fixture helpers) can change collection and
  # fixtures for every test, so its change widens the behavior leg to the
  # whole tests tree -- the same rule the Focused profile applies.
  $supportChanged = @(
    $pyTargets |
      Where-Object { ($_ -match "^tests/") -and ($testChanged -notcontains $_) }
  )

  $failed = [System.Collections.Generic.List[string]]::new()
  $diffLines = @(& git -C $repoRoot diff --check)
  if ($LASTEXITCODE -ne 0) {
    Write-Host ("==> precheck:diff FAIL: {0}" -f ($diffLines -join "; "))
    $failed.Add("precheck:diff")
  } else {
    Write-Host "==> precheck:diff OK"
  }

  if ($pyTargets.Count -gt 0) {
    if (-not (Invoke-PrecheckLeg -Id "ruff" -Command (@($pythonExe, "-m", "ruff", "check") + $pyTargets))) {
      $failed.Add("precheck:ruff")
    }
    if (-not (Invoke-PrecheckLeg -Id "format" -Command (@($pythonExe, "-m", "ruff", "format", "--check") + $pyTargets))) {
      $failed.Add("precheck:format")
    }
    if (-not (Invoke-PrecheckLeg -Id "mypy" -Command (@($pythonExe, "-m", "mypy", "--explicit-package-bases") + $pyTargets))) {
      $failed.Add("precheck:mypy")
    }
  }

  # Pytest targets: changed tests, stem matches from changed sources, then
  # explicit -Tests additions. The mapping is printed so blind spots stay
  # visible instead of silently shrinking the net.
  $testTargets = [System.Collections.Generic.List[string]]::new()
  foreach ($test in $testChanged) { $testTargets.Add($test) }
  if ($supportChanged.Count -gt 0) {
    $testTargets.Add("tests")
  } else {
    $sourceChanged = @(
      $changed | Where-Object { ($_ -match "\.(py|ps1)$") -and ($_ -notmatch "^tests/") }
    )
    foreach ($source in $sourceChanged) {
      $stem = [IO.Path]::GetFileNameWithoutExtension($source)
      $stemMatches = Get-ChildItem -LiteralPath (Join-Path $repoRoot "tests") `
        -Filter ("test_*" + $stem + "*.py") -File |
        Sort-Object Name |
        ForEach-Object { "tests/" + $_.Name }
      foreach ($item in @($stemMatches)) { $testTargets.Add($item) }
    }
  }
  foreach ($extra in @($Tests | Where-Object { $_ })) {
    if (-not (Test-Path -LiteralPath (Join-Path $repoRoot $extra))) {
      throw "-Tests target does not exist: $extra"
    }
    $testTargets.Add($extra)
  }
  $testTargets = @($testTargets | Sort-Object -Unique)

  if ($testTargets.Count -gt 0) {
    Write-Host (
      "==> precheck:pytest targets: {0} (extend with -Tests for stem-mapping blind spots)" -f
      ($testTargets -join ", ")
    )
    # Match the gate lane's fixture-privacy contract (tests/conftest.py only
    # goes private on an explicit "1").
    $previousPrivateTmp = $env:VPS_SSH_LAUNCHER_PRIVATE_TEST_TMP
    $env:VPS_SSH_LAUNCHER_PRIVATE_TEST_TMP = "1"
    try {
      if (-not (Invoke-PrecheckLeg -Id "test" -Command (@($pythonExe, "-m", "pytest", "-q") + $testTargets) -ToleratedExitCodes @(5))) {
        $failed.Add("precheck:test")
      }
    } finally {
      $env:VPS_SSH_LAUNCHER_PRIVATE_TEST_TMP = $previousPrivateTmp
    }
  } elseif ($pyTargets.Count -eq 0) {
    Write-Host "==> precheck:pytest skipped (no Python change to map)"
  } else {
    Write-Host "==> precheck:pytest skipped (no test maps to the changed sources)"
  }

  if ($failed.Count -gt 0) {
    Write-Host ("PRECHECK_RESULT=FAIL (legs: {0})" -f ($failed -join ", "))
    Write-Host "PRECHECK_EXIT=1"
    exit 1
  }
  Write-Host "PRECHECK_RESULT=PASS"
  Write-Host "PRECHECK_EXIT=0"
} finally {
  Pop-Location
}
