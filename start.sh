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

export PYTORCH_ENABLE_MPS_FALLBACK="${PYTORCH_ENABLE_MPS_FALLBACK:-1}"
if [[ "${1:-}" == "--console" ]]; then
  shift
  exec "$PY" server.py --replace "$@"
fi
exec "$PY" launcher.py "$@"
