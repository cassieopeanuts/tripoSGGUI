@echo off
cd /d "%~dp0"

if /i "%~1"=="--console" (
    set "PY=python"
    if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
    if defined TRIPOSG_VENV_PYTHON if exist "%TRIPOSG_VENV_PYTHON%" set "PY=%TRIPOSG_VENV_PYTHON%"
    "%PY%" server.py --replace
    pause
    exit /b
)

set "PYW=pythonw"
if exist ".venv\Scripts\pythonw.exe" set "PYW=.venv\Scripts\pythonw.exe"
where "%PYW%" >nul 2>nul
if errorlevel 1 (
    python "%~dp0launcher.py" %*
    exit /b
)
start "" "%PYW%" "%~dp0launcher.py" %*
