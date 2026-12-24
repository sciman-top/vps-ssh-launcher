#requires -Version 7
# Generation file for the CPA fork chain: port -> rebuild -> upload-binary ->
# BuildImage -> SwapBwg -> (sync-image) -> SwapAliyun -> ArchiveProvenance.
#
# Each step records what it proved or produced under one JSON file per
# upstream tag, and the next step reads what it needs from there, so hashes and
# image ids stop travelling between invocations by hand (the first real run,
# 2026-12-16, threaded about twelve such values through eight invocations by
# copying them out of logs). The file is a convenience input and nothing more:
#
#   - an explicit parameter keeps working and wins over the file;
#   - an explicit value that contradicts the file is refused, never merged;
#   - a value taken from the file is checked with the same pattern as the
#     parameter it fills (ValidatePattern only sees bound arguments);
#   - the file only ever gains values after a step's -Apply succeeded, and
#     port starts a generation over, so a re-port cannot leave a later step
#     reading the previous overlay's binary or image;
#   - no step starts another step: the chain stays one invocation per step,
#     each with its own dry-run and apply, and the second host is never
#     reached without a separate operator decision.
#
# The file lives under outputs/ (gitignored scratch), never in the repository.
# cpa_fork_transfer.py carries the same rules in Python.

function Get-CpaGenerationPath {
  param(
    [Parameter(Mandatory = $true)][string]$RepoRoot,
    [string]$Explicit = '',
    [string]$UpstreamTag = ''
  )
  if ([string]::IsNullOrWhiteSpace($Explicit)) {
    if ($UpstreamTag -cnotmatch '^v[0-9]+\.[0-9]+\.[0-9]+$') {
      throw 'REFUSE -GenerationFile is required when -UpstreamTag is not a v<X>.<Y>.<Z> tag.'
    }
    $Explicit = Join-Path $RepoRoot "outputs/cpa-generation-$UpstreamTag.json"
  }
  return [IO.Path]::GetFullPath($Explicit)
}

function Read-CpaGeneration {
  param([Parameter(Mandatory = $true)][string]$Path)
  if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return @{} }
  try {
    $data = [IO.File]::ReadAllText($Path) | ConvertFrom-Json -AsHashtable -ErrorAction Stop
  } catch {
    throw "REFUSE the generation file is not readable JSON: $Path"
  }
  if ($data -isnot [System.Collections.IDictionary]) {
    throw "REFUSE the generation file must hold one JSON object: $Path"
  }
  return $data
}

function Get-CpaGenerationField {
  # Dotted names walk nested sections (bwg_swap.old_image_id); a section
  # itself is never a value.
  param(
    [AllowNull()][System.Collections.IDictionary]$Generation,
    [Parameter(Mandatory = $true)][string]$Name
  )
  $node = $Generation
  foreach ($part in $Name.Split('.')) {
    if ($null -eq $node -or $node -isnot [System.Collections.IDictionary] -or -not $node.Contains($part)) {
      return $null
    }
    $node = $node[$part]
  }
  if ($null -eq $node -or $node -is [System.Collections.IDictionary]) { return $null }
  return [string]$node
}

function Resolve-CpaGenerationValue {
  # The explicit argument wins; a contradiction with the file is refused; a
  # file value must satisfy the parameter's own pattern; '' means "neither".
  param(
    [AllowNull()][System.Collections.IDictionary]$Generation,
    [Parameter(Mandatory = $true)][string]$Name,
    [string]$Explicit = '',
    [string]$Pattern = '',
    [string]$ParamName = ''
  )
  if ([string]::IsNullOrEmpty($ParamName)) { $ParamName = $Name }
  $fromFile = if ($null -ne $Generation) {
    Get-CpaGenerationField -Generation $Generation -Name $Name
  } else {
    $null
  }
  if (-not [string]::IsNullOrEmpty($Explicit)) {
    if ($null -ne $fromFile -and $fromFile -cne $Explicit) {
      throw "REFUSE -$ParamName '$Explicit' contradicts the generation file, which has $Name='$fromFile'."
    }
    return $Explicit
  }
  if ($null -eq $fromFile) { return '' }
  if ($Pattern -and $fromFile -cnotmatch $Pattern) {
    throw "REFUSE the generation file value for -$ParamName fails its parameter pattern: $Name='$fromFile'."
  }
  return $fromFile
}

function Get-CpaBoundValue {
  # The command-line value of a parameter, or '' when the caller omitted it.
  # A parameter's default is not the operator's statement: rebuild's -Overlays
  # defaults to the gemini-raw sentinel and rollout's to the production overlay
  # identity, and reading those as "explicit" would make every omitted value
  # contradict the generation file.
  param(
    [Parameter(Mandatory = $true)][System.Collections.IDictionary]$Bound,
    [Parameter(Mandatory = $true)][string]$Name
  )
  # ContainsKey, not Contains: $Bound is $PSBoundParameters in production, and
  # PowerShell cannot resolve the explicitly implemented IDictionary.Contains
  # on that type ("no overload of Contains takes 1 argument").
  if ($Bound.ContainsKey($Name)) { return [string]$Bound[$Name] }
  return ''
}

function Update-CpaGenerationValue {
  # Fills one script parameter from the generation file, in place: a value the
  # caller bound is kept (after the contradiction check), a value only the file
  # has replaces the parameter's default, and nothing replaces it with ''.
  # -Variable is [ref] to the parameter; ValidatePattern never sees this
  # assignment, so -Pattern re-applies the parameter's own pattern here.
  param(
    [AllowNull()][System.Collections.IDictionary]$Generation,
    [Parameter(Mandatory = $true)][string]$Name,
    [Parameter(Mandatory = $true)][ref]$Variable,
    [Parameter(Mandatory = $true)][string]$ParamName,
    [AllowNull()][System.Collections.IDictionary]$Bound,
    [string]$Pattern = ''
  )
  $explicit = ''
  if ($null -ne $Bound -and $Bound.ContainsKey($ParamName)) { $explicit = [string]$Variable.Value }
  $resolved = Resolve-CpaGenerationValue -Generation $Generation -Name $Name -Explicit $explicit -Pattern $Pattern -ParamName $ParamName
  if (-not [string]::IsNullOrEmpty($resolved)) { $Variable.Value = $resolved }
}

function ConvertTo-CpaBuildSnapshotFields {
  # Turns the five lines of the read-only post-build snapshot on the target
  # host into the fields BuildImage records: the built image's id and base
  # digest, and what the host runs right now (the old values a swap preflight
  # verifies against). Anything else is refused, so a truncated or interleaved
  # snapshot never becomes a swap input.
  param(
    # AllowEmptyString: a captured listing may carry empty lines between the
    # fields; they are trimmed and dropped below, never turned into fields.
    [Parameter(Mandatory = $true)][AllowEmptyCollection()][AllowEmptyString()][string[]]$Lines,
    [Parameter(Mandatory = $true)][string]$ImageRef,
    [Parameter(Mandatory = $true)][string]$Now,
    [ValidateSet('bwg', 'aliyun')]
    [string]$TargetProfile = 'bwg'
  )
  $lines = @($Lines | ForEach-Object { ([string]$_).Trim() } | Where-Object { $_ })
  $imageRefPattern = '^[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9._-]+$'
  $shaPattern = '^[0-9a-f]{64}$'
  $digestPattern = '^sha256:[0-9a-f]{64}$'
  if (
    $lines.Count -ne 5 -or
    $lines[0] -cnotmatch $digestPattern -or
    $lines[1] -cnotmatch $digestPattern -or
    $lines[2] -cnotmatch $imageRefPattern -or
    $lines[3] -cnotmatch $digestPattern -or
    $lines[4] -cnotmatch $shaPattern
  ) {
    throw "SNAPSHOT_UNEXPECTED the post-build snapshot on $TargetProfile must return <image id>, <base digest>, <running image ref>, <running image id>, <running binary sha256>; got $($lines.Count) line(s)."
  }
  if ($TargetProfile -eq 'aliyun') {
    return @{
      aliyun_build = @{
        image_ref = $ImageRef
        image_id = $lines[0]
        base_digest = $lines[1]
        built_at = $Now
      }
      aliyun_running = @{
        image_ref = $lines[2]
        image_id = $lines[3]
        binary_sha256 = $lines[4]
        captured_at = $Now
      }
    }
  }
  return @{
    image_ref = $ImageRef
    image_id = $lines[0]
    base_digest = $lines[1]
    bwg_running = @{
      image_ref = $lines[2]
      image_id = $lines[3]
      binary_sha256 = $lines[4]
      captured_at = $Now
    }
  }
}

function ConvertTo-CpaBackupDir {
  # The newest "<BackupsDir>/<stamp>-swap-to-<tag>" line of a backup listing,
  # or '' when there is none or the line is not such a path.
  param(
    [AllowEmptyCollection()][string[]]$Lines,
    [Parameter(Mandatory = $true)][string]$BackupsDir,
    [Parameter(Mandatory = $true)][string]$UpstreamTag
  )
  $last = @($Lines | ForEach-Object { ([string]$_).Trim() } | Where-Object { $_ }) | Select-Object -Last 1
  if (@($last).Count -eq 0) { return '' }
  $pattern = '^' + [regex]::Escape($BackupsDir) + '/[^/]+-swap-to-' + [regex]::Escape($UpstreamTag) + '$'
  if ([string]$last -cnotmatch $pattern) { return '' }
  return [string]$last
}

function Write-CpaGeneration {
  param(
    [Parameter(Mandatory = $true)][string]$Path,
    [Parameter(Mandatory = $true)][hashtable]$Fields,
    # port starts a generation: whatever an earlier run of the same tag
    # recorded is set aside as .previous instead of being merged.
    [switch]$Replace
  )
  $data = if ($Replace) {
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
      Copy-Item -LiteralPath $Path -Destination "$Path.previous" -Force
    }
    @{}
  } else {
    Read-CpaGeneration -Path $Path
  }
  foreach ($name in @($Fields.Keys)) { $data[$name] = $Fields[$name] }
  $data['schema'] = 1
  $data['updated_at'] = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
  $directory = Split-Path -Parent $Path
  if ($directory -and -not (Test-Path -LiteralPath $directory)) {
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
  }
  $temporary = "$Path.$PID.tmp"
  try {
    [IO.File]::WriteAllText(
      $temporary,
      ((ConvertTo-Json -InputObject $data -Depth 10) + "`n"),
      [Text.UTF8Encoding]::new($false)
    )
    Move-Item -LiteralPath $temporary -Destination $Path -Force
  } finally {
    if (Test-Path -LiteralPath $temporary) {
      Remove-Item -LiteralPath $temporary -Force -ErrorAction SilentlyContinue
    }
  }
}
