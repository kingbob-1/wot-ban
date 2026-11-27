@echo off
setlocal
cd /d "%~dp0.."
"%~dp0..\..\..\runtime\python.exe" "scripts\demo_e2e.py" %*
endlocal
