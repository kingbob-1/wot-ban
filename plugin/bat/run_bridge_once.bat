@echo off
setlocal
cd /d "%~dp0.."
"%~dp0..\..\..\runtime\python.exe" "bridge\run_bridge.py" --headless --once --timeout 300 --report-json "output\real_battle_report.json" %*
endlocal
