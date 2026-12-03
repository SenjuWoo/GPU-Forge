[CmdletBinding()]
param(
  [switch]$KeepTask   # leave the 'GPU-Forge preset' logon task in place
)
# Removes what Install.ps1 added: the launcher, its user PATH entry, the agent skill copies it recorded and,
# unless -KeepTask, the logon task 'gpuforge persist install' armed (one UAC prompt).
# Keeps .venv and .gpuforge\ (results, PyTorch environment, upstream checkout, backups, logs): delete the
# folder to remove those. It does not touch an installed
# unlock boot entry: remove that first with 'gpuforge unlock uninstall --confirm' (elevated).
# Exit 0 done, 1 refused or the launcher survived, 2 done except the logon task.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
if ($env:GPUFORGE_INSTALL_STATE) { $state = $env:GPUFORGE_INSTALL_STATE } else { $state = Join-Path $env:LOCALAPPDATA 'GPUForge' }
$noPath = $env:GPUFORGE_INSTALL_NO_PATH -eq '1'   # test-only: leave the user PATH alone
# GPUFORGE_TASK_NAME overrides the task looked for (tests point it at a name that does not exist).
if ($env:GPUFORGE_TASK_NAME) { $taskName = $env:GPUFORGE_TASK_NAME } else { $taskName = 'GPU-Forge preset' }
$binDir = Join-Path $state 'bin'
$launcher = Join-Path $binDir 'gpuforge.cmd'
$installJson = Join-Path $state 'install.json'
. (Join-Path $root 'tools\packaged-guard.ps1')
$stateMode = Initialize-RealStateDir -State $state -NoCreate

function Test-TaskPresent([string]$Name) {
  # schtasks writes to stderr when the task is missing; with 'Stop' that stderr would throw in PowerShell 5.1.
  $old = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    & schtasks.exe /Query /TN $Name *> $null
    return ($LASTEXITCODE -eq 0)
  } finally { $ErrorActionPreference = $old }
}

$taskLeft = $false
if (-not $KeepTask -and (Test-TaskPresent $taskName)) {
  Write-Host "the logon task '$taskName' re-applies a preset; removing it needs administrator rights, one UAC prompt is coming"
  $removed = $false
  if (Test-Path -LiteralPath $launcher) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
      $raw = & $launcher persist remove --elevate 2>$null
      $doc = ($raw | Out-String) | ConvertFrom-Json
      $removed = [bool]$doc.ok
    } catch { $removed = $false } finally { $ErrorActionPreference = $old }
  }
  if ($removed) { Write-Host 'logon task removed' }
  else {
    Write-Host "the logon task is still there; remove it from an elevated terminal: schtasks /Delete /TN `"$taskName`" /F"
    $taskLeft = $true
  }
}

if (-not $noPath) {
  $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
  if ($userPath -and (($userPath -split ';') -contains $binDir)) {
    $parts = $userPath -split ';' | Where-Object { $_ -and ($_ -ne $binDir) }
    [Environment]::SetEnvironmentVariable('Path', ($parts -join ';'), 'User')
    Write-Host 'PATH entry removed'
  }
}
if (Test-Path -LiteralPath $binDir) { Remove-Item -LiteralPath $binDir -Recurse -Force }
Write-Host 'launcher removed'

$keptRoot = $root
if (Test-Path -LiteralPath $installJson) {
  $m = Get-Content -LiteralPath $installJson -Raw | ConvertFrom-Json
  if ($m.root) { $keptRoot = $m.root }
  foreach ($s in @($m.skills)) {
    if ($s -and (Test-Path -LiteralPath (Join-Path $s 'SKILL.md')) -and ((Get-Content -LiteralPath (Join-Path $s 'SKILL.md') -Raw) -match 'name: gpu-forge')) {
      Remove-Item -LiteralPath $s -Recurse -Force
      Write-Host "agent skill removed: $s"
    }
  }
  Remove-Item -LiteralPath $installJson -Force
}

if ($stateMode -eq 'redirected' -and (Test-Path -LiteralPath $state)) {
  # Deleting inside a real folder works from a packaged shell; confirm it from outside the container.
  $still = Test-RealPath -Path $launcher -MarkerDir $state
  if ($still -eq $true) {
    Write-Host "the launcher still exists outside this desktop app's container: $launcher. Delete it from a terminal the app did not start."
    exit 1
  }
  if ($still -eq $false) { Write-Host 'checked from outside the app container: the launcher is gone' }
  else { Write-Host 'note: could not check from outside the app container (WMI) that the launcher is gone' }
}
Write-Host "kept: $keptRoot\.venv, $keptRoot\.gpuforge"
if ($taskLeft) { exit 2 }
exit 0
