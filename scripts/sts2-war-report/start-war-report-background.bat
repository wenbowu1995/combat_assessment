@echo off
rem Start WarReport services hidden in the background (8077 / 8078 / 8765).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-war-report-background.ps1"
if errorlevel 1 (
  pause
  exit /b 1
)
ping -n 6 127.0.0.1 >nul
exit /b 0
