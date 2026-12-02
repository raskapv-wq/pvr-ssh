@echo off
REM PVR SSH - build folder dist\PVR-SSH\PVR-SSH.exe (run on Windows)
cd /d "%~dp0"
py -m pip install --upgrade pyinstaller -r requirements.txt || goto :err
py -m PyInstaller --noconfirm --clean --windowed --name "PVR-SSH" --icon assets\app.ico --add-data "assets;assets" --add-data "CHANGELOG.md;." --add-data "MANUAL.md;." --collect-submodules pyte -p . run.py || goto :err
echo.
echo DONE: dist\PVR-SSH\PVR-SSH.exe
goto :eof
:err
echo BUILD FAILED
exit /b 1
