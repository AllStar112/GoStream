@echo off
title GoStream Media Server
cd /d "%~dp0"
python main.py
if errorlevel 1 (
    echo.
    echo [ERROR] Gagal menjalankan GoStream Server. Pastikan sudah menjalankan install_dependencies.bat
    pause
)
