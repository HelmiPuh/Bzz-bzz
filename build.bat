@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --onefile --noconsole --name BzzBzz --icon icon.ico ^
  --add-data "icon.ico;." --add-data "icon512.png;." --collect-all pyrnnoise bzz.py
echo.
echo Готово: dist\BzzBzz.exe
pause
