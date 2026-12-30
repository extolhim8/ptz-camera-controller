@echo off
REM Unattended version (no prompts).
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\probe_camera.py --speed > data\logs\last-probe_speed-console.txt 2>&1
