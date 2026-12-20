@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto end
".venv\Scripts\python.exe" -X utf8 install_review.py
if errorlevel 1 goto end
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check "faster-whisper==1.2.1"
if errorlevel 1 (
  ".venv\Scripts\python.exe" -X utf8 install_speech.py --repair
  goto end
)
".venv\Scripts\python.exe" -X utf8 install_speech.py
:end
pause
