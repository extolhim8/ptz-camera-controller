@echo off
REM One-time setup: creates .venv, installs dependencies, downloads detection models.
setlocal EnableExtensions
cd /d "%~dp0"
echo.
echo  === PTZ Controller setup ===
echo.
set "PY="
for %%V in (3.12 3.11 3.13 3.10) do call :trypy %%V
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo  Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/
  echo  ^(tick "Add python.exe to PATH"^), then run setup.bat again.
  pause
  exit /b 1
)
echo  Using: %PY%
if not exist ".venv\Scripts\python.exe" (
  %PY% -m venv .venv || goto :fail
)
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
".venv\Scripts\python.exe" -m pip install -e . --no-deps >nul || goto :fail
echo.
echo  Detection models:
".venv\Scripts\python.exe" tools\download_models.py
if not exist data\logs mkdir data\logs
".venv\Scripts\python.exe" -c "import sys,PySide6,cv2,numpy,onnxruntime,comtypes;print('python',sys.version.split()[0],'PySide6',PySide6.__version__,'opencv',cv2.__version__,'numpy',numpy.__version__,'onnxruntime',onnxruntime.__version__,'comtypes',comtypes.__version__)" > data\logs\setup-ok.txt 2>&1
type data\logs\setup-ok.txt
echo.
echo  Setup complete.  Start the app with run.bat
echo.
pause
exit /b 0

:trypy
if defined PY goto :eof
py -%1 -c "import sys" >nul 2>&1 && set "PY=py -%1"
goto :eof

:fail
echo.
echo  Setup FAILED - see the messages above.
pause
exit /b 1
