@echo off
setlocal
cd /d "%~dp0VideoFlow2"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
  echo Run VideoFlow2\install.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 check_feishu_ai.py
pause
