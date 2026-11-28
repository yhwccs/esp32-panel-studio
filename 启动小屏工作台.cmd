@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Python environment missing. See README.md for the setup command.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" "panel_studio.py" %*
if errorlevel 1 pause
