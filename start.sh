#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

PY="python3"
if [[ -x ".venv/bin/python" ]]; then
  PY=".venv/bin/python"
fi
if [[ -n "${TRIPOSG_VENV_PYTHON:-}" && -x "${TRIPOSG_VENV_PYTHON}" ]]; then
  PY="${TRIPOSG_VENV_PYTHON}"
fi

echo "================================================================"
echo "  TripoSG Studio - Local Image to 3D (MIT / Offline)"
echo "================================================================"
echo "  Starting local server at http://127.0.0.1:8765 ..."
echo "  Press Ctrl+C to stop the server."
echo ""
export PYTORCH_ENABLE_MPS_FALLBACK="${PYTORCH_ENABLE_MPS_FALLBACK:-1}"
exec "$PY" server.py --replace "$@"
