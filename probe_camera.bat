@echo off
REM Read-only hardware report (ranges/capabilities). Safe to run while OBS/Zoom use the camera.
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
".venv\Scripts\python.exe" tools\probe_camera.py %*
echo.
echo Report saved in data\logs (probe-*.txt / probe-latest.json)
pause
