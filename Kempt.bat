@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PYTHON_EXE=C:\Users\pikfi\AppData\Local\Programs\Python\Python311\pythonw.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=pythonw.exe"

start "" "%PYTHON_EXE%" -m kempt gui
exit /b 0
