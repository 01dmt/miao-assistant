@echo off
setlocal EnableExtensions EnableDelayedExpansion
rem Windows login autostart helper for Miao Assistant (no admin required, runs silently without black window).
rem Usage:
rem   Double-click to install (or toggle) autostart.
rem   scripts\autostart.cmd on   -> enable autostart and start background service now
rem   scripts\autostart.cmd off  -> disable autostart
rem NOTE: keep this file ASCII-only with CRLF line endings.

for %%I in ("%~dp0..") do set "ROOT_DIR=%%~fI"
set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "VBS_PATH=%STARTUP_DIR%\MiaoAssistant.vbs"
set "ACTION=%~1"

if /I "%ACTION%"=="off" goto :uninstall
if /I "%ACTION%"=="on" goto :install

if exist "%VBS_PATH%" (
  echo [Miao Assistant] Windows autostart is currently ENABLED.
  echo File: "%VBS_PATH%"
  echo.
  set /p "CHOICE=Disable autostart? (y/N): "
  if /I "!CHOICE!"=="y" goto :uninstall
  echo Keeping autostart enabled.
  pause
  exit /b 0
)

:install
if not exist "%STARTUP_DIR%" mkdir "%STARTUP_DIR%"
(
  echo Set WshShell = CreateObject("WScript.Shell"^)
  echo WshShell.CurrentDirectory = "%ROOT_DIR%"
  echo WshShell.Run "cmd.exe /c """"%ROOT_DIR%\scripts\miao.cmd"" --port 4320""", 0, False
) > "%VBS_PATH%"

echo [Miao Assistant] Autostart ENABLED!
echo Startup launcher: "%VBS_PATH%"
echo Starting background service now...
wscript.exe //B "%VBS_PATH%"
echo Done! Next time Windows restarts, Miao Assistant will start silently at:
echo   http://127.0.0.1:4320/
echo You can also double-click scripts\miao.cmd anytime to open it in your browser.
if "%ACTION%"=="" pause
exit /b 0

:uninstall
if exist "%VBS_PATH%" (
  del /f /q "%VBS_PATH%"
  echo [Miao Assistant] Autostart DISABLED.
) else (
  echo [Miao Assistant] Autostart was not enabled.
)
if "%ACTION%"=="" pause
exit /b 0
