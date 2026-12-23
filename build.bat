@echo off
rem Сборка одного exe с иконкой. Данные (data\) лежат рядом с exe — папка переносимая.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name TempMail --icon "ui\icon.ico" --add-data "ui;ui" ^
  --collect-all windows_toasts --hidden-import keyring.backends.Windows main.py
if errorlevel 1 (
  echo Сборка не удалась.
  pause
  exit /b 1
)
copy /y "dist\TempMail.exe" "TempMail.exe" >nul
echo Готово: %~dp0TempMail.exe
pause
