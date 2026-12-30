@echo off
REM Build a portable folder: dist\PTZController\PTZController.exe  (copy the whole folder anywhere)
cd /d "%~dp0"
".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt || goto :fail
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean packaging\ptzcontrol.spec || goto :fail
".venv\Scripts\python.exe" tools\package_portable.py || goto :fail
echo.
echo Built dist\PTZController\ and the zip next to it - copy the zip to another PC.
pause
exit /b 0
:fail
echo Build FAILED
pause
exit /b 1
