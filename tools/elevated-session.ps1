param(
  [string]$Out = '',
  # One string, steps separated by ';' (powershell -File cannot pass an array).
  [string]$Steps = 'oc status;tune --phases mem,core,uv --label sweep;unlock check;unlock install --mode partition --dry-run;events --hours 2'
)
# Runs several gpuforge commands in ONE elevated window (one UAC prompt) and saves each JSON result.
# Usage (normal shell): Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','<this file>'
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
if (-not $Out) { $Out = Join-Path $root ('.gpuforge\results\elevated-' + (Get-Date -Format 'yyyyMMdd-HHmmss')) }
New-Item -ItemType Directory -Force -Path $Out | Out-Null
$venv = Join-Path $root '.venv\Scripts\python.exe'
if (Test-Path $venv) { $py = $venv } else { $py = 'python'; $env:PYTHONPATH = (Join-Path $root 'src') }
$i = 0
foreach ($s in ($Steps -split ';' | ForEach-Object { $_.Trim() } | Where-Object { $_ })) {
  $i++
  $name = ('{0:D2}-' -f $i) + (($s -split ' ')[0..1] -join '-')
  Write-Host "== gpuforge $s"
  $argv = @('-m', 'gpuforge') + ($s -split ' ') + @('--pretty')
  & $py @argv | Out-File -Encoding utf8 (Join-Path $Out "$name.json")
  Write-Host "   exit $LASTEXITCODE -> $name.json"
}
Set-Content -Encoding utf8 (Join-Path $Out 'DONE.txt') (Get-Date -Format s)
Write-Host "All steps finished. Results: $Out"
Start-Sleep -Seconds 5
