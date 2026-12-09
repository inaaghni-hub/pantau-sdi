@echo off
REM Jalankan Pantau SDI dari folder ini (cerminan start.sh untuk Windows).
cd /d "%~dp0"
if not "%PANTAU_PORT%"=="" goto jalan
set PANTAU_PORT=8791
:jalan
python app.py
