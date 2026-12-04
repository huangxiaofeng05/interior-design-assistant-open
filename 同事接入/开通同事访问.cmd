@echo off
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0TeamFirewall.ps1" -Mode Enable
pause
