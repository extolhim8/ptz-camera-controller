@echo off
rem Read-only XU probe, then: can a zoom target sent during the start delay cancel a move? (~2 min)
rem Close OBS/Zoom/Camera first. Results: data\logs\xuprobe-latest.txt, last-zoomquick-console.txt
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\xu_probe.py > data\logs\last-xuprobe-console.txt 2>&1
".venv\Scripts\python.exe" tools\motion_test.py --interrupt --quick > data\logs\last-zoomquick-console.txt 2>&1
