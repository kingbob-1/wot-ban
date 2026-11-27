@echo off
setlocal
cd /d "%~dp0.."
"%~dp0..\..\..\runtime\python.exe" "scripts\build_wotmod.py" %*
endlocal
