# Makes the installers work from a packaged (MSIX) process. Windows silently redirects such a process's
# writes that create a NEW top-level folder under %LOCALAPPDATA% / %APPDATA% into
# %LOCALAPPDATA%\Packages\<package>\LocalCache\(Local|Roaming)\, and only processes inside that package see
# the merged result: a launcher installed that way exists for the app that started the install and for no
# other terminal. Shells started by the Claude or Codex desktop app's agent run inside such a package.
# Measured on Windows 11: writes inside a top-level folder that already exists for real stay real, and a
# process started through WMI (Win32_Process.Create) runs outside the container, so a folder it creates is
# real. GetCurrentPackageFullName can report "no package" in a child shell that is still redirected, so the
# detection probes with a real write.
# Dot-source it, then call Initialize-RealStateDir before the first write.

function Get-AppDataRedirect {
  # The package LocalCache folder that receives this process's new top-level AppData entries, or $null.
  if ($script:GpuForgeRedirectChecked) { return $script:GpuForgeRedirect }
  $script:GpuForgeRedirectChecked = $true
  $script:GpuForgeRedirect = $null
  $la = $env:LOCALAPPDATA
  if (-not $la -or -not (Test-Path -LiteralPath (Join-Path $la 'Packages'))) { return $null }
  $name = 'gpuforge-probe-' + [guid]::NewGuid().ToString('N') + '.tmp'
  $probe = Join-Path $la $name
  try {
    [IO.File]::WriteAllText($probe, 'x')
    $hit = Get-ChildItem -LiteralPath (Join-Path $la 'Packages') -Directory -ErrorAction SilentlyContinue |
      Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName "LocalCache\Local\$name") } | Select-Object -First 1
    if ($hit) { $script:GpuForgeRedirect = Join-Path $hit.FullName 'LocalCache' }
  } catch { } finally {
    Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
  }
  return $script:GpuForgeRedirect
}

function Test-PackagedProcess {
  # Every sign that this process is packaged; empty when there is none.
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
  $cache = Get-AppDataRedirect
  if ($cache) { $why += "writes to %LOCALAPPDATA% land in $cache\Local" }
  return ,$why
}

function Get-AppDataPlace {
  # Side (Local/Roaming), first folder below it and that folder's path, when Path lies under AppData.
  param([string]$Path)
  $full = [IO.Path]::GetFullPath($Path)
  foreach ($pair in @(@('Local', $env:LOCALAPPDATA), @('Roaming', $env:APPDATA))) {
    if (-not $pair[1]) { continue }
    $base = [IO.Path]::GetFullPath($pair[1]).TrimEnd('\') + '\'
    if ($full.StartsWith($base, [StringComparison]::OrdinalIgnoreCase)) {
      $top = $full.Substring($base.Length).Split('\')[0]
      if (-not $top -or $top -eq 'Packages') { return $null }
      return @{ Side = $pair[0]; Top = $top; TopDir = (Join-Path $pair[1] $top) }
    }
  }
  return $null
}

function Invoke-OutsideContainer {
  # Starts a command line through WMI, which puts the process outside the package container.
  param([string]$CommandLine)
  try {
    $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $CommandLine } -ErrorAction Stop
    return ($r.ReturnValue -eq 0)
  } catch { return $false }
}

function Wait-FileText {
  param([string]$Path, [int]$TimeoutMs = 10000)
  $sw = [Diagnostics.Stopwatch]::StartNew()
  while ($sw.ElapsedMilliseconds -lt $TimeoutMs) {
    if (Test-Path -LiteralPath $Path) {
      try {
        $text = [IO.File]::ReadAllText($Path).Trim()
        if ($text) { return $text }
      } catch { }   # the writer may still hold the file
    }
    Start-Sleep -Milliseconds 100
  }
  return $null
}

function Test-RealPath {
  # Whether Path exists for processes outside the container: $true, $false, or $null when that cannot be
  # asked. MarkerDir must be a real folder; the answer is written there and removed again.
  param([string]$Path, [string]$MarkerDir)
  $marker = Join-Path $MarkerDir ('.gpuforge-real-' + [guid]::NewGuid().ToString('N') + '.txt')
  # /v:off keeps '!' in paths literal; inside the quotes '&', '(' and ')' are literal too.
  $cmd = 'cmd.exe /d /v:off /c if exist "{0}" (echo yes>"{1}") else (echo no>"{1}")' -f $Path, $marker
  if (-not (Invoke-OutsideContainer $cmd)) { return $null }
  $answer = Wait-FileText $marker
  Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
  if ($answer -eq 'yes') { return $true }
  if ($answer -eq 'no') { return $false }
  return $null
}

function Initialize-RealStateDir {
  # Returns 'plain' (no redirect applies), 'redirected' (-DryRun / -NoCreate: detected, nothing created) or
  # 'real' (the folder and its bin\ exist outside the container, proven by a write). Exits 1 on a refusal.
  param([string]$State, [switch]$DryRun, [switch]$NoCreate)
  if ($State -match '\\Packages\\[^\\]+\\LocalCache(\\|$)') {
    Write-Host "GPU-Forge: the install folder $State is inside an app's package cache (Packages\<app>\LocalCache), which only that app can see. Unset GPUFORGE_INSTALL_STATE or point it at a normal folder. Nothing was changed."
    exit 1
  }
  $place = Get-AppDataPlace $State
  if (-not $place) { return 'plain' }
  $cache = Get-AppDataRedirect
  if (-not $cache) { return 'plain' }
  $shadow = Join-Path $cache (Join-Path $place.Side $place.Top)
  if (Test-Path -LiteralPath $shadow) {
    Write-Host "GPU-Forge: this shell runs inside a desktop app's package, and a redirected copy at $shadow hides $($place.TopDir) from it. Move anything you need out of that copy, delete it from a terminal the app did not start, then run this again. Nothing was changed."
    exit 1
  }
  if ($DryRun) {
    if (Test-Path -LiteralPath $State) { Write-Host "  packaged shell detected: $State already exists outside the app container; writes inside it stay real" }
    else { Write-Host "  packaged shell detected: the install folder will be created outside the app container ($State)" }
  }
  if ($DryRun -or $NoCreate) { return 'redirected' }

  $bin = Join-Path $State 'bin'
  if (-not (Test-Path -LiteralPath $place.TopDir)) {
    $started = Invoke-OutsideContainer ('cmd.exe /d /v:off /c mkdir "{0}"' -f $bin)
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while ($started -and -not (Test-Path -LiteralPath $bin) -and $sw.ElapsedMilliseconds -lt 10000) { Start-Sleep -Milliseconds 100 }
    if (-not (Test-Path -LiteralPath $bin)) {
      Write-Host "GPU-Forge: could not create $State outside the desktop app's container (the WMI-started mkdir did not finish in 10 s). Run this installer from a terminal the app did not start (Start menu). Nothing was changed."
      exit 1
    }
  } else {
    New-Item -ItemType Directory -Force -Path $bin | Out-Null
  }
  # Proof: a file written here must not land in the package cache and must be visible outside the container.
  $probe = Join-Path $State ('.gpuforge-probe-' + [guid]::NewGuid().ToString('N') + '.tmp')
  [IO.File]::WriteAllText($probe, 'x')
  $leaked = Test-Path -LiteralPath $shadow
  $seen = $null
  if (-not $leaked) { $seen = Test-RealPath -Path $probe -MarkerDir $State }
  Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
  if ($leaked -or $seen -eq $false) {
    if ($leaked) { Remove-Item -LiteralPath $shadow -Recurse -Force -ErrorAction SilentlyContinue }   # created by this run
    Write-Host "GPU-Forge: writes to $State from this shell do not reach the real folder (desktop app container). Run this installer from a terminal the app did not start (Start menu)."
    exit 1
  }
  if ($null -eq $seen) { Write-Host "  note: could not double-check $State from outside the app container (WMI); no redirected copy appeared" }
  return 'real'
}
