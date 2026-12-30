@echo off
REM Hardware report + short movement tests. The camera WILL move a little and then return.
cd /d "%~dp0"
echo The camera will pan/tilt/zoom briefly and then return to where it started.
echo Press Ctrl+C to cancel, or
pause
set "PYTHONPATH=%~dp0src"
".venv\Scripts\python.exe" tools\probe_camera.py --move %*
echo.
echo Report saved in data\logs (probe-*.txt / probe-latest.json)
pause
