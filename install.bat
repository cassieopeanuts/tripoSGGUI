@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"
title TripoSG Studio - Installer

echo ================================================================
echo   TripoSG Studio - Universal Installer (Windows)
echo ================================================================
echo.

set "BACKEND=%~1"
if "%BACKEND%"=="" (
    where nvidia-smi >nul 2>nul
    if !errorlevel!==0 (
        set "BACKEND=cuda"
    ) else (
        echo Select your PyTorch backend:
        echo   [1] NVIDIA CUDA ^(cu124^)
        echo   [2] Intel Arc XPU
        echo   [3] CPU only ^(slow fallback^)
        set /p "CHOICE=Choice [1-3]: "
        if "!CHOICE!"=="1" set "BACKEND=cuda"
        if "!CHOICE!"=="2" set "BACKEND=xpu"
        if "!CHOICE!"=="3" set "BACKEND=cpu"
    )
)
if "%BACKEND%"=="" set "BACKEND=cpu"

echo [1/4] Creating virtual environment (.venv) for backend: %BACKEND%
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create venv. Make sure Python 3.10-3.13 is on PATH.
        pause
        exit /b 1
    )
)

set "VPY=.venv\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip

echo [2/4] Installing PyTorch for %BACKEND% ...
if /i "%BACKEND%"=="cuda" (
    "%VPY%" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu124
) else if /i "%BACKEND%"=="xpu" (
    "%VPY%" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/xpu
) else (
    "%VPY%" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
)
if errorlevel 1 (
    echo [ERROR] PyTorch install failed for backend %BACKEND%.
    pause
    exit /b 1
)

echo [3/4] Installing TripoSG Studio dependencies ...
"%VPY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] requirements.txt installation failed.
    pause
    exit /b 1
)

echo [4/4] Downloading MIT VAST-AI/TripoSG weights (~8 GB) ...
echo       ^(Set TRIPOSG_WEIGHTS_DIR env var first to store weights on an SSD.^)
"%VPY%" download_weights.py

echo.
echo ================================================================
echo   Done! Run start.bat to launch TripoSG Studio.
echo   Note: Install Blender 4.2+ / 5.x for baking, rigging ^& animation.
echo ================================================================
pause
