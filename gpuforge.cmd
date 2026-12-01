@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Run GPU-Forge from this folder without installing it.
set "GPUFORGE_ROOT=%~dp0"
if not exist "%GPUFORGE_ROOT%.venv\Scripts\python.exe" goto :nopython
"%GPUFORGE_ROOT%.venv\Scripts\python.exe" -m gpuforge %*
exit /b %ERRORLEVEL%
:nopython
set "PYTHONPATH=%GPUFORGE_ROOT%src;%PYTHONPATH%"
python -m gpuforge %*
exit /b %ERRORLEVEL%
