@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo venv not found. Run setup first:
  echo   py -3 -m venv .venv
  echo   .venv\Scripts\python.exe -m pip install pywebview
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "main.py"
