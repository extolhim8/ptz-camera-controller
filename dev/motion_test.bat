@echo off
rem Measures diagonals + zoom-glide stop accuracy from the camera video (~5 min, camera moves).
rem Close OBS/Zoom/Camera first. Results: data\logs\motiontest-latest.txt
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\motion_test.py %* > data\logs\last-motiontest-console.txt 2>&1
