#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "================================================================"
echo "  TripoSG Studio - Universal Installer (Linux / macOS)"
echo "================================================================"

BACKEND="${1:-auto}"
if [[ "$BACKEND" == "auto" ]]; then
  HAS_NV=0
  HAS_INTEL=0
  HAS_ROCM=0
  NV_VRAM_MB=0
  if [[ "$(uname -s)" == "Darwin" ]]; then
    ARCH="$(uname -m)"
    CHIP="$(sysctl -n machdep.cpu.brand_string 2>/dev/null || echo 'Mac')"
    RAM_BYTES="$(sysctl -n hw.memsize 2>/dev/null || echo 0)"
    RAM_GB=$(( RAM_BYTES / 1073741824 ))
    echo "Detected macOS ($ARCH): $CHIP (${RAM_GB} GB unified RAM)"
    if [[ "$ARCH" == "arm64" ]]; then
      BACKEND="mps"
      if [[ "$RAM_GB" -gt 0 && "$RAM_GB" -lt 16 ]]; then
        echo "[TIP] <16 GB unified memory detected; TripoSG 1.5B may swap heavily."
        echo "      Closing heavy apps and using octree=8 is recommended."
      fi
    elif [[ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" == "1" ]]; then
      echo "[WARNING] You are running an x86_64 Rosetta terminal on Apple Silicon!"
      echo "          Metal (MPS) requires native arm64 Python. Re-run with:"
      echo "            arch -arm64 ./install.sh mps"
      BACKEND="mps"
    else
      echo "[TIP] Intel Mac detected (no Apple Silicon MPS); defaulting to CPU."
      BACKEND="cpu"
    fi
  else
    if command -v nvidia-smi >/dev/null 2>&1; then
      HAS_NV=1
      NV_VRAM_MB="$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | head -n1 | tr -dc '0-9' || echo 0)"
      echo "Detected NVIDIA GPU (VRAM: ${NV_VRAM_MB:-?} MiB)"
    fi
    if command -v lspci >/dev/null 2>&1 && lspci | grep -qiE "Intel.*(Arc|Battlemage|DG2)"; then
      HAS_INTEL=1
      echo "Detected Intel Arc GPU"
    fi
    if command -v rocminfo >/dev/null 2>&1; then
      HAS_ROCM=1
      echo "Detected AMD ROCm GPU"
    fi

    DEFAULT_BACKEND="cpu"
    if [[ "$HAS_NV" == "1" && "$HAS_INTEL" == "1" && "${NV_VRAM_MB:-0}" -lt 8000 ]]; then
      DEFAULT_BACKEND="xpu"
      echo "[TIP] Both NVIDIA (${NV_VRAM_MB} MiB) and Intel Arc detected; XPU is recommended (TripoSG needs 8 GB+ VRAM)."
    elif [[ "$HAS_NV" == "1" ]]; then
      DEFAULT_BACKEND="cuda"
    elif [[ "$HAS_INTEL" == "1" ]]; then
      DEFAULT_BACKEND="xpu"
    elif [[ "$HAS_ROCM" == "1" ]]; then
      DEFAULT_BACKEND="rocm"
    fi

    if [[ -t 0 ]]; then
      echo ""
      echo "Select your PyTorch backend:"
      echo "  [1] NVIDIA CUDA (cu124)"
      echo "  [2] Intel Arc XPU"
      echo "  [3] AMD ROCm (rocm6.2)"
      echo "  [4] CPU only (slow fallback)"
      read -r -p "Choice [1-4, Enter for ${DEFAULT_BACKEND}]: " CHOICE
      case "${CHOICE:-}" in
        1) BACKEND="cuda" ;;
        2) BACKEND="xpu" ;;
        3) BACKEND="rocm" ;;
        4) BACKEND="cpu" ;;
        "") BACKEND="$DEFAULT_BACKEND" ;;
        *) BACKEND="$DEFAULT_BACKEND" ;;
      esac
    else
      BACKEND="$DEFAULT_BACKEND"
    fi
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
CUR_BACKEND="$("$VPY" -c "import importlib.util; s=importlib.util.find_spec('torch'); t=__import__('torch') if s else None; print('none' if not t else ('xpu' if '+xpu' in t.__version__ else ('rocm' if getattr(t.version,'hip',None) else ('cuda' if t.version.cuda else ('mps' if (hasattr(t,'backends') and hasattr(t.backends,'mps') and t.backends.mps.is_available()) else 'cpu')))))" 2>/dev/null || echo none)"
if [[ "$CUR_BACKEND" != "none" && "$CUR_BACKEND" != "$BACKEND" ]]; then
  echo "      Switching PyTorch backend from $CUR_BACKEND to $BACKEND ..."
  "$VPY" -m pip uninstall -y torch torchvision
fi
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
if [[ "$(uname -s)" == "Darwin" ]]; then
  echo "  Blender: install via 'brew install --cask blender' or blender.org (4.2+/5.x)."
else
  echo "  Note: Install Blender 4.2+ / 5.x for baking, rigging & animation."
fi
echo "================================================================"
