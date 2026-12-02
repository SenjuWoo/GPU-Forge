# Refuses to run an installer from a packaged (MSIX) process. Windows silently redirects such a process's
# writes under %LOCALAPPDATA% into %LOCALAPPDATA%\Packages\<package>\LocalCache\Local\, and only processes
# inside that package see the merged result. A launcher installed that way looks fine to the app that
# started the install and does not exist for every other terminal. Shells started by the Claude desktop
# app's agent run inside its package; its Terminal panel and Start-menu terminals do not.
# Dot-source it, then call Assert-NotPackaged before the first write.

function Test-PackagedProcess {
  param([string]$State)
  $why = @()
  if ($State -and ($State -match '\\Packages\\[^\\]+\\LocalCache(\\|$)')) {
    $why += "install folder is inside a package cache: $State"
  }
  try {
    if (-not ('GpuForgePkg' -as [type])) {
      Add-Type -Namespace '' -Name 'GpuForgePkg' -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll")]
public static extern int GetCurrentPackageFullName(ref uint length, System.IntPtr name);
'@
    }
    [uint32]$len = 0
    if ([GpuForgePkg]::GetCurrentPackageFullName([ref]$len, [IntPtr]::Zero) -ne 15700) {   # 15700 = APPMODEL_ERROR_NO_PACKAGE
      $why += 'this process runs with a package identity'
    }
  } catch { }
  # A child of a packaged app can lose the identity and keep the redirection, so test the write itself.
  $la = $env:LOCALAPPDATA
  if ($la -and (Test-Path -LiteralPath $la)) {
    $name = 'gpuforge-probe-' + [guid]::NewGuid().ToString('N') + '.tmp'
    $probe = Join-Path $la $name
    try {
      [IO.File]::WriteAllText($probe, 'x')
      $hit = Get-ChildItem -LiteralPath (Join-Path $la 'Packages') -Directory -ErrorAction SilentlyContinue |
        Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName "LocalCache\Local\$name") } | Select-Object -First 1
      if ($hit) { $why += "writes to %LOCALAPPDATA% land in $($hit.FullName)\LocalCache\Local" }
    } catch { } finally {
      Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
    }
  }
  return ,$why
}

function Assert-NotPackaged {
  param([string]$State)
  $why = Test-PackagedProcess -State $State
  if ($why.Count) {
    Write-Host 'GPU-Forge: run this installer from a terminal the Claude desktop app did not start (its Terminal panel or a Start-menu terminal). Nothing was changed.'
    foreach ($w in $why) { Write-Host "  reason: $w" }
    exit 1
  }
}
