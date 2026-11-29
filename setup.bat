@echo off
setlocal
cd /d "%~dp0"
title Lustre Setup
where py >nul 2>nul
if errorlevel 1 (
  echo Python Launcher was not found. Install Python 3.11 or newer from https://www.python.org/downloads/
  pause
  exit /b 1
)
py -3 setup.py
if errorlevel 1 (
  echo.
  echo Lustre setup did not complete. Read the error above and see setup.log.
  pause
  exit /b 1
)
endlocal
