@echo off
setlocal EnableExtensions
chcp 65001 >nul 2>&1
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
title Blind Trade Engine Launcher

:: Always run from the folder this .bat lives in (works when double-clicked,
:: run from another folder, or via a shortcut).
cd /d "%~dp0"
set "ROOT=%~dp0"
set "BACKEND=%ROOT%backend"
set "FRONTEND=%ROOT%frontend"
set "VENV_PY=%BACKEND%\venv\Scripts\python.exe"
set "BACKEND_PORT=8012"
set "FRONTEND_PORT=5173"

echo ===================================================
echo        Starting Blind Trade Engine
echo ===================================================
echo.

:: ---------------------------------------------------------------
:: STEP 1: PREREQUISITES
:: ---------------------------------------------------------------
echo [1/7] Checking Python and Node.js...
python --version >nul 2>&1
if errorlevel 1 (
    echo   [ERROR] Python is not installed or not on PATH.
    echo           Install Python 3.10+ from https://www.python.org/downloads/
    echo           and tick "Add python.exe to PATH" during install.
    goto :fail
)
call npm --version >nul 2>&1
if errorlevel 1 (
    echo   [ERROR] Node.js is not installed or not on PATH.
    echo           Install Node.js 18+ from https://nodejs.org/
    goto :fail
)
echo   [OK] Python and Node.js found.
echo.

:: Settings file: create it from the template if missing, warn if Kite keys are blank
if not exist "%BACKEND%\.env" (
    if exist "%BACKEND%\.env.example" copy /y "%BACKEND%\.env.example" "%BACKEND%\.env" >nul
)
findstr /R /C:"^KITE_API_KEY=..*" "%BACKEND%\.env" >nul 2>&1
if errorlevel 1 (
    echo   [NOTE] Kite is not configured - the app will use Yahoo data.
    echo          To enable Kite, fill in KITE_API_KEY and KITE_API_SECRET in
    echo          %BACKEND%\.env and run start_app.bat again.
    echo.
)

:: ---------------------------------------------------------------
:: STEP 2: STOP A PREVIOUS RUN OF THIS APP ONLY
:: (does not touch other Python / Node programs on the PC)
:: ---------------------------------------------------------------
echo [2/7] Stopping any previous Blind Trade windows...
taskkill /FI "WINDOWTITLE eq Blind Trade Backend API*" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq Blind Trade Worker*" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq Blind Trade Frontend*" /T /F >nul 2>&1
:: Also stop the previous worker by the PID it recorded in its lock file
:: (window titles alone are not reliable - old workers were piling up)
for %%f in ("%BACKEND%\logs\worker_*.pid") do (
    for /f "usebackq delims=" %%p in ("%%~f") do (
        tasklist /FI "PID eq %%p" /FI "IMAGENAME eq python*" 2>nul | "%SystemRoot%\System32\find.exe" /i "python" >nul && taskkill /PID %%p /T /F >nul 2>&1
    )
)
call :free_port 5000
call :free_port %BACKEND_PORT%
call :free_port %FRONTEND_PORT%
taskkill /IM msedgedriver.exe /F >nul 2>&1
del /F /Q "%BACKEND%\logs\worker_*.pid" >nul 2>&1
echo   [OK] Previous run stopped.
echo.

:: ---------------------------------------------------------------
:: STEP 3: BACKEND DEPENDENCIES (auto-installs when missing/changed)
:: ---------------------------------------------------------------
echo [3/7] Checking backend dependencies...
if exist "%VENV_PY%" (
    "%VENV_PY%" -c "import sys" >nul 2>&1
    if errorlevel 1 (
        echo   Existing virtual environment is broken - recreating it...
        rmdir /s /q "%BACKEND%\venv"
    )
)
if not exist "%VENV_PY%" (
    echo   Creating Python virtual environment - first run only...
    python -m venv "%BACKEND%\venv"
    if errorlevel 1 (
        echo   [ERROR] Could not create the virtual environment.
        goto :fail
    )
)
fc /b "%BACKEND%\requirements.txt" "%BACKEND%\venv\.requirements.installed" >nul 2>&1
if errorlevel 1 (
    echo   Installing Python packages - this can take a few minutes the first time...
    "%VENV_PY%" -m pip install --disable-pip-version-check -q -r "%BACKEND%\requirements.txt"
    if errorlevel 1 (
        echo   [ERROR] pip install failed. Check your internet connection and the messages above.
        goto :fail
    )
    copy /y "%BACKEND%\requirements.txt" "%BACKEND%\venv\.requirements.installed" >nul
)
echo   [OK] Backend dependencies ready.
echo.

:: ---------------------------------------------------------------
:: STEP 4: FRONTEND DEPENDENCIES (auto-installs when missing/changed)
:: ---------------------------------------------------------------
echo [4/7] Checking frontend dependencies...
set "NEED_NPM=0"
if not exist "%FRONTEND%\node_modules\.bin\vite.cmd" set "NEED_NPM=1"
fc /b "%FRONTEND%\package.json" "%FRONTEND%\node_modules\.package.installed" >nul 2>&1
if errorlevel 1 set "NEED_NPM=1"
if "%NEED_NPM%"=="1" (
    echo   Installing Node packages - this can take a minute the first time...
    pushd "%FRONTEND%"
    call npm install --no-audit --no-fund
    if errorlevel 1 (
        popd
        echo   [ERROR] npm install failed. Check your internet connection and the messages above.
        goto :fail
    )
    popd
    copy /y "%FRONTEND%\package.json" "%FRONTEND%\node_modules\.package.installed" >nul
)
echo   [OK] Frontend dependencies ready.
echo.

:: ---------------------------------------------------------------
:: STEP 5: CLEAN CACHES AND GHOST JOBS
:: ---------------------------------------------------------------
echo [5/7] Cleaning caches and stale jobs...
for /d /r "%BACKEND%" %%d in (__pycache__) do (
    if exist "%%d" rd /s /q "%%d" >nul 2>&1
)
pushd "%BACKEND%"
"%VENV_PY%" "%ROOT%reset_db.py"
popd
echo   [OK] Clean.
echo.

:: ---------------------------------------------------------------
:: STEP 6: START BACKEND API, THEN WAIT UNTIL IT ANSWERS
:: ---------------------------------------------------------------
echo [6/7] Starting Backend API on port %BACKEND_PORT%...
start "Blind Trade Backend API" /D "%BACKEND%" cmd /k ""%VENV_PY%" -m uvicorn app.main:app --reload --port %BACKEND_PORT%"
set /a TRIES=0
:wait_backend
curl -s -o nul http://127.0.0.1:%BACKEND_PORT%/docs >nul 2>&1
if not errorlevel 1 goto backend_up
set /a TRIES+=1
if %TRIES% geq 120 (
    echo   [WARN] Backend did not answer within 2 minutes.
    echo          Look at the "Blind Trade Backend API" window for errors.
    goto start_worker
)
ping -n 2 127.0.0.1 >nul
goto wait_backend
:backend_up
echo   [OK] Backend API is up.

:start_worker
echo   Starting Background Worker...
start "Blind Trade Worker" /D "%BACKEND%" cmd /k ""%VENV_PY%" -m app.worker.worker_main"
echo   [OK] Worker launched.
echo.

:: ---------------------------------------------------------------
:: STEP 7: START FRONTEND, WAIT, OPEN BROWSER
:: ---------------------------------------------------------------
echo [7/7] Starting Frontend on port %FRONTEND_PORT%...
start "Blind Trade Frontend" /D "%FRONTEND%" cmd /k "npm run dev -- --port %FRONTEND_PORT% --strictPort"
set /a TRIES=0
:wait_frontend
curl -s -o nul http://localhost:%FRONTEND_PORT% >nul 2>&1
if not errorlevel 1 goto frontend_up
set /a TRIES+=1
if %TRIES% geq 60 (
    echo   [WARN] Frontend did not answer within 1 minute.
    echo          Look at the "Blind Trade Frontend" window for errors.
    goto done
)
ping -n 2 127.0.0.1 >nul
goto wait_frontend
:frontend_up
echo   [OK] Frontend is up. Opening browser...
start "" http://localhost:%FRONTEND_PORT%

:done
echo.
echo ===================================================
echo    ALL SYSTEMS GO!
echo ===================================================
echo.
echo   Frontend    : http://localhost:%FRONTEND_PORT%
echo   Backend API : http://localhost:%BACKEND_PORT%/docs
echo   Worker      : running in its own window
echo.
echo Keep the three Blind Trade windows open while you use the app.
echo To stop everything, close those windows or run start_app.bat again.
echo This launcher window closes in 15 seconds.
ping -n 16 127.0.0.1 >nul
exit /b 0

:: ---------------------------------------------------------------
:free_port
:: Kills whatever process is listening on the given TCP port.
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /R /C:":%1 .*LISTENING"') do (
    if not "%%p"=="0" taskkill /PID %%p /T /F >nul 2>&1
)
exit /b 0

:fail
echo.
echo ===================================================
echo    STARTUP FAILED - see the message above.
echo ===================================================
pause
exit /b 1
