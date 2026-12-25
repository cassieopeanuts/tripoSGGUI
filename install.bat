@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"
title TripoSG Studio - Installer

echo ================================================================
echo   TripoSG Studio - Universal Installer (Windows)
echo ================================================================
echo.

set "BACKEND=%~1"
set "HAS_NV=0"
set "HAS_INTEL=0"
set "NV_VRAM_MB=0"
set "DEFAULT_CHOICE=3"
set "DEFAULT_BACKEND=cpu"

echo Detected GPUs:
for /f "usebackq delims=" %%G in (`powershell -NoProfile -Command "foreach ($g in (Get-CimInstance Win32_VideoController)) { if ($g.Name -notlike '*Basic*' -and $g.Name -notlike '*Remote*' -and $g.Name -notlike '*Virtual*') { '  - ' + $g.Name } }"`) do (
    echo %%G
    echo %%G | findstr /i /c:"NVIDIA" >nul && set "HAS_NV=1"
    echo %%G | findstr /i /c:"Intel" | findstr /i /c:"Arc" >nul && set "HAS_INTEL=1"
)
where nvidia-smi >nul 2>nul
if !errorlevel!==0 (
    set "HAS_NV=1"
    for /f "usebackq tokens=1 delims=," %%M in (`nvidia-smi --query-gpu=memory.total --format=csv^,noheader^,nounits 2^>nul`) do (
        set /a "NV_VRAM_MB=%%M" 2>nul
    )
    if !NV_VRAM_MB! GTR 0 echo   ^(NVIDIA VRAM reported by nvidia-smi: !NV_VRAM_MB! MiB^)
)
echo.

if "%BACKEND%"=="" (
    if "!HAS_NV!"=="1" if "!HAS_INTEL!"=="1" (
        if !NV_VRAM_MB! LSS 8000 (
            set "DEFAULT_CHOICE=2"
            set "DEFAULT_BACKEND=xpu"
            echo [TIP] Both NVIDIA ^(!NV_VRAM_MB! MiB^) and Intel Arc detected.
            echo       TripoSG 1.5B needs 8 GB+ VRAM, so Intel Arc XPU is recommended.
            echo.
        ) else (
            set "DEFAULT_CHOICE=1"
            set "DEFAULT_BACKEND=cuda"
        )
    ) else if "!HAS_NV!"=="1" (
        set "DEFAULT_CHOICE=1"
        set "DEFAULT_BACKEND=cuda"
    ) else if "!HAS_INTEL!"=="1" (
        set "DEFAULT_CHOICE=2"
        set "DEFAULT_BACKEND=xpu"
    )

    echo Select your PyTorch backend:
    echo   [1] NVIDIA CUDA ^(cu124^)
    echo   [2] Intel Arc XPU
    echo   [3] CPU only ^(slow fallback^)
    set /p "CHOICE=Choice [1-3, Enter for !DEFAULT_CHOICE! (!DEFAULT_BACKEND!)]: "
    if "!CHOICE!"=="" set "CHOICE=!DEFAULT_CHOICE!"
    if "!CHOICE!"=="1" set "BACKEND=cuda"
    if "!CHOICE!"=="2" set "BACKEND=xpu"
    if "!CHOICE!"=="3" set "BACKEND=cpu"
)
if "%BACKEND%"=="" set "BACKEND=cpu"

echo.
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
set "CUR_BACKEND=none"
"%VPY%" -c "import importlib.util; s=importlib.util.find_spec('torch'); t=__import__('torch') if s else None; print('none' if not t else ('xpu' if '+xpu' in t.__version__ else ('cuda' if t.version.cuda else 'cpu')))" > "%TEMP%\_tsg_bk.txt" 2>nul
if exist "%TEMP%\_tsg_bk.txt" (
    set /p "CUR_BACKEND="<"%TEMP%\_tsg_bk.txt"
    del /q "%TEMP%\_tsg_bk.txt" >nul 2>nul
)
if /i not "!CUR_BACKEND!"=="none" if /i not "!CUR_BACKEND!"=="%BACKEND%" (
    echo       Switching PyTorch backend from !CUR_BACKEND! to %BACKEND% ...
    "%VPY%" -m pip uninstall -y torch torchvision
)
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
