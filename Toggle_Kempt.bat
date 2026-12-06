@echo off
chcp 65001 >nul
cd /d "%~dp0"

python "%~dp0scripts\toggle_kempt.py"
ping 127.0.0.1 -n 2 >nul
exit /b 0
