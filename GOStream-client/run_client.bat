@echo off
title GOStream Media Client
cd /d "%~dp0"
python main.py
if errorlevel 1 (
    echo.
    echo [ERROR] Gagal menjalankan GOStream Client. Pastikan sudah menjalankan install_dependencies.bat
    pause
)
