#!/usr/bin/env python3
"""Example custom TRIPOSG_MV_CMD hook for ComfyUI API users (MIT).

Configure in your environment (or .triposg_studio_config.json):
  TRIPOSG_MV_CMD="python examples/comfyui_mv_hook.py"
  COMFYUI_URL="http://127.0.0.1:8188"
  COMFYUI_WORKFLOW_JSON="/path/to/your_multiview_api_workflow.json"

TripoSG Studio invokes this command with:
  --input <front.png> --out-dir <folder> --prompt "<text>" --seed <int>

Adapt `_patch_workflow()` below to match the node IDs in your exported ComfyUI
API workflow (Save Image outputs should be written as back.png / left.png / right.png).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict


def _upload_image(base_url: str, img_path: Path) -> str:
    boundary = "----TripoSGBoundary7f3a"
    img_bytes = img_path.read_bytes()
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="image"; filename="{img_path.name}"\r\n'
        "Content-Type: image/png\r\n\r\n"
    ).encode("utf-8") + img_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/upload/image",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))["name"]


def _patch_workflow(wf: Dict[str, Any], uploaded_name: str, prompt: str, seed: int) -> Dict[str, Any]:
    """Customize node matching for your ComfyUI API workflow JSON."""
    for _nid, node in wf.items():
        if not isinstance(node, dict):
            continue
        ct = str(node.get("class_type") or "")
        inputs = node.get("inputs") or {}
        if ct == "LoadImage" and "image" in inputs:
            inputs["image"] = uploaded_name
        if "seed" in inputs and isinstance(inputs["seed"], int):
            inputs["seed"] = int(seed)
        if ct == "CLIPTextEncode" and prompt and "negative" not in str(node.get("_meta", {}).get("title", "")).lower():
            if "text" in inputs:
                inputs["text"] = prompt
    return wf


def main() -> int:
    parser = argparse.ArgumentParser(description="ComfyUI API multi-view hook for TripoSG Studio")
    parser.add_argument("--input", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--prompt", default="")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    base_url = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
    wf_path = Path(os.environ.get("COMFYUI_WORKFLOW_JSON", "")).expanduser()
    if not wf_path.is_file():
        raise SystemExit(
            "Set COMFYUI_WORKFLOW_JSON to an exported ComfyUI API workflow JSON file."
        )

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    uploaded = _upload_image(base_url, Path(args.input))
    wf = _patch_workflow(json.loads(wf_path.read_text(encoding="utf-8")), uploaded, args.prompt, args.seed)

    req = urllib.request.Request(
        f"{base_url}/prompt",
        data=json.dumps({"prompt": wf}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        prompt_id = json.loads(r.read().decode("utf-8"))["prompt_id"]

    # Poll ComfyUI history until outputs are written
    deadline = time.time() + 300
    while time.time() < deadline:
        with urllib.request.urlopen(f"{base_url}/history/{prompt_id}", timeout=15) as r:
            hist = json.loads(r.read().decode("utf-8"))
        entry = hist.get(prompt_id)
        if entry and entry.get("outputs"):
            imgs = []
            for node_out in entry["outputs"].values():
                for im in node_out.get("images", []):
                    imgs.append(im)
            # Convention: output order [right, back, left] (or customize mapping here)
            slots = ["right", "back", "left"]
            for slot, im in zip(slots, imgs[:3]):
                fn = im["filename"]
                sub = im.get("subfolder", "")
                typ = im.get("type", "output")
                view_url = f"{base_url}/view?filename={fn}&subfolder={sub}&type={typ}"
                dst = out_dir / f"{slot}.png"
                with urllib.request.urlopen(view_url, timeout=30) as vr, open(dst, "wb") as f:
                    shutil.copyfileobj(vr, f)
            return 0
        time.sleep(1.5)
    raise SystemExit("Timed out waiting for ComfyUI outputs.")


if __name__ == "__main__":
    raise SystemExit(main())
