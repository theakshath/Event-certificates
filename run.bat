@echo off
setlocal
cd /d "%~dp0"

echo ==========================================
echo   Certificate Personalizer - Starting
echo ==========================================

where python >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Python is not installed or not in PATH.
    pause
    exit /b 1
)

echo Checking dependencies...
pip install -r requirements.txt --quiet
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)

echo.
echo Server starting at http://127.0.0.1:5000
echo Press Ctrl+C to stop.
echo.
start "" http://127.0.0.1:5000
python app.py

endlocal
