@echo off
cd /d "%~dp0"
title TripoSG Studio - Setup Wizard

where python >nul 2>nul
if errorlevel 1 (
    echo ================================================================
    echo   Python 3.10 - 3.13 is required to install TripoSG Studio.
    echo   Download from: https://www.python.org/downloads/
    echo   ^(Be sure to check "Add Python to PATH" during install.^)
    echo ================================================================
    pause
    exit /b 1
)

python "%~dp0setup_wizard.py" %*
if errorlevel 1 pause
