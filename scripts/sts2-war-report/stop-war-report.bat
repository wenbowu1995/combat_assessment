@echo off
rem Stop WarReport services on 8077 / 8078 / 8765. Does not touch MySQL84.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-war-report.ps1"
if errorlevel 1 (
  pause
  exit /b 1
)
ping -n 6 127.0.0.1 >nul
exit /b 0
