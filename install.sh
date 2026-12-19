#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "================================================================"
echo "  TripoSG Studio - Universal Installer (Linux / macOS)"
echo "================================================================"

BACKEND="${1:-auto}"
if [[ "$BACKEND" == "auto" ]]; then
  if [[ "$(uname -s)" == "Darwin" ]]; then
    BACKEND="mps"
  elif command -v nvidia-smi >/dev/null 2>&1; then
    BACKEND="cuda"
  elif command -v rocminfo >/dev/null 2>&1; then
    BACKEND="rocm"
  else
    BACKEND="cpu"
  fi
fi

echo "[1/4] Creating virtual environment (.venv) for backend: $BACKEND"
PY_BIN="$(command -v python3 || command -v python)"
if [[ ! -x ".venv/bin/python" ]]; then
  "$PY_BIN" -m venv .venv
fi

VPY=".venv/bin/python"
"$VPY" -m pip install --upgrade pip

echo "[2/4] Installing PyTorch for $BACKEND ..."
case "$BACKEND" in
  cuda) "$VPY" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu124 ;;
  rocm) "$VPY" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/rocm6.2 ;;
  xpu)  "$VPY" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/xpu ;;
  mps)  "$VPY" -m pip install torch torchvision ;;
  cpu)  "$VPY" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu ;;
  *)    echo "[ERROR] Unknown backend '$BACKEND' (use: cuda|rocm|xpu|mps|cpu)"; exit 1 ;;
esac

echo "[3/4] Installing TripoSG Studio dependencies ..."
"$VPY" -m pip install -r requirements.txt

echo "[4/4] Downloading MIT VAST-AI/TripoSG weights (~8 GB) ..."
echo "      (Export TRIPOSG_WEIGHTS_DIR=/path/to/ssd to store weights elsewhere.)"
"$VPY" download_weights.py

echo ""
echo "================================================================"
echo "  Done! Run ./start.sh to launch TripoSG Studio."
echo "  Note: Install Blender 4.2+ / 5.x for baking, rigging & animation."
echo "================================================================"
