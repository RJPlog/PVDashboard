@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv
    if errorlevel 1 python -m venv .venv
)

if not exist ".venv\Scripts\python.exe" (
    echo Python 3 could not be found. Install Python 3.11 or newer and try again.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\pythonw.exe" (
    echo Python GUI launcher pythonw.exe was not found. Check the Python installation.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 (
    echo Python 3.11 or newer is required.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --timeout 10 --retries 1 -r requirements.txt
if errorlevel 1 (
    echo Dependency installation failed. Check your internet connection and try again.
    pause
    exit /b 1
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0create-shortcut.ps1"
if errorlevel 1 (
    echo The shortcut could not be created.
    pause
    exit /b 1
)

echo.
echo Setup finished. Start "PV Dashboard" from your desktop.
pause