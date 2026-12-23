@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)
"%PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)"
if errorlevel 1 (
  echo Python 3.11 or newer is required. See README.md.
  pause
  exit /b 2
)
set "OUT=runs\demo-%RANDOM%-%RANDOM%"
"%PY%" -X utf8 -m agentharbor run --provider demo --sandbox local --workers 3 --trials 1 --out "%OUT%"
if errorlevel 1 (
  echo Demo failed. See messages above.
  pause
  exit /b 1
)
start "" "%OUT%\report.html"
endlocal
