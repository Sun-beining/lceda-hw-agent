@echo off
rem ============================================================
rem  Forge (zhu ban) launcher
rem  Double-click this file to start the agent and open the UI.
rem  NOTE: keep this file ASCII-only (Windows .bat + UTF-8 = garbled).
rem ============================================================
chcp 65001 >nul 2>&1
cd /d "%~dp0"

set "PORT=8810"
set "URL=http://127.0.0.1:%PORT%/"

rem --- find python: prefer the project venv, fall back to PATH ---
set "PY=D:\Tools\Python\venvs\main\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

rem --- already running? just open the browser ---
curl -s -m 2 "%URL%api/health" >nul 2>&1
if not errorlevel 1 (
  echo [ok] server already running, opening browser...
  start "" "%URL%"
  echo.
  echo Done. You can close this window.
  rem keep the window open so double-click users can read it
  pause
  exit /b 0
)

echo ============================================================
echo   Forge  -  starting local service on port %PORT%
echo   Keep this window open while using the app.
echo   Close it (or press Ctrl+C) to stop.
echo ============================================================
echo.

rem --- open the browser a few seconds later, then run the server ---
rem   note: no nested quotes here -- cmd /c with "" inside "" breaks.
start "" cmd /c "ping -n 4 127.0.0.1 >nul & start http://127.0.0.1:8810/"

"%PY%" -m forge.serve --port %PORT%

echo.
echo [stopped] server exited.
pause
