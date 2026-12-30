@echo off
rem READ-ONLY look at the Logitech extension units (camera zooms once). Results: data\logs\xuprobe-latest.txt
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\xu_probe.py > data\logs\last-xuprobe-console.txt 2>&1
