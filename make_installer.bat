@echo off
REM PVR SSH - installer Output\PVR-SSH-Setup-<ver>.exe (needs Python "py" and Inno Setup 6)
cd /d "%~dp0"
set /p VER=<VERSION
echo Version: %VER%
py -m pip install --upgrade pyinstaller -r requirements.txt || goto :err
py -m PyInstaller --noconfirm --clean --windowed --name "PVR-SSH" --icon assets\app.ico --add-data "assets;assets" --add-data "CHANGELOG.md;." --add-data "MANUAL.md;." --collect-submodules pyte -p . run.py || goto :err
set "ISCC=ISCC"
where ISCC >nul 2>nul || set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
"%ISCC%" /DMyAppVersion=%VER% installer\pvr-ssh.iss || goto :err
echo.
echo DONE: Output\PVR-SSH-Setup-%VER%.exe
goto :eof
:err
echo BUILD FAILED
exit /b 1
