@echo off
title GoStream-server - Install Dependencies
echo ==========================================================
echo   GoStream-server - Instalasi Dependensi Windows
echo ==========================================================
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python tidak ditemukan! Install Python 3.10 - 3.13 dari https://www.python.org
    echo Pastikan centang "Add Python to PATH" saat instalasi.
    pause
    exit /b 1
)
pip install --upgrade pip
pip install -r requirements.txt
echo.
echo Instalasi selesai! Jalankan run_server.bat untuk membuka GoStream Server.
pause
