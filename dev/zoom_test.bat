@echo off
rem Zoom release accuracy + smoothness with the app's zoom logic, then interrupt tests (~8 min).
rem Close OBS/Zoom/Camera first. Results: data\logs\motiontest-latest.txt
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\motion_test.py --zoom --interrupt > data\logs\last-zoomtest-console.txt 2>&1
