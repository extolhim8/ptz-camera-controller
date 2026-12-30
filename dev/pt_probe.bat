@echo off
rem READ-ONLY XU check: do any Logitech values follow pan/tilt? (~25 s, camera moves a little)
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\pt_probe.py > data\logs\last-ptprobe-console.txt 2>&1
