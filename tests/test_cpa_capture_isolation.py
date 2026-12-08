"""Run the PowerShell isolation entrypoint with an in-memory firewall adapter."""

from __future__ import annotations

import ipaddress
import json
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts/cpa_client_capture_isolation.ps1"
)
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PWSH is None, reason="PowerShell 7 required")


def run_mock(tmp_path: Path, action: str) -> dict:
    exe = tmp_path / "client.exe"
    exe.write_bytes(b"isolated fixture")
    harness = tmp_path / "harness.ps1"
    harness.write_text(
        r"""
param($Source, $Executable)
$ErrorActionPreference = 'Stop'
$global:rules = @{}
$global:newCalls = 0
$global:removeCalls = 0
$global:failCreate = 0
$global:corruptReadback = $false
function Get-NetFirewallProfile {
  param($PolicyStore,$ErrorAction)
  foreach ($name in @('Domain','Private','Public')) { [pscustomobject]@{Name=$name; Enabled='True'} }
}
function Get-NetFirewallRule {
  param($Name, $ErrorAction, $PolicyStore)
  if ($global:rules.ContainsKey($Name)) { return $global:rules[$Name] }
}
function New-NetFirewallRule {
  param($Name,$DisplayName,$Group,$Direction,$Action,$Program,$RemoteAddress,$Profile,$Enabled,$ErrorAction)
  $global:newCalls++
  if ($global:failCreate -eq $global:newCalls) { throw 'injected create failure' }
  $value = [pscustomobject]@{
    Name=$Name; Group=$Group; Direction=$Direction; Action=$Action
    Program=$Program; RemoteAddress=$RemoteAddress; Profile=$Profile; Enabled=$Enabled
  }
  $global:rules[$Name] = $value
  return $value
}
function Remove-NetFirewallRule {
  param($Name,$ErrorAction)
  $global:removeCalls++
  $global:rules.Remove($Name)
}
function Get-NetFirewallApplicationFilter {
  param([Parameter(ValueFromPipeline=$true)]$InputObject)
  process {
    [pscustomobject]@{Program=$(if ($global:corruptReadback) {'wrong.exe'} else {$InputObject.Program})}
  }
}
function Get-NetFirewallAddressFilter {
  param([Parameter(ValueFromPipeline=$true)]$InputObject)
  process { [pscustomobject]@{RemoteAddress=$InputObject.RemoteAddress} }
}
$null = . $Source -Program $Executable -Tag fixture
function Test-CaptureAdministrator { return $true }
"""
        + action,
        encoding="utf-8",
    )
    result = subprocess.run(
        [str(PWSH), "-NoProfile", "-File", str(harness), str(SCRIPT), str(exe)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    parsed = json.loads(result.stdout)
    assert isinstance(parsed, dict)
    return parsed


def test_preview_never_touches_firewall_and_ranges_exclude_loopback(
    tmp_path: Path,
) -> None:
    result = run_mock(
        tmp_path,
        r"""
$plan = Invoke-CaptureIsolation -Program $Executable -Tag fixture
@{plan=$plan; created=$global:newCalls; removed=$global:removeCalls} | ConvertTo-Json -Depth 8
""",
    )
    assert result["created"] == result["removed"] == 0
    assert result["plan"]["mode"] == "dry-run"
    ranges = [
        tuple(map(ipaddress.ip_address, value.split("-")))
        for spec in result["plan"]["rules"]
        for value in spec["Addresses"]
    ]

    def blocked(address: str) -> bool:
        ip = ipaddress.ip_address(address)
        return any(
            start.version == ip.version and int(start) <= int(ip) <= int(end)
            for start, end in ranges
        )

    for address in ("127.0.0.1", "127.255.255.255", "::1"):
        assert not blocked(address)
    for address in (
        "0.0.0.1",
        "126.255.255.255",
        "128.0.0.0",
        "255.255.255.255",
        "::2",
        "2001:db8::1",
        "::ffff:8.8.8.8",
    ):
        assert blocked(address)


def test_apply_is_idempotent_and_remove_only_owns_exact_names(tmp_path: Path) -> None:
    result = run_mock(
        tmp_path,
        r"""
$one = Invoke-CaptureIsolation -Program $Executable -Tag fixture -Apply
$two = Invoke-CaptureIsolation -Program $Executable -Tag fixture -Apply
$global:rules['CPA-CAPTURE-fixture-other'] = [pscustomobject]@{Name='unrelated'}
$removed = Invoke-CaptureIsolation -Program $Executable -Tag fixture -Remove
@{one=$one; two=$two; removed=$removed; names=@($global:rules.Keys); creates=$global:newCalls} | ConvertTo-Json -Depth 6
""",
    )
    assert result["one"]["created"] == 2
    assert result["two"]["created"] == 0
    assert result["creates"] == 2
    assert result["removed"]["remaining"] == 0
    assert result["names"] == ["CPA-CAPTURE-fixture-other"]


@pytest.mark.parametrize(
    "failure", ["$global:failCreate=2", "$global:corruptReadback=$true"]
)
def test_partial_creation_or_readback_failure_removes_created_rules(
    tmp_path: Path, failure: str
) -> None:
    result = run_mock(
        tmp_path,
        failure
        + r"""
$failed = $false
try { Invoke-CaptureIsolation -Program $Executable -Tag fixture -Apply | Out-Null }
catch { $failed = $true }
@{failed=$failed; remaining=$global:rules.Count; removes=$global:removeCalls} | ConvertTo-Json
""",
    )
    assert result["failed"]
    assert result["remaining"] == 0
    assert result["removes"] >= 1


def test_non_admin_fails_before_mutation(tmp_path: Path) -> None:
    result = run_mock(
        tmp_path,
        r"""
function Test-CaptureAdministrator { return $false }
$failed = $false
try { Invoke-CaptureIsolation -Program $Executable -Tag fixture -Apply | Out-Null }
catch { $failed = $true }
@{failed=$failed; created=$global:newCalls; removed=$global:removeCalls} | ConvertTo-Json
""",
    )
    assert result == {"failed": True, "created": 0, "removed": 0}


def test_foreign_rule_is_preserved_and_rejected(tmp_path: Path) -> None:
    result = run_mock(
        tmp_path,
        r"""
$global:rules['CPA-CAPTURE-fixture-V4'] = [pscustomobject]@{Name='CPA-CAPTURE-fixture-V4'; Group='operator'}
$failed = $false
try { Invoke-CaptureIsolation -Program $Executable -Tag fixture -Remove | Out-Null }
catch { $failed = $true }
@{failed=$failed; remaining=$global:rules.Count; removed=$global:removeCalls} | ConvertTo-Json
""",
    )
    assert result == {"failed": True, "remaining": 1, "removed": 0}


def test_disabled_firewall_fails_before_creation(tmp_path: Path) -> None:
    result = run_mock(
        tmp_path,
        r"""
function Get-NetFirewallProfile {
  param($PolicyStore,$ErrorAction)
  foreach ($name in @('Domain','Private','Public')) { [pscustomobject]@{Name=$name; Enabled='False'} }
}
$failed = $false
try { Invoke-CaptureIsolation -Program $Executable -Tag fixture -Apply | Out-Null }
catch { $failed = $true }
@{failed=$failed; created=$global:newCalls} | ConvertTo-Json
""",
    )
    assert result == {"failed": True, "created": 0}


def test_readback_accepts_equivalent_ipv6_spelling(tmp_path: Path) -> None:
    result = run_mock(
        tmp_path,
        r"""
$null = Invoke-CaptureIsolation -Program $Executable -Tag fixture -Apply
$global:rules['CPA-CAPTURE-fixture-V6'].RemoteAddress = @('0:0:0:0:0:0:0:2-FFFF:FFFF:FFFF:FFFF:FFFF:FFFF:FFFF:FFFF')
$result = Invoke-CaptureIsolation -Program $Executable -Tag fixture -Apply
$result | ConvertTo-Json
""",
    )
    assert result["created"] == 0
