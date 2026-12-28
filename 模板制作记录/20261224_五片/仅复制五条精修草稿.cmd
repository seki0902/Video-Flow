@echo off
cd /d "%~dp0"
"%~dp0..\..\VideoFlow2\.venv\Scripts\python.exe" -X utf8 "%~dp0copy_drafts.py"
pause

