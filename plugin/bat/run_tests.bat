@echo off
setlocal
cd /d "%~dp0.."
"%~dp0..\..\..\runtime\python.exe" -m pytest tests -q %*
endlocal
