@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found. Install Python 3.10 or newer and try again.
    exit /b 1
)
where npm >nul 2>nul
if errorlevel 1 (
    echo Node.js with npm was not found. Install Node.js 20 or newer and try again.
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 exit /b 1
)
set "PYTHON=%CD%\.venv\Scripts\python.exe"
"%PYTHON%" -c "import django, PIL, whitenoise, azure.identity, azure.storage.blob" >nul 2>nul
if errorlevel 1 (
    "%PYTHON%" -m pip install -r requirements.txt
    if errorlevel 1 exit /b 1
)

if not exist "frontend\node_modules" (
    pushd frontend
    call npm install
    if errorlevel 1 (
        popd
        exit /b 1
    )
    popd
)

pushd frontend
call npm run build
if errorlevel 1 (
    popd
    exit /b 1
)
popd

echo.
echo Starting PixShift at http://127.0.0.1:8000
echo Press Ctrl+C to stop.
"%PYTHON%" manage.py runserver 127.0.0.1:8000
