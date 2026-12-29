@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creating local Python environment...
    where py >nul 2>nul
    if errorlevel 1 goto NO_PYTHON
    py -3 -m venv .venv
    if errorlevel 1 goto ERROR
)

.venv\Scripts\python.exe -c "import telethon, PySide6, qrcode, PIL, keyring, cryptg" >nul 2>nul
if errorlevel 1 (
    echo Installing required packages...
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    if errorlevel 1 goto ERROR
)

start "" ".venv\Scripts\pythonw.exe" "main.py"
exit /b 0

:NO_PYTHON
echo Python 3 was not found. Install Python 3.11 or newer from python.org.
pause
exit /b 1

:ERROR
echo Installation failed. Check the messages above and your Internet connection.
pause
exit /b 1
