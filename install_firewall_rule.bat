@echo off
rem PC-CONTROLR: allow inbound TCP port 8765 in Windows Firewall.
rem Must run as Administrator (this script requests elevation automatically).

net session >nul 2>nul
if errorlevel 1 (
    echo Requesting administrator privileges...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

netsh advfirewall firewall delete rule name="PC-CONTROLR Agent" >nul 2>nul
netsh advfirewall firewall add rule name="PC-CONTROLR Agent" dir=in action=allow protocol=TCP localport=8765
if errorlevel 1 (
    echo [ERROR] Could not create the firewall rule.
) else (
    echo [OK] Firewall rule created: allow inbound TCP 8765.
)
pause
