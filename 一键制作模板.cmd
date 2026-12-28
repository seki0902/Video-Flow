@echo off
setlocal
cd /d "%~dp0" || goto :fail
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-templates.ps1" %*
if errorlevel 1 goto :fail
endlocal
exit /b 0

:fail
echo.
echo [start-templates] failed, exit code %errorlevel%.
pause
endlocal
exit /b %errorlevel%
