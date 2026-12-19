#!/usr/bin/env python3
"""
download_weights.py
Downloads the MIT-licensed VAST-AI/TripoSG 1.5B weights (~8 GB) into TRIPOSG_WEIGHTS_DIR
(default: ./weights). Skips if all required safetensors files are already present.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
WEIGHTS_DIR = Path(os.environ.get("TRIPOSG_WEIGHTS_DIR") or (BASE_DIR / "weights")).resolve()
REPO_ID = os.environ.get("TRIPOSG_HF_REPO", "VAST-AI/TripoSG")
REQUIRED = (
    "model_index.json",
    "image_encoder_dinov2/model.safetensors",
    "transformer/diffusion_pytorch_model.safetensors",
    "vae/diffusion_pytorch_model.safetensors",
)


def main() -> int:
    if "--help" in sys.argv or "-h" in sys.argv:
        print("Usage: python download_weights.py")
        print(f"Downloads {REPO_ID} (MIT) into TRIPOSG_WEIGHTS_DIR (currently: {WEIGHTS_DIR})")
        return 0

    if all((WEIGHTS_DIR / rel).is_file() and (WEIGHTS_DIR / rel).stat().st_size > 0 for rel in REQUIRED):
        print(f"[OK] TripoSG weights already present in {WEIGHTS_DIR}")
        return 0

    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print("[ERROR] huggingface_hub is not installed. Run: pip install -r requirements.txt", file=sys.stderr)
        return 1

    WEIGHTS_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[INFO] Downloading {REPO_ID} (~8 GB, MIT license) -> {WEIGHTS_DIR} ...")
    snapshot_download(
        repo_id=REPO_ID,
        local_dir=str(WEIGHTS_DIR),
        local_dir_use_symlinks=False,
        ignore_patterns=["*.md", "assets/*", "examples/*"],
    )
    print(f"[OK] Weights downloaded to {WEIGHTS_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
