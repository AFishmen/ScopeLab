@echo off
setlocal
cd /d "%~dp0"
call install_windows.bat --dev
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean DPOScopeLab.spec
if errorlevel 1 (
    pause
    exit /b 1
)
echo Run dist\DPOScopeLab\DPOScopeLab.exe. Distribute the complete DPOScopeLab folder.
