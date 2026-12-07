@echo off
setlocal EnableExtensions EnableDelayedExpansion
rem Miao Assistant launcher for Windows.
rem Double-click to open the local dashboard, or run: scripts\miao.cmd [--port 4320]
rem NOTE: keep this file ASCII-only. cmd.exe reads it as GBK on Chinese Windows.
for %%I in ("%~dp0..") do set "ROOT_DIR=%%~fI"
for %%I in ("%ROOT_DIR%\..") do set "PARENT_DIR=%%~fI"
set "PYTHONPATH=%ROOT_DIR%"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%ROOT_DIR%"

set "ARGS=%*"
if "%ARGS%"=="" set "ARGS=--open"

rem Prefer bundled portable Python runtime if present (zero-install ZIP distribution)
if exist "%PARENT_DIR%\runtime\python\python.exe" (
  set "PATH=%PARENT_DIR%\runtime\python;%PARENT_DIR%\runtime\python\Scripts;%PATH%"
  "%PARENT_DIR%\runtime\python\python.exe" -X utf8 -m miao.server %ARGS%
  exit /b !errorlevel!
)

where uv >nul 2>nul
if %errorlevel% neq 0 (
  if exist "%USERPROFILE%\.local\bin\uv.exe" set "PATH=%USERPROFILE%\.local\bin;%PATH%"
  if exist "%USERPROFILE%\.cargo\bin\uv.exe" set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"
  if exist "%LOCALAPPDATA%\Programs\uv\uv.exe" set "PATH=%LOCALAPPDATA%\Programs\uv;%PATH%"
)

where py >nul 2>nul
if %errorlevel% equ 0 (
  py -3 -m miao.server %ARGS%
  exit /b !errorlevel!
)

where python >nul 2>nul
if %errorlevel% equ 0 (
  python -m miao.server %ARGS%
  exit /b !errorlevel!
)

where uv >nul 2>nul
if %errorlevel% equ 0 (
  uv run -q --no-project python -m miao.server %ARGS%
  exit /b !errorlevel!
)

echo Python 3 or uv was not found. Please install Python 3.10+ or uv first.
pause
exit /b 1
