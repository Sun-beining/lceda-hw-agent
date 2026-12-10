@echo off
rem ============================================================
rem  Build Forge.exe (single-file desktop app, native window)
rem  Requires: pip install pywebview pyinstaller
rem  Output:   dist\Forge.exe
rem  NOTE: keep this file ASCII-only.
rem ============================================================
chcp 65001 >nul 2>&1
cd /d "%~dp0"

set "PY=D:\Tools\Python\venvs\main\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

echo [1/3] cleaning...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist Forge.spec del /q Forge.spec

echo [2/3] building (this takes 1-3 minutes)...
"%PY%" -m PyInstaller ^
  --noconfirm --clean --onefile --console ^
  --name Forge ^
  --add-data "web;web" ^
  --add-data "forge/kb/entries.json;forge/kb" ^
  --add-data "forge/reuse_index.json;forge" ^
  --hidden-import webview.platforms.edgechromium ^
  --hidden-import webview.platforms.winforms ^
  --collect-submodules webview ^
  --exclude-module tkinter ^
  --exclude-module matplotlib ^
  --exclude-module PyQt5 ^
  --exclude-module PySide6 ^
  run_desktop.py

if not exist "dist\Forge.exe" (
  echo.
  echo [x] build failed - see the log above.
  pause
  exit /b 1
)

echo [3/3] done.
echo.
echo   dist\Forge.exe   %~z0
echo   Double-click it. A native window opens (no browser).
echo.
pause
