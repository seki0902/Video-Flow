@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist .venv\Scripts\python.exe (
 echo Run install.cmd first.
 pause
 exit /b 1
)
.venv\Scripts\python.exe -X utf8 setup_ui.py
pause
