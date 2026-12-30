@echo off
REM Measures pan/tilt speed at several zoom levels and checks diagonals. Camera WILL move.
REM Close OBS / Zoom / the Windows Camera app first (this test needs the camera's video).
cd /d "%~dp0"
echo Close OBS, Zoom and the Camera app first. The camera will move a little and come back.
pause
set "PYTHONPATH=%~dp0src"
".venv\Scripts\python.exe" tools\probe_camera.py --speed %*
echo.
echo Report saved in data\logs (probe-*.txt / probe-latest.json)
pause
