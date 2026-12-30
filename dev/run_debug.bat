@echo off
REM Unattended debug run (console + verbose log in data\logs\ptz.log).
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" -m ptzcontrol --verbose
