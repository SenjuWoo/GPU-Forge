[CmdletBinding()]
param(
  [switch]$Full,      # everything this PC can use: -Skills, plus -Torch and -Unlock where they apply and are missing
  [switch]$Skills,    # copy the agent skill into the agent homes that exist
  [switch]$Torch,     # private CUDA PyTorch environment for bench/tune (about 2.7 GB download)
  [switch]$Unlock,    # pinned Zig + upstream source + rebuilt, hash-checked EFI (no boot changes)
  [switch]$Yes,       # do not ask before the PyTorch download
  [switch]$SkipTests,
  [switch]$DryRun
)
# Installs GPU-Forge for the current user: .venv + editable install and one launcher on the user PATH.
# Optional parts are added by switch, or all at once with -Full (what START-HERE.bat runs).
# A second run converges; Uninstall.ps1 removes only what this adds.
# .gpuforge\ (results, PyTorch environment, upstream checkout, backups, logs) is never removed.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
# GPUFORGE_INSTALL_STATE moves the launcher folder (used to test an install without touching a real one)
if ($env:GPUFORGE_INSTALL_STATE) { $state = $env:GPUFORGE_INSTALL_STATE } else { $state = Join-Path $env:LOCALAPPDATA 'GPUForge' }
$binDir = Join-Path $state 'bin'
$launcher = Join-Path $binDir 'gpuforge.cmd'
$skillSrc = Join-Path $root 'skills\gpu-forge'
$skillTargets = @(
  (Join-Path $env:USERPROFILE '.claude\skills'),
  (Join-Path $env:USERPROFILE '.agents\skills')
) | Where-Object { Test-Path $_ }
if ($Full) { $Skills = $true }
. (Join-Path $root 'tools\packaged-guard.ps1')
Assert-NotPackaged -State $state   # before the first write, dry run included

Write-Host '== GPU-Forge install =='
Write-Host "root: $root"
if ($DryRun) {
  Write-Host 'Dry run: nothing will be changed.'
  Write-Host "  venv:     $root\.venv (pip install -e this folder)"
  Write-Host "  launcher: $launcher (added once to the user PATH)"
  if ($Skills) { foreach ($t in $skillTargets) { Write-Host "  agent skill: $t\gpu-forge" } }
  if ($Full) { Write-Host '  optional: CUDA PyTorch if no Python with it is found (asks first, about 2.7 GB); verified unlock build on a supported RTX 40 card (about 100 MB)' }
  if ($Torch) { Write-Host "  PyTorch:  $root\.gpuforge\torch (about 2.7 GB download)" }
  if ($Unlock) { Write-Host "  unlock:   pinned Zig + upstream source + rebuilt EFI under $root\.gpuforge (no boot changes)" }
  return
}

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { throw 'Python 3.10+ was not found on PATH. Install it from python.org (tick "Add python.exe to PATH") and run this again.' }
& $py.Source -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if ($LASTEXITCODE -ne 0) { throw 'Python 3.10 or newer is required.' }

$venv = Join-Path $root '.venv'
$vpy = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $vpy)) {
  & $py.Source -m venv $venv
  if ($LASTEXITCODE -ne 0) { throw "venv creation failed ($LASTEXITCODE)" }
}
& $vpy -m pip install --disable-pip-version-check --quiet -e $root
if ($LASTEXITCODE -ne 0) { throw "pip install failed ($LASTEXITCODE)" }

$tests = Join-Path $root 'tests\run_tests.py'
if (-not $SkipTests -and (Test-Path $tests)) {   # the release archive ships without the test suite
  & $vpy $tests
  if ($LASTEXITCODE -ne 0) { throw "tests failed ($LASTEXITCODE)" }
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
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (-not $userPath) { $userPath = '' }
if (($userPath -split ';') -notcontains $binDir) {
  [Environment]::SetEnvironmentVariable('Path', ($userPath.TrimEnd(';') + ';' + $binDir), 'User')
  Write-Host "added $binDir to the user PATH; open a new terminal to use 'gpuforge'"
}
$manifest = @{ root = $root; launcher = $launcher; bin = $binDir; skills = @() }

if ($Skills) {
  foreach ($t in $skillTargets) {
    $dest = Join-Path $t 'gpu-forge'
    if (Test-Path $dest) {
      $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
      $backup = Join-Path $state ("skill-backup\" + (Split-Path $t -Parent | Split-Path -Leaf) + "-$stamp")
      New-Item -ItemType Directory -Force -Path $backup | Out-Null
      Copy-Item -Recurse -Force $dest $backup
      Remove-Item -Recurse -Force $dest
    }
    Copy-Item -Recurse $skillSrc $dest
    $manifest.skills += $dest
    Write-Host "agent skill installed: $dest"
  }
}
$manifest | ConvertTo-Json | Set-Content -Encoding utf8 (Join-Path $state 'install.json')

$env:GPUFORGE_ROOT = $root
& $vpy -m gpuforge version | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'gpuforge did not start after install' }

# Optional parts. A part that fails is reported and does not undo the install.
function Get-ForgeJson {
  param([string[]]$Arguments)
  $raw = & $vpy -m gpuforge @Arguments
  return (($raw | Out-String) | ConvertFrom-Json)
}
$problems = @()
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
