@echo off
title GoStream-server - Konfigurasi Windows Firewall
echo ==============================================================
echo   Membuka Port GoStream Server pada Windows Defender Firewall
echo   (Klik Kanan -> Run as Administrator!)
echo ==============================================================
net session >nul 2>&1
if errorlevel 1 (
    echo [PERINGATAN] Harap jalankan file ini sebagai Administrator!
    echo Klik kanan setup_firewall_windows.bat -> Run as administrator.
    pause
    exit /b 1
)

netsh advfirewall firewall delete rule name="GoStream TCP Control & Stream (50001)" >nul 2>&1
netsh advfirewall firewall delete rule name="GoStream UDP Media Stream (50002)" >nul 2>&1
netsh advfirewall firewall delete rule name="GoStream UDP Discovery (50000)" >nul 2>&1

netsh advfirewall firewall add rule name="GoStream TCP Control & Stream (50001)" dir=in action=allow protocol=TCP localport=50001
netsh advfirewall firewall add rule name="GoStream UDP Media Stream (50002)" dir=in action=allow protocol=UDP localport=50002
netsh advfirewall firewall add rule name="GoStream UDP Discovery (50000)" dir=in action=allow protocol=UDP localport=50000

echo.
echo [BERHASIL] Port TCP 50001, UDP 50000, dan UDP 50002 telah dibuka!
pause
