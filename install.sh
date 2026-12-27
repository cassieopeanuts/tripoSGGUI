#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

PY_BIN="$(command -v python3 || command -v python || true)"
if [[ -z "$PY_BIN" ]]; then
  echo "================================================================"
  echo "  Python 3.10 - 3.13 is required to install TripoSG Studio."
  if [[ "$(uname -s)" == "Darwin" ]]; then
    echo "  Install via: brew install python@3.12   (or https://www.python.org)"
  else
    echo "  Install python3 and python3-venv via your package manager."
  fi
  echo "================================================================"
  exit 1
fi

export PYTORCH_ENABLE_MPS_FALLBACK="${PYTORCH_ENABLE_MPS_FALLBACK:-1}"
exec "$PY_BIN" setup_wizard.py "$@"
