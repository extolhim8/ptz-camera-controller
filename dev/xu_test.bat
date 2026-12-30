@echo off
rem Logitech camera presets + step moves test (~1.5 min, camera moves; uses camera preset slot 8 only).
rem Close OBS/Zoom/Camera first. Results: data\logs\xutest-latest.txt
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\xu_test.py > data\logs\last-xutest-console.txt 2>&1
