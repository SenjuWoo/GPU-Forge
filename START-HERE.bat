@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Double-click to install GPU-Forge with everything this PC can use (same as: Install.ps1 -Full).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install.ps1" -Full %*
set "EXITCODE=%ERRORLEVEL%"
echo.
if "%EXITCODE%"=="2" echo GPU-Forge is installed; an optional part needs attention (see above).
if not "%EXITCODE%"=="0" if not "%EXITCODE%"=="2" echo GPU-Forge setup failed with exit code %EXITCODE%.
pause
exit /b %EXITCODE%
