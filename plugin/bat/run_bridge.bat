@echo off
setlocal
cd /d "%~dp0.."
"%~dp0..\..\..\runtime\python.exe" "bridge\run_bridge.py" %*
endlocal
