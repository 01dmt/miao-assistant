@echo off
setlocal EnableExtensions EnableDelayedExpansion
rem Miao Assistant launcher for Windows.
rem Default: starts silently in background with Windows system tray icon (no black console window).
rem Pass --console (or set MIAO_CONSOLE=1) to keep the console window for debugging.
rem NOTE: keep this file ASCII-only with CRLF line endings.
for %%I in ("%~dp0..") do set "ROOT_DIR=%%~fI"
for %%I in ("%ROOT_DIR%\..") do set "PARENT_DIR=%%~fI"
set "PYTHONPATH=%ROOT_DIR%"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%ROOT_DIR%"

set "ARGS=%*"
if "%ARGS%"=="" set "ARGS=--open"

set "USE_CONSOLE=0"
if /I "%MIAO_CONSOLE%"=="1" set "USE_CONSOLE=1"
if /I "%MIAO_CONSOLE%"=="true" set "USE_CONSOLE=1"
for %%A in (%*) do (
  if /I "%%~A"=="--console" set "USE_CONSOLE=1"
)

rem 1. Prefer bundled portable Python runtime if present (zero-install ZIP distribution)
if exist "%PARENT_DIR%\runtime\python\python.exe" (
  set "PATH=%PARENT_DIR%\runtime\python;%PARENT_DIR%\runtime\python\Scripts;%PATH%"
  if "%USE_CONSOLE%"=="0" if exist "%PARENT_DIR%\runtime\python\pythonw.exe" (
    start "" /D "%ROOT_DIR%" "%PARENT_DIR%\runtime\python\pythonw.exe" -X utf8 -m miao.server %ARGS%
    exit /b 0
  )
  "%PARENT_DIR%\runtime\python\python.exe" -X utf8 -m miao.server %ARGS%
  exit /b !errorlevel!
)

where uv >nul 2>nul
if %errorlevel% neq 0 (
  if exist "%USERPROFILE%\.local\bin\uv.exe" set "PATH=%USERPROFILE%\.local\bin;%PATH%"
  if exist "%USERPROFILE%\.cargo\bin\uv.exe" set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"
  if exist "%LOCALAPPDATA%\Programs\uv\uv.exe" set "PATH=%LOCALAPPDATA%\Programs\uv;%PATH%"
)

if "%USE_CONSOLE%"=="0" (
  where pyw >nul 2>nul
  if !errorlevel! equ 0 (
    start "" /D "%ROOT_DIR%" pyw -3 -X utf8 -m miao.server %ARGS%
    exit /b 0
  )
  where pythonw >nul 2>nul
  if !errorlevel! equ 0 (
    start "" /D "%ROOT_DIR%" pythonw -X utf8 -m miao.server %ARGS%
    exit /b 0
  )
)

where py >nul 2>nul
if %errorlevel% equ 0 (
  py -3 -X utf8 -m miao.server %ARGS%
  exit /b !errorlevel!
)

where python >nul 2>nul
if %errorlevel% equ 0 (
  python -X utf8 -m miao.server %ARGS%
  exit /b !errorlevel!
)

where uv >nul 2>nul
if %errorlevel% equ 0 (
  uv run -q --no-project python -X utf8 -m miao.server %ARGS%
  exit /b !errorlevel!
)

echo Python 3 or uv was not found. Please install Python 3.10+ or uv first.
pause
exit /b 1
