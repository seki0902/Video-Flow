@echo off
setlocal
cd /d "%~dp0VideoFlow2"
if not exist ".venv\Scripts\python.exe" (
  echo Run VideoFlow2\install.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 master_ui.py
if errorlevel 1 pause
