@echo off
title GOStream-client - Build Standalone EXE
cd /d "%~dp0"
echo ============================================================
echo   Build Aplikasi Standalone: GOStreamClient.exe
echo ============================================================
pip install pyinstaller
pyinstaller --noconfirm --onefile --windowed --name "GOStreamClient" --paths "." main.py
echo.
echo Selesai! File EXE tersedia di: dist\GOStreamClient.exe
pause
