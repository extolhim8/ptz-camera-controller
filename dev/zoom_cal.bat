@echo off
rem Zoom lens calibration from the camera video (~5 min, camera zooms). Close OBS/Zoom/Camera first.
rem Results: data\logs\motiontest-latest.txt and data\logs\zoomcal-latest.json
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\motion_test.py --zoomcal > data\logs\last-zoomcal-console.txt 2>&1
