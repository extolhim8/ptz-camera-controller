@echo off
REM Unattended version (no prompts).
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\probe_camera.py --move > data\logs\last-probe_move-console.txt 2>&1
