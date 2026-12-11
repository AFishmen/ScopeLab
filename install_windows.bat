@echo off
setlocal
cd /d "%~dp0"
if defined PYTHON312 (
    "%PYTHON312%" -m venv .venv
) else (
    py -3.12 -m venv .venv
)
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -c "import sys; assert sys.version_info[:2] == (3, 12)"
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto failed
set "REQ=requirements.txt"
if /i "%~1"=="--dev" set "REQ=requirements-dev.txt"
".venv\Scripts\python.exe" -m pip install -r "%REQ%"
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip check
if errorlevel 1 goto failed
echo Installation complete. Run start_windows.bat.
exit /b 0
:failed
echo Installation failed. Install Python 3.12 and check pip connectivity.
pause
exit /b 1
