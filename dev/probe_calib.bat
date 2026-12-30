@echo off
REM Unattended calibration (node controls, diagonal, zoom curve). Camera WILL move/zoom.
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\probe_camera.py --calib > data\logs\last-probe_calib-console.txt 2>&1
