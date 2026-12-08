#requires -Version 7
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][string]$Program,
  [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9-]{0,47}$')][string]$Tag,
  [switch]$Apply,
  [switch]$Remove
)

$ErrorActionPreference = 'Stop'

function Test-CaptureAdministrator {
  if (-not $IsWindows) { return $false }
  $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
  return ([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
  )
}

function Assert-CaptureRule {
  param($Rule, [string]$ExpectedName, [string]$Executable, [string[]]$Addresses)
  if ([string]$Rule.Name -cne $ExpectedName -or
      [string]$Rule.Group -cne 'CPA-CLIENT-CAPTURE-ISOLATION-v1' -or
      [string]$Rule.Direction -ne 'Outbound' -or
      [string]$Rule.Action -ne 'Block' -or
      [string]$Rule.Enabled -ne 'True' -or
      [string]$Rule.Profile -ne 'Any') {
    throw "REFUSE rule ownership or policy mismatch: $ExpectedName"
  }
  $applications = @($Rule | Get-NetFirewallApplicationFilter)
  $filters = @($Rule | Get-NetFirewallAddressFilter)
  if ($applications.Count -ne 1 -or $filters.Count -ne 1 -or
      [string]$applications[0].Program -ine $Executable) {
    throw "REFUSE rule program mismatch: $ExpectedName"
  }
  $actual = @($filters[0].RemoteAddress | ForEach-Object { ConvertTo-CaptureAddressKey $_ } | Sort-Object)
  $expected = @($Addresses | ForEach-Object { ConvertTo-CaptureAddressKey $_ } | Sort-Object)
  if (($actual -join ',') -cne ($expected -join ',')) {
    throw "REFUSE rule address mismatch: $ExpectedName"
  }
}

function ConvertTo-CaptureAddressKey {
  param([string]$Address)
  $parts = $Address.Split('-')
  if ($parts.Count -ne 2) { throw 'REFUSE unexpected firewall address shape.' }
  return (([Net.IPAddress]::Parse($parts[0])).ToString() + '-' +
    ([Net.IPAddress]::Parse($parts[1])).ToString())
}

function Invoke-CaptureIsolation {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory = $true)][string]$Program,
    [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9-]{0,47}$')][string]$Tag,
    [switch]$Apply,
    [switch]$Remove
  )
  if ($Apply -and $Remove) { throw 'Choose either -Apply or -Remove.' }
  $file = Get-Item -LiteralPath $Program
  if ($file.PSIsContainer -or
      ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or
      $file.Extension -ine '.exe') {
    throw 'Program must be a regular .exe file.'
  }
  $executable = $file.FullName
  $prefix = "CPA-CAPTURE-$Tag"
  # Explicit Block wins over Allow on Windows. Never combine Block Any with
  # loopback Allow. Exclude 127/8 and ::1 from the blocked destination ranges.
  # :: is an unspecified address, not a valid remote destination.
  $specs = @(
    @{ Name = "$prefix-V4"; Addresses = @('0.0.0.0-126.255.255.255', '128.0.0.0-255.255.255.255') },
    @{ Name = "$prefix-V6"; Addresses = @('::2-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff') }
  )
  if (-not $Apply -and -not $Remove) {
    return [pscustomobject]@{
      mode = 'dry-run'; program = $executable; tag = $Tag
      rules = $specs; rollback = '-Remove with the same Program and Tag'
      scope = 'program only; inherited child executables require separate isolation'
    }
  }
  if (-not (Test-CaptureAdministrator)) { throw 'Administrator required; no rules changed.' }
  if ($Apply) {
    $profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore -ErrorAction Stop)
    if ($profiles.Count -ne 3 -or @($profiles | Where-Object { [string]$_.Enabled -ne 'True' }).Count) {
      throw 'Active firewall profiles must all be enabled; no rules changed.'
    }
  }
  $existing = @{}
  foreach ($spec in $specs) {
    $rules = @(Get-NetFirewallRule -Name $spec.Name -ErrorAction SilentlyContinue)
    if ($rules.Count -gt 1) { throw "REFUSE duplicate rule: $($spec.Name)" }
    if ($rules.Count -eq 1) {
      Assert-CaptureRule $rules[0] $spec.Name $executable $spec.Addresses
      $existing[$spec.Name] = $rules[0]
    }
  }
  if ($Remove) {
    foreach ($spec in $specs) {
      if ($existing.ContainsKey($spec.Name)) {
        Remove-NetFirewallRule -Name $spec.Name -ErrorAction Stop
      }
    }
    foreach ($spec in $specs) {
      if (@(Get-NetFirewallRule -Name $spec.Name -ErrorAction SilentlyContinue).Count) {
        throw "Isolation removal incomplete: $($spec.Name)"
      }
    }
    return [pscustomobject]@{ mode = 'removed'; tag = $Tag; remaining = 0 }
  }
  $created = [Collections.Generic.List[string]]::new()
  try {
    foreach ($spec in $specs) {
      if (-not $existing.ContainsKey($spec.Name)) {
        New-NetFirewallRule -Name $spec.Name -DisplayName $spec.Name `
          -Group 'CPA-CLIENT-CAPTURE-ISOLATION-v1' -Direction Outbound `
          -Action Block -Program $executable -RemoteAddress $spec.Addresses `
          -Profile Any -Enabled True -ErrorAction Stop | Out-Null
        $created.Add($spec.Name)
      }
    }
    foreach ($spec in $specs) {
      $rules = @(Get-NetFirewallRule -Name $spec.Name -PolicyStore ActiveStore -ErrorAction Stop)
      if ($rules.Count -ne 1) { throw "Isolation readback incomplete: $($spec.Name)" }
      Assert-CaptureRule $rules[0] $spec.Name $executable $spec.Addresses
    }
    return [pscustomobject]@{
      mode = 'applied'; tag = $Tag; rule_count = $specs.Count; created = $created.Count
      scope = 'program only; no packet-level egress claim'
    }
  } catch {
    foreach ($name in $created) { Remove-NetFirewallRule -Name $name -ErrorAction Stop }
    throw
  }
}

Invoke-CaptureIsolation -Program $Program -Tag $Tag -Apply:$Apply -Remove:$Remove |
  ConvertTo-Json -Depth 6 -EscapeHandling EscapeNonAscii
