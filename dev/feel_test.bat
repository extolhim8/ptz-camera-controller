@echo off
rem Measures tap size, step command, fast diagonals, pan sweep, small zoom steps (~6 min, camera moves).
rem Close OBS/Zoom/Camera first. Results: data\logs\feeltest-latest.txt
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\feel_test.py %* > data\logs\last-feeltest-console.txt 2>&1
