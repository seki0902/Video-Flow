@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
py -3.11 -c "import tkinter,sys;assert sys.maxsize>2**32" >nul 2>&1
if errorlevel 1 goto nopy
if not exist .venv\Scripts\python.exe py -3.11 -m venv .venv
if errorlevel 1 goto fail
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto fail
.venv\Scripts\python.exe -c "import jsonschema,rapidocr_onnxruntime,imageio_ffmpeg,PIL"
if errorlevel 1 goto fail
echo Installation complete. Next, run check.cmd and settings.cmd.
goto end
:nopy
echo Install Python 3.11 64-bit for Windows with Python Launcher and tkinter.
echo https://www.python.org/downloads/release/python-3119/
goto end
:fail
echo Setup failed. Check network access to PyPI and read the error above.
:end
pause
