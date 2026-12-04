@echo off
setlocal
cd /d "%~dp0"
set "ROOM_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%ROOM_PY%" (
  "%ROOM_PY%" -B workbench.py --open
) else (
  py -3 -B workbench.py --open
)
if errorlevel 1 pause
