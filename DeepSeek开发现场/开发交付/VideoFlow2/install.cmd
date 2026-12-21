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
.venv\Scripts\python.exe -c "import jsonschema,rapidocr_onnxruntime,imageio_ffmpeg,PIL,pyJianYingDraft,cv2,yaml,onnxruntime,rea_video"
if errorlevel 1 goto fail
echo Installation complete. Next, run check.cmd and settings.cmd.
echo Local video rebuild: .venv\Scripts\python.exe local_rebuild.py YOUR_VIDEO.mp4 --out OUTPUT_DIR
goto end
:nopy
echo Install Python 3.11 64-bit for Windows with Python Launcher and tkinter.
echo https://www.python.org/downloads/release/python-3119/
goto end
:fail
echo Setup failed. Check network access to PyPI and read the error above.
:end
pause
