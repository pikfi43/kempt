@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PYTHON_EXE="
for %%P in (
    "%~dp0.venv\Scripts\pythonw.exe"
    "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
    "%LOCALAPPDATA%\Programs\Python\Python311\pythonw.exe"
) do (
    if not defined PYTHON_EXE if exist %%P set "PYTHON_EXE=%%~P"
)
if not defined PYTHON_EXE (
    for /f "delims=" %%I in ('where pythonw.exe 2^>nul') do (
        if not defined PYTHON_EXE set "PYTHON_EXE=%%I"
    )
)
if not defined PYTHON_EXE set "PYTHON_EXE=pythonw.exe"

start "" "%PYTHON_EXE%" -m kempt gui
exit /b 0
