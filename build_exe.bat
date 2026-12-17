@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================
echo   PC-CONTROLR - Build EXE files
echo ============================================

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python is not installed or not found in PATH.
    echo         Install Python 3.10+ from https://python.org and retry.
    pause
    exit /b 1
)

echo [1/3] Installing requirements...
python -m pip install --upgrade pip || goto :fail
python -m pip install -r requirements.txt pyinstaller || goto :fail

echo [2/3] Building Controller (main PC)...
python -m PyInstaller --noconfirm --clean --onefile --noconsole ^
    --name "PC-CONTROLR-Controller" controller.py || goto :fail

echo [3/3] Building Agent (controlled PC)...
python -m PyInstaller --noconfirm --clean --onefile --noconsole ^
    --name "PC-CONTROLR-Agent" agent.py || goto :fail

echo.
echo ============================================
echo   DONE! Files created in the "dist" folder:
echo     - PC-CONTROLR-Controller.exe  (install on your main PC)
echo     - PC-CONTROLR-Agent.exe       (install on the controlled PC)
echo ============================================
pause
exit /b 0

:fail
echo.
echo [ERROR] Build failed. Check the messages above.
pause
exit /b 1
