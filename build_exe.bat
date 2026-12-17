@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================
echo   Building PC-CONTROLR.exe ...
echo ============================================

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python is not installed.
    echo         Install Python 3.10+ from python.org (check "Add to PATH").
    pause
    exit /b 1
)

python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt pyinstaller || goto :fail
python -m PyInstaller --noconfirm --clean --onefile --noconsole ^
    --name "PC-CONTROLR" app.py || goto :fail

echo.
echo DONE! Get your app here:
echo     dist\PC-CONTROLR.exe
echo.
echo Copy it to BOTH computers and run it.
pause
exit /b 0

:fail
echo.
echo [ERROR] Build failed. Check the messages above.
pause
exit /b 1
