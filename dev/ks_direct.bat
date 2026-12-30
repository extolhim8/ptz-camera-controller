@echo off
cd /d "%~dp0.."
set "PYTHONPATH=%~dp0..\src"
".venv\Scripts\python.exe" tools\ks_direct_test.py > data\logs\last-ksdirect-console.txt 2>&1
