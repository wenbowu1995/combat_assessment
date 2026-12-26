@echo off
rem Start WarReport: auto backend 8077 (4 workers), manual fast backend 8078 (12 workers), service 8765.
set SIMLAB_JOBS=4
start "Spire Mentor auto backend 8077" cmd /c "%~dp0..\spire-mentor\start-workbench.bat"
timeout /t 2 /nobreak >nul
start "Spire Mentor fast backend 8078" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-workbench-fast.ps1"
timeout /t 3 /nobreak >nul
"%~dp0..\..\tools\spire-mentor\sts2-pycli\.venv\Scripts\python.exe" "%~dp0war_server.py" 8765
pause
