@echo off
title GoStream-server - Build Standalone EXE
cd /d "%~dp0"
echo ============================================================
echo   Build Aplikasi Standalone: GoStreamServer.exe
echo ============================================================
pip install pyinstaller
pyinstaller --noconfirm --onefile --windowed --name "GoStreamServer" --paths "." main.py
echo.
echo Selesai! File EXE tersedia di: dist\GoStreamServer.exe
pause
