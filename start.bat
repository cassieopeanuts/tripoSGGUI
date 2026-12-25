@echo off
title TripoSG Studio - Local Image to 3D
cd /d "%~dp0"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if defined TRIPOSG_VENV_PYTHON if exist "%TRIPOSG_VENV_PYTHON%" set "PY=%TRIPOSG_VENV_PYTHON%"
echo ================================================================
echo   TripoSG Studio - Local Image to 3D (MIT / Offline)
echo ================================================================
echo   Starting local server at http://127.0.0.1:8765 ...
echo   Close this window to stop the server.
echo.
"%PY%" server.py --replace %*
pause
