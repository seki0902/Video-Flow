@echo off
setlocal
cd /d "%~dp0VideoFlow2" || exit /b 1
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run VideoFlow2\install.cmd first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -X utf8 production.py --stop
