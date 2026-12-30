@echo off
rem Unattended portable build (no pause): dist\PTZController + dist\PTZController-v*-win64.zip
rem Output: data\logs\last-build-console.txt
cd /d "%~dp0.."
if not exist data\logs mkdir data\logs
set "LOG=data\logs\last-build-console.txt"
echo build started %date% %time% > "%LOG%"
".venv\Scripts\python.exe" -m pip install -q -r requirements-dev.txt >> "%LOG%" 2>&1
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean packaging\ptzcontrol.spec >> "%LOG%" 2>&1
if errorlevel 1 goto fail
".venv\Scripts\python.exe" tools\package_portable.py >> "%LOG%" 2>&1
if errorlevel 1 goto fail
echo BUILD OK >> "%LOG%"
exit /b 0
:fail
echo BUILD FAILED >> "%LOG%"
exit /b 1
