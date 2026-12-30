@echo off
REM Start PTZ Controller with a console + verbose log (for troubleshooting).
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
".venv\Scripts\python.exe" -m ptzcontrol --verbose %*
pause
