@echo off
REM Try the app with the built-in simulator (no camera needed).
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
start "" ".venv\Scripts\pythonw.exe" -m ptzcontrol --mock
