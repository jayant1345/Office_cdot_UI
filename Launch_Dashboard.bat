@echo off
title Network Monitoring Dashboard
color 0A

echo.
echo  =====================================================
echo   Network Monitoring Dashboard - Launcher
echo  =====================================================
echo.

:: ── Change to script directory (works from any location / shortcut) ──
cd /d "%~dp0"

:: ── Check virtual environment ────────────────────────────────────────
if not exist ".venv\Scripts\activate.bat" (
    echo  [ERROR] Virtual environment not found.
    echo.
    echo  Run the following once to set it up:
    echo    python -m venv .venv
    echo    .venv\Scripts\activate
    echo    pip install dash dash-bootstrap-components plotly pandas mysql-connector-python python-dateutil
    echo.
    pause
    exit /b 1
)

:: ── Activate venv ────────────────────────────────────────────────────
call .venv\Scripts\activate.bat

:: ── Check dashboard.py exists ────────────────────────────────────────
if not exist "dashboard.py" (
    echo  [ERROR] dashboard.py not found in:
    echo    %~dp0
    echo.
    pause
    exit /b 1
)

:: ── Launch ───────────────────────────────────────────────────────────
echo  Starting dashboard...
echo.
echo  Open your browser at:
echo    http://10.135.9.60:8800
echo.
echo  Press Ctrl+C to stop the server.
echo  =====================================================
echo.

python dashboard.py

:: ── If python exits (crash or Ctrl+C) keep window open ───────────────
echo.
echo  Dashboard stopped.
pause
