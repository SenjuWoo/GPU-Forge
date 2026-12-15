[CmdletBinding()]
param(
  [switch]$Full,      # everything this PC can use: -Skills, plus -Torch and -Unlock where they apply and are missing
  [switch]$Skills,    # copy the agent skill into the agent homes that exist
  [switch]$Torch,     # private CUDA PyTorch environment for bench/tune (about 2.7 GB download)
  [switch]$Unlock,    # pinned Zig + upstream source + rebuilt, hash-checked EFI (no boot changes)
  [switch]$Yes,       # do not ask before the PyTorch download
  [switch]$SkipTests,
  [switch]$NoStateMove,   # keep .gpuforge\ in the previously installed folder instead of moving it here
  [switch]$DryRun
)
# Installs GPU-Forge for the current user: .venv + editable install and one launcher on the user PATH.
# Optional parts are added by switch, or all at once with -Full (what START-HERE.bat runs).
# A second run converges; Uninstall.ps1 removes only what this adds.
# .gpuforge\ (results, PyTorch environment, upstream checkout, backups, logs) is never removed. When this
# folder replaces an earlier install (a new release extracted next to the old one), the old .gpuforge\ moves
# here, so the card's failure memory, presets and the PyTorch environment carry over.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
# GPUFORGE_INSTALL_STATE moves the launcher folder (used to test an install without touching a real one)
if ($env:GPUFORGE_INSTALL_STATE) { $state = $env:GPUFORGE_INSTALL_STATE } else { $state = Join-Path $env:LOCALAPPDATA 'GPUForge' }
# Test-only switches: GPUFORGE_INSTALL_NO_VENV=1 skips Python, the venv, pip and the gpuforge calls;
# GPUFORGE_INSTALL_NO_PATH=1 leaves the user PATH alone.
$noVenv = $env:GPUFORGE_INSTALL_NO_VENV -eq '1'
$noPath = $env:GPUFORGE_INSTALL_NO_PATH -eq '1'
$binDir = Join-Path $state 'bin'
$launcher = Join-Path $binDir 'gpuforge.cmd'
$installJson = Join-Path $state 'install.json'
$skillSrc = Join-Path $root 'skills\gpu-forge'
$skillTargets = @(
  (Join-Path $env:USERPROFILE '.claude\skills'),
  (Join-Path $env:USERPROFILE '.agents\skills')
) | Where-Object { Test-Path -LiteralPath $_ }
if ($Full) { $Skills = $true }
. (Join-Path $root 'tools\packaged-guard.ps1')

function Get-NormalPath([string]$Path) { return [IO.Path]::GetFullPath($Path).TrimEnd('\') }

function Test-HasFiles([string]$Dir) {
  if (-not (Test-Path -LiteralPath $Dir)) { return $false }
  # A folder that cannot be read counts as holding files: it is never treated as empty and removed.
  try { return [bool](Get-ChildItem -LiteralPath $Dir -Recurse -File -Force -ErrorAction Stop | Select-Object -First 1) }
  catch { return $true }
}

function Get-StatePlan {
  # What to do with the previous install's .gpuforge\: none | move | both | optout.
  param($Previous)
  $plan = @{ action = 'none'; previous = $null; from = $null; to = (Join-Path $root '.gpuforge') }
  if (-not $Previous -or -not $Previous.root) { return $plan }
  $plan.previous = [string]$Previous.root
  if ((Get-NormalPath $plan.previous) -ieq (Get-NormalPath $root)) { return $plan }
  $plan.from = Join-Path $plan.previous '.gpuforge'
  if (-not (Test-HasFiles $plan.from)) { return $plan }
  if (Test-HasFiles $plan.to) { $plan.action = 'both' }
  elseif ($NoStateMove) { $plan.action = 'optout' }
  else { $plan.action = 'move' }
  return $plan
}

function Move-StateFolder([string]$From, [string]$To) {
  if (Test-Path -LiteralPath $To) { Remove-Item -LiteralPath $To -Recurse -Force }   # holds no files (checked)
  if ([IO.Path]::GetPathRoot((Get-NormalPath $From)) -ieq [IO.Path]::GetPathRoot((Get-NormalPath $To))) {
    Move-Item -LiteralPath $From -Destination $To
    return
  }
  # Move-Item cannot move a folder to another volume.
  & robocopy.exe $From $To /E /MOVE /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
  $rc = $LASTEXITCODE
  if ($rc -ge 8) { throw "robocopy exit $rc" }
  if ((Test-Path -LiteralPath $From) -and -not (Test-HasFiles $From)) { Remove-Item -LiteralPath $From -Recurse -Force }
}

function Remove-OldSkillBackups([string]$BackupRoot, [string]$Agent) {
  # Keeps the newest backup of this agent home; stamps sort by name.
  $pattern = '^' + [regex]::Escape($Agent) + '-\d{8}-\d{6}$'
  Get-ChildItem -LiteralPath $BackupRoot -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match $pattern } | Sort-Object Name -Descending | Select-Object -Skip 1 |
    ForEach-Object {
      Remove-Item -LiteralPath $_.FullName -Recurse -Force
      Write-Host "older skill backup removed: $($_.FullName)"
    }
}

$previous = $null
if (Test-Path -LiteralPath $installJson) {
  try { $previous = Get-Content -LiteralPath $installJson -Raw | ConvertFrom-Json }
  catch { Write-Host "previous install.json is unreadable ($($_.Exception.Message)); treating this as a first install" }
}

Write-Host '== GPU-Forge install =='
Write-Host "root: $root"
$stateMode = Initialize-RealStateDir -State $state -DryRun:$DryRun   # before the first write, dry run included
$plan = Get-StatePlan $previous
if ($DryRun) {
  Write-Host 'Dry run: nothing will be changed.'
  Write-Host "  venv:     $root\.venv (pip install -e this folder)"
  Write-Host "  launcher: $launcher (added once to the user PATH)"
  switch ($plan.action) {
    'move'   { Write-Host "  state:    would move $($plan.from) to $($plan.to)" }
    'both'   { Write-Host "  state:    $($plan.from) and $($plan.to) both hold files; nothing would move" }
    'optout' { Write-Host "  state:    -NoStateMove: $($plan.from) would stay where it is" }
  }
  if ($Skills) { foreach ($t in $skillTargets) { Write-Host "  agent skill: $t\gpu-forge" } }
  if ($Full) { Write-Host '  optional: CUDA PyTorch if no Python with it is found (asks first, about 2.7 GB); verified unlock build on a supported RTX 40 card (about 100 MB)' }
  if ($Torch) { Write-Host "  PyTorch:  $root\.gpuforge\torch (about 2.7 GB download)" }
  if ($Unlock) { Write-Host "  unlock:   pinned Zig + upstream source + rebuilt EFI under $root\.gpuforge (no boot changes)" }
  exit 0
}
if ($stateMode -eq 'real') { Write-Host "packaged shell detected: $state is outside the app container (checked with a write)" }

$problems = @()
if ($noVenv) {
  Write-Host 'test mode: Python, venv, pip and the gpuforge checks are skipped (GPUFORGE_INSTALL_NO_VENV=1)'
} else {
  $py = Get-Command python -ErrorAction SilentlyContinue
  if (-not $py) { throw 'Python 3.10+ was not found on PATH. Install it from python.org (tick "Add python.exe to PATH") and run this again.' }
  & $py.Source -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
  if ($LASTEXITCODE -ne 0) { throw 'Python 3.10 or newer is required.' }
}

# Before anything runs gpuforge in this folder: it creates an empty .gpuforge\ on first use.
$stateMoved = $false
switch ($plan.action) {
  'move' {
    try {
      Move-StateFolder $plan.from $plan.to
      $stateMoved = $true
      Write-Host "state moved from the previous install: $($plan.from) -> $($plan.to)"
    } catch {
      $problems += "state: could not move $($plan.from) here ($($_.Exception.Message)). Fix: close programs using it and run Install.ps1 again, or move it by hand."
    }
  }
  'both'   { Write-Host "state: the previous install's $($plan.from) also holds results; it was left there (compare and keep one)" }
  'optout' { Write-Host "state: -NoStateMove: $($plan.from) stays with the previous install" }
}

$venv = Join-Path $root '.venv'
$vpy = Join-Path $venv 'Scripts\python.exe'
if (-not $noVenv) {
  if (-not (Test-Path -LiteralPath $vpy)) {
    # The venv comes from the base interpreter: a python on PATH can itself be another tool's venv.
    # (Windows PowerShell 5.1 drops inner double quotes from native arguments: single quotes inside.)
    $basePy = $py.Source
    $probe = & $py.Source -c "import sys; print(getattr(sys, '_base_executable', sys.executable))"
    if ($LASTEXITCODE -eq 0 -and $probe) {
      $probe = ([string]($probe | Select-Object -Last 1)).Trim()
      if ($probe -and (Test-Path -LiteralPath $probe)) { $basePy = $probe }
    }
    & $basePy -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "venv creation failed ($LASTEXITCODE)" }
  }
  & $vpy -m pip install --disable-pip-version-check --quiet -e $root
  if ($LASTEXITCODE -ne 0) { throw "pip install failed ($LASTEXITCODE)" }

  $tests = Join-Path $root 'tests\run_tests.py'
  if (-not $SkipTests -and (Test-Path -LiteralPath $tests)) {   # the release archive ships without the test suite
    & $vpy $tests
    if ($LASTEXITCODE -ne 0) { throw "tests failed ($LASTEXITCODE)" }
  }
}

# Launcher so 'gpuforge' works from any folder; it names this folder's venv and forge root.
New-Item -ItemType Directory -Force -Path $binDir | Out-Null
$lines = @(
  '@echo off',
  'setlocal EnableExtensions DisableDelayedExpansion',
  ('if not exist "{0}" (' -f $vpy),
  '  echo GPU-Forge is no longer in the folder this launcher points to. 1>&2',
  '  echo Run Install.ps1 from its current folder to repair the launcher. 1>&2',
  '  exit /b 3',
  ')',
  ('set "GPUFORGE_ROOT={0}"' -f $root),
  ('"{0}" -m gpuforge %*' -f $vpy),
  'exit /b %ERRORLEVEL%'
)
[IO.File]::WriteAllText($launcher, (($lines -join "`r`n") + "`r`n"), (New-Object Text.UTF8Encoding($false)))
if (-not $noPath) {
  # HKCU\Environment writes from a packaged shell are real (checked through a WMI-started reg query).
  $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
  if (-not $userPath) { $userPath = '' }
  if (($userPath -split ';') -notcontains $binDir) {
    [Environment]::SetEnvironmentVariable('Path', ($userPath.TrimEnd(';') + ';' + $binDir), 'User')
    Write-Host "added $binDir to the user PATH; open a new terminal to use 'gpuforge'"
  }
}
$version = $null
$versionFile = Join-Path $root 'VERSION'
if (Test-Path -LiteralPath $versionFile) { $version = (Get-Content -LiteralPath $versionFile -Raw).Trim() }
$manifest = [ordered]@{ root = $root; version = $version; launcher = $launcher; bin = $binDir; skills = @();
  previous_root = $plan.previous; state_moved = $stateMoved }

if ($Skills) {
  foreach ($t in $skillTargets) {
    $dest = Join-Path $t 'gpu-forge'
    if (Test-Path -LiteralPath $dest) {
      $agent = Split-Path $t -Parent | Split-Path -Leaf
      $backupRoot = Join-Path $state 'skill-backup'
      $backup = Join-Path $backupRoot ($agent + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
      New-Item -ItemType Directory -Force -Path $backup | Out-Null
      Copy-Item -Recurse -Force -LiteralPath $dest -Destination $backup
      Remove-Item -Recurse -Force -LiteralPath $dest
      Remove-OldSkillBackups $backupRoot $agent
    }
    Copy-Item -Recurse -LiteralPath $skillSrc -Destination $dest
    $manifest.skills += $dest
    Write-Host "agent skill installed: $dest"
  }
}
$manifest | ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath $installJson

if ($noVenv) {
  foreach ($p in $problems) { Write-Host "  [problem] $p" }
  if ($problems.Count) { exit 2 }
  exit 0
}

$env:GPUFORGE_ROOT = $root
& $vpy -m gpuforge version | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'gpuforge did not start after install' }

# Optional parts. A part that fails is reported and does not undo the install.
function Get-ForgeJson {
  param([string[]]$Arguments)
  $raw = & $vpy -m gpuforge @Arguments
  return (($raw | Out-String) | ConvertFrom-Json)
}
if ($Full -or $Torch -or $Unlock) {
  $st = Get-ForgeJson @('setup')
  $fTorch = $st.data.features | Where-Object { $_.feature -eq 'torch' }
  $fUnlock = $st.data.features | Where-Object { $_.feature -eq 'unlock' }
  $doTorch = $Torch -or ($Full -and -not $fTorch.ready)
  if ($Full -and $fTorch.ready) { Write-Host "PyTorch: using $($fTorch.detail)" }
  if ($doTorch -and -not $Yes) {
    $answer = Read-Host 'Benchmarks and tuning need PyTorch with CUDA. Download it now (about 2.7 GB)? [Y/n]'
    if ($answer -match '^\s*[nN]') { $doTorch = $false; Write-Host "skipped; later: gpuforge setup --torch" }
  }
  if ($doTorch) {
    Write-Host '-- PyTorch with CUDA (this takes a while) --'
    $r = Get-ForgeJson @('setup', '--torch')
    if ($r.ok) { Write-Host "PyTorch ready: $($r.data.done.torch.python)" }
    else { $problems += "PyTorch: $($r.errors[0].message). Fix: $($r.errors[0].fix)" }
  }
  $doUnlock = $Unlock -or ($Full -and $fUnlock.applicable -and -not $fUnlock.ready)
  if ($Full -and -not $fUnlock.applicable) { Write-Host "tensor unlock: not prepared ($($fUnlock.detail))" }
  if ($doUnlock) {
    Write-Host '-- verified unlock build (nothing is changed on the PC) --'
    $r = Get-ForgeJson @('setup', '--unlock')
    if ($r.ok) { Write-Host "unlock build reproduced: $($r.data.done.unlock.efi_sha256)" }
    else { $problems += "unlock build: $($r.errors[0].message). Fix: $($r.errors[0].fix)" }
  }
}

Write-Host ''
Write-Host '== health =='
$doc = Get-ForgeJson @('doctor')
foreach ($c in $doc.data.checks) {
  if ($c.status -eq 'warn' -or $c.status -eq 'fail') {
    Write-Host ("  [{0}] {1}: {2}" -f $c.status, $c.name, $c.detail)
    if ($c.fix) { Write-Host ("         -> {0}" -f $c.fix) }
  }
}
foreach ($p in $problems) { Write-Host "  [problem] $p" }
Write-Host ''
Write-Host 'Done. Open a new terminal, then: gpuforge doctor    gpuforge plan "<what you want>"'
if ($problems.Count) { exit 2 }
exit 0
