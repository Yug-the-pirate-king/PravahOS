@echo off
setlocal enabledelayedexpansion

title PravahOS Unified TMS Launcher
cd /d "%~dp0"

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" (
    set "PY_EXE=python"
)

if not defined DJANGO_TMS_DB_ENGINE set "DJANGO_TMS_DB_ENGINE=sqlite"
if not defined DEMO_MODE set "DEMO_MODE=true"
if not defined HOST set "HOST=0.0.0.0"
if not defined PORT set "PORT=8000"

if /I "%~1"=="test" (
    echo Running PravahOS automated test suite...
    "%PY_EXE%" manage.py test courier -v 2
    goto :done
)

if /I "%~1"=="check" (
    echo Running PravahOS system check...
    "%PY_EXE%" manage.py check
    goto :done
)

echo Starting PravahOS Unified TMS (Desktop ERP + Mobile Scan PWA)...
"%PY_EXE%" run_demo.py

:done
if errorlevel 1 (
    echo.
    echo [ERROR] PravahOS exited with code %errorlevel%.
    if /I "%~1"=="" pause
    exit /b %errorlevel%
)
if /I "%~1"=="" pause
endlocal
