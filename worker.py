#!/usr/bin/env python3
"""
worker.py
Standalone cross-GPU TripoSG (1.5B, MIT) inference worker for TripoSG Studio.

Supports:
  - NVIDIA CUDA & AMD ROCm (device="cuda")
  - Intel Arc XPU (device="xpu")
  - Apple Silicon MPS (device="mps")
  - CPU fallback (device="cpu", auto fp32)

Modes:
  - --mode doctor   : Reports installed backend, VRAM, weights status, and package versions
  - --mode generate : One-shot single image -> .glb generation
  - --mode serve    : Persistent warm GPU daemon speaking JSON lines over stdin/stdout
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

BASE_DIR = Path(__file__).resolve().parent
WEIGHTS_DIR = Path(os.environ.get("TRIPOSG_WEIGHTS_DIR") or (BASE_DIR / "weights")).resolve()

os.environ.setdefault("HF_HOME", str(BASE_DIR / ".hf_cache"))
os.environ.setdefault("U2NET_HOME", str(BASE_DIR / ".u2net_cache"))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
# Enable CPU fallback for any PyTorch op not yet implemented on Apple Silicon Metal (MPS).
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
if os.environ.get("SSL_CERT_FILE") and not os.environ.get("REQUESTS_CA_BUNDLE"):
    os.environ["REQUESTS_CA_BUNDLE"] = os.environ["SSL_CERT_FILE"]

EVENT_PREFIX = "__TRIPOSG_EVENT__:"
REQUIRED_WEIGHTS = (
    "model_index.json",
    "image_encoder_dinov2/model.safetensors",
    "transformer/diffusion_pytorch_model.safetensors",
    "vae/diffusion_pytorch_model.safetensors",
)


def _check_weights() -> Tuple[bool, Dict[str, Any]]:
    details: Dict[str, Any] = {}
    all_ok = True
    for rel in REQUIRED_WEIGHTS:
        p = WEIGHTS_DIR / rel
        ok = p.is_file() and p.stat().st_size > 0
        details[rel] = {"exists": ok, "bytes": p.stat().st_size if p.is_file() else 0}
        if not ok:
            all_ok = False
    return all_ok, details


def _mps_available() -> bool:
    import torch

    return bool(hasattr(torch, "backends") and hasattr(torch.backends, "mps") and torch.backends.mps.is_available())


def _pick_device(req: str) -> str:
    import torch

    r = (req or "auto").lower()
    if r == "auto":
        if torch.cuda.is_available():
            return "cuda"
        if hasattr(torch, "xpu") and torch.xpu.is_available():
            return "xpu"
        if _mps_available():
            return "mps"
        return "cpu"
    return r


def _pick_dtype(req: str, device: str) -> Tuple[Any, str]:
    import torch

    r = (req or "auto").lower()
    if r == "auto":
        r = "fp32" if device == "cpu" else "fp16"
    if device == "cpu" and r == "fp16":
        r = "fp32"
    dtype_map = {"fp16": torch.float16, "bf16": torch.bfloat16, "fp32": torch.float32}
    return dtype_map[r], r


def _empty_cache(device: str) -> None:
    import torch

    try:
        if device == "cuda" and torch.cuda.is_available():
            torch.cuda.empty_cache()
        elif device == "xpu" and hasattr(torch, "xpu") and torch.xpu.is_available():
            torch.xpu.empty_cache()
        elif device == "mps" and _mps_available():
            torch.mps.empty_cache()
    except Exception:
        pass


def _apple_silicon_info() -> Tuple[Optional[str], float]:
    """Return (chip_brand, unified_ram_mb) on macOS Apple Silicon, else (None, 0.0)."""
    if sys.platform != "darwin":
        return None, 0.0
    chip: Optional[str] = None
    ram_mb = 0.0
    try:
        import subprocess
        out = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=2).strip()
        if out:
            chip = out
    except Exception:
        pass
    try:
        import subprocess
        raw = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=2).strip()
        if raw.isdigit():
            ram_mb = round(int(raw) / (1024 * 1024), 1)
    except Exception:
        try:
            ram_mb = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 * 1024), 1)
        except Exception:
            pass
    return chip, ram_mb


def _peak_vram_mb(device: str) -> float:
    import torch

    try:
        if device == "cuda" and torch.cuda.is_available():
            return round(torch.cuda.max_memory_allocated() / (1024 * 1024), 1)
        if device == "xpu" and hasattr(torch, "xpu") and torch.xpu.is_available():
            return round(torch.xpu.max_memory_allocated() / (1024 * 1024), 1)
        if device == "mps" and _mps_available():
            if hasattr(torch.mps, "driver_allocated_memory"):
                return round(torch.mps.driver_allocated_memory() / (1024 * 1024), 1)
            if hasattr(torch.mps, "current_allocated_memory"):
                return round(torch.mps.current_allocated_memory() / (1024 * 1024), 1)
    except Exception:
        pass
    return 0.0


def _reset_peak(device: str) -> None:
    import torch

    try:
        if device == "cuda" and torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()
        elif device == "xpu" and hasattr(torch, "xpu") and torch.xpu.is_available():
            torch.xpu.reset_peak_memory_stats()
    except Exception:
        pass


def _emit_event(payload: Dict[str, Any]) -> None:
    print(EVENT_PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)


def cmd_doctor(req_device: str = "auto") -> int:
    import torch

    cuda_avail = bool(torch.cuda.is_available())
    cuda_name = torch.cuda.get_device_name(0) if cuda_avail else None
    cuda_mem_mb = 0.0
    is_rocm = bool(getattr(torch.version, "hip", None))
    if cuda_avail:
        try:
            cuda_mem_mb = round(torch.cuda.get_device_properties(0).total_memory / (1024 * 1024), 1)
        except Exception:
            pass

    xpu_avail = bool(hasattr(torch, "xpu") and torch.xpu.is_available())
    xpu_name = torch.xpu.get_device_name(0) if xpu_avail else None
    xpu_mem_mb = 0.0
    if xpu_avail:
        try:
            xpu_mem_mb = round(torch.xpu.get_device_properties(0).total_memory / (1024 * 1024), 1)
        except Exception:
            pass

    mps_avail = _mps_available()
    mps_chip, mps_mem_mb = _apple_silicon_info() if mps_avail else (None, 0.0)
    active_dev = _pick_device(req_device)
    weights_ok, weights_detail = _check_weights()
    repo_ok = (BASE_DIR / "triposg" / "pipelines" / "pipeline_triposg.py").is_file()

    def _ver(mod: str) -> Any:
        try:
            from importlib.metadata import version as _pkg_version
            return _pkg_version(mod)
        except Exception:
            return None

    report = {
        "python": sys.executable,
        "torch": torch.__version__,
        "active_device": active_dev,
        "is_rocm": is_rocm,
        "cuda_available": cuda_avail,
        "cuda_device": cuda_name,
        "cuda_memory_mb": cuda_mem_mb,
        "xpu_available": xpu_avail,
        "xpu_device": xpu_name,
        "xpu_memory_mb": xpu_mem_mb,
        "mps_available": mps_avail,
        "mps_device": mps_chip,
        "mps_memory_mb": mps_mem_mb,
        "diffusers": _ver("diffusers"),
        "transformers": _ver("transformers"),
        "rembg_ready": _ver("rembg") is not None,
        "repo_ready": repo_ok,
        "weights_dir": str(WEIGHTS_DIR),
        "weights_ready": weights_ok,
        "weights_detail": weights_detail,
        "license": "MIT",
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if (repo_ok and weights_ok) else 1


def _preprocess_image(image_path: Path, bg_remove: str, size: int = 512) -> Tuple[Any, str]:
    import numpy as np
    from PIL import Image

    img = Image.open(image_path).convert("RGBA")
    alpha = np.asarray(img.getchannel("A"))
    has_meaningful_alpha = float((alpha < 250).mean()) >= 0.01

    used_bg = "none"
    # Fast, offline MIT-clean flat backdrop cutout (white / neutral / chroma-key) before
    # touching rembg — skips downloading 977 MB ONNX models and finishes in ~0.03s!
    if bg_remove == "auto" and not has_meaningful_alpha:
        try:
            from baker import _extract_fg_mask

            rgb_arr, fg_mask, fg_info = _extract_fg_mask(image_path, remove_holes=True, erode_px=1, return_info=True)
            fg_ratio = float(fg_info.get("fg_ratio", 1.0))
            if fg_info.get("bg_mode") in ("white", "chroma", "neutral") and 0.05 <= fg_ratio <= 0.96:
                rgba = np.dstack([rgb_arr, (fg_mask.astype(np.uint8) * 255)])
                img = Image.fromarray(rgba, mode="RGBA")
                alpha = np.asarray(img.getchannel("A"))
                has_meaningful_alpha = True
                used_bg = f"auto_{fg_info['bg_mode']}"
        except Exception:
            pass

    if bg_remove == "rembg" or (bg_remove == "auto" and not has_meaningful_alpha):
        from rembg import new_session, remove as rembg_remove

        # Explicitly use Apache-2.0 u2net (never rembg's newer non-commercial bria-rmbg-2.0 default!)
        try:
            session = new_session("u2net")
            img = rembg_remove(img, session=session)
        except Exception:
            img = rembg_remove(img)
        if not isinstance(img, Image.Image):
            img = Image.fromarray(img)
        img = img.convert("RGBA")
        alpha = np.asarray(img.getchannel("A"))
        has_meaningful_alpha = float((alpha < 250).mean()) >= 0.01
        used_bg = "rembg_u2net"
    elif has_meaningful_alpha and used_bg == "none":
        used_bg = "input_alpha"

    if has_meaningful_alpha:
        ys, xs = np.nonzero(alpha > 15)
        if len(xs) > 0 and len(ys) > 0:
            x0, x1 = int(xs.min()), int(xs.max()) + 1
            y0, y1 = int(ys.min()), int(ys.max()) + 1
            img = img.crop((x0, y0, x1, y1))

    w, h = img.size
    max_side = max(w, h)
    canvas_side = max(1, int(round(max_side * 1.2)))
    canvas = Image.new("RGBA", (canvas_side, canvas_side), (255, 255, 255, 255))
    ox = (canvas_side - w) // 2
    oy = (canvas_side - h) // 2
    canvas.paste(img, (ox, oy), img if has_meaningful_alpha else None)
    rgb = canvas.convert("RGB").resize((size, size), Image.Resampling.LANCZOS)
    return rgb, used_bg


def _load_pipeline(device: str, dtype: Any, dtype_name: str) -> Tuple[Any, float]:
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))

    t_load0 = time.time()
    print("[TRIPOSG] Importing pipeline...", flush=True)
    from triposg.pipelines.pipeline_triposg import TripoSGPipeline

    print(f"[TRIPOSG] Loading weights ({dtype_name}, low_cpu_mem_usage)...", flush=True)
    try:
        pipe = TripoSGPipeline.from_pretrained(
            str(WEIGHTS_DIR),
            local_files_only=True,
            torch_dtype=dtype,
            low_cpu_mem_usage=True,
        )
    except TypeError:
        pipe = TripoSGPipeline.from_pretrained(
            str(WEIGHTS_DIR),
            local_files_only=True,
            torch_dtype=dtype,
        )

    print(f"[TRIPOSG] Moving pipeline to {device}...", flush=True)
    pipe = pipe.to(device, dtype)
    load_s = time.time() - t_load0
    print(f"[TRIPOSG] Loaded pipeline in {load_s:.1f}s", flush=True)
    return pipe, load_s


def _get_device_vram_mb(device: str) -> float:
    try:
        import torch

        if device == "cuda" and torch.cuda.is_available():
            return float(torch.cuda.get_device_properties(0).total_memory) / (1024.0 * 1024.0)
        if device == "xpu" and hasattr(torch, "xpu") and torch.xpu.is_available():
            return float(torch.xpu.get_device_properties(0).total_memory) / (1024.0 * 1024.0)
        if device == "mps":
            info = _apple_silicon_info()
            return float(info.get("mps_memory_mb") or 0.0)
    except Exception:
        pass
    return 0.0


def _compute_dense_depth(octree_depth: int, vram_mb: float) -> int:
    """Match upstream TripoSG dense=8 for octree>=9 on >=10GB VRAM; stay at 7 on tighter GPUs."""
    if octree_depth <= 7:
        return octree_depth
    if octree_depth == 8:
        return 7
    if vram_mb >= 10000.0 or vram_mb <= 0.0:
        return 8
    return 7


def _run_inference(
    pipe: Any,
    cfg: Dict[str, Any],
    device: str,
    dtype_name: str,
    load_s: float = 0.0,
) -> Dict[str, Any]:
    import numpy as np
    import torch

    image_path = Path(str(cfg["image"])).resolve()
    if not image_path.is_file():
        raise FileNotFoundError(f"Input image not found: {image_path}")

    out_path = Path(str(cfg["out"])).resolve()
    steps = int(cfg.get("steps", 35))
    guidance_scale = float(cfg.get("guidance_scale", 7.0))
    seed = int(cfg.get("seed", 42))
    octree_depth = int(cfg.get("octree_depth", 8))
    if octree_depth not in (7, 8, 9, 10):
        octree_depth = 8
    decoder = str(cfg.get("decoder", "hierarchical"))
    bg_remove = str(cfg.get("bg_remove", "auto"))
    save_preprocessed = cfg.get("save_preprocessed")

    vram_mb = _get_device_vram_mb(device)
    dense_depth = _compute_dense_depth(octree_depth, vram_mb)
    if octree_depth == 10:
        print(
            "[TRIPOSG] Warning: octree=10 (1024^3 experimental) produces very large meshes & high RAM/VRAM usage.",
            flush=True,
        )

    t_start = time.time()
    prep_img, bg_mode = _preprocess_image(image_path, bg_remove, size=512)
    if save_preprocessed:
        pp = Path(str(save_preprocessed)).resolve()
        pp.parent.mkdir(parents=True, exist_ok=True)
        prep_img.save(pp)

    print(
        f"[TRIPOSG] device={device} dtype={dtype_name} steps={steps} "
        f"cfg={guidance_scale} octree={octree_depth} (dense={dense_depth}) decoder={decoder} bg={bg_mode}",
        flush=True,
    )

    _reset_peak(device)
    try:
        generator = torch.Generator(device=device).manual_seed(seed)
    except Exception:
        generator = torch.Generator().manual_seed(seed)

    t_inf0 = time.time()
    with torch.inference_mode():
        result = pipe(
            image=prep_img,
            generator=generator,
            num_inference_steps=steps,
            guidance_scale=guidance_scale,
            use_flash_decoder=(decoder == "flash"),
            dense_octree_depth=dense_depth,
            hierarchical_octree_depth=octree_depth,
            flash_octree_depth=octree_depth,
            return_dict=True,
        )
    inf_s = time.time() - t_inf0

    mesh = result.meshes[0]
    verts = np.asarray(mesh.vertices)
    faces = np.asarray(mesh.faces)
    if verts.size == 0 or faces.size == 0:
        _empty_cache(device)
        gc.collect()
        raise RuntimeError("TripoSG produced an empty mesh.")
    if not np.isfinite(verts).all():
        _empty_cache(device)
        gc.collect()
        raise RuntimeError("TripoSG produced non-finite (NaN/Inf) vertices.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(str(out_path))
    peak_mb = _peak_vram_mb(device)
    total_s = time.time() - t_start
    _empty_cache(device)
    gc.collect()

    return {
        "status": "OK",
        "out": str(out_path),
        "bytes": out_path.stat().st_size,
        "vertices": int(len(verts)),
        "faces": int(len(faces)),
        "device": device,
        "dtype": dtype_name,
        "bg_mode": bg_mode,
        "load_seconds": round(load_s, 2),
        "inference_seconds": round(inf_s, 2),
        "total_seconds": round(total_s, 2),
        "peak_vram_mb": peak_mb,
        "license": "MIT",
    }


def cmd_generate(args: argparse.Namespace) -> int:
    weights_ok, _ = _check_weights()
    if not weights_ok:
        print(f"[ERROR] TripoSG weights missing in {WEIGHTS_DIR}. Run: python download_weights.py", file=sys.stderr)
        return 1

    device = _pick_device(args.device)
    dtype, dtype_name = _pick_dtype(args.dtype, device)

    try:
        pipe, load_s = _load_pipeline(device, dtype, dtype_name)
        summary = _run_inference(
            pipe,
            {
                "image": args.image,
                "out": args.out,
                "steps": args.steps,
                "guidance_scale": args.guidance_scale,
                "seed": args.seed,
                "octree_depth": args.octree_depth,
                "decoder": args.decoder,
                "bg_remove": args.bg_remove,
                "save_preprocessed": args.save_preprocessed,
            },
            device,
            dtype_name,
            load_s=load_s,
        )
    except Exception as e:
        print(f"[ERROR] {e}", file=sys.stderr, flush=True)
        _empty_cache(device)
        gc.collect()
        return 1

    print("TRIPOSG_RESULT_JSON=" + json.dumps(summary, ensure_ascii=False), flush=True)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    weights_ok, _ = _check_weights()
    if not weights_ok:
        _emit_event({"ok": False, "error": f"TripoSG weights missing in {WEIGHTS_DIR}. Run download_weights.py."})
        return 1

    device = _pick_device(args.device)
    dtype, dtype_name = _pick_dtype(args.dtype, device)
    pipe: Optional[Any] = None

    print(f"[TRIPOSG] Warm server ready (device={device}, dtype={dtype_name})", flush=True)
    _emit_event({"ok": True, "ready": True, "loaded": False, "device": device, "dtype": dtype_name})

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as e:
            _emit_event({"ok": False, "error": f"Invalid JSON request: {e}"})
            continue

        cmd = str(req.get("cmd") or "").lower()
        if cmd == "ping":
            _emit_event({"ok": True, "loaded": pipe is not None, "device": device, "dtype": dtype_name})
        elif cmd == "unload":
            if pipe is not None:
                del pipe
                pipe = None
                gc.collect()
                _empty_cache(device)
                print("[TRIPOSG] Unloaded pipeline and freed VRAM.", flush=True)
            _emit_event({"ok": True, "loaded": False, "device": device})
        elif cmd == "quit":
            if pipe is not None:
                del pipe
                pipe = None
                gc.collect()
                _empty_cache(device)
            _emit_event({"ok": True, "bye": True})
            return 0
        elif cmd == "generate":
            try:
                load_s = 0.0
                if pipe is None:
                    pipe, load_s = _load_pipeline(device, dtype, dtype_name)
                else:
                    print(f"[TRIPOSG] Using warm pipeline on {device}", flush=True)
                summary = _run_inference(pipe, req, device, dtype_name, load_s=load_s)
                print("TRIPOSG_RESULT_JSON=" + json.dumps(summary, ensure_ascii=False), flush=True)
                _emit_event({"ok": True, "loaded": True, "summary": summary})
            except Exception as e:
                print(f"[ERROR] {e}", file=sys.stderr, flush=True)
                _empty_cache(device)
                gc.collect()
                _emit_event({"ok": False, "loaded": pipe is not None, "error": str(e)})
        else:
            _emit_event({"ok": False, "error": f"Unknown command: {cmd}"})
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="TripoSG cross-GPU inference worker (CUDA/ROCm/XPU/MPS/CPU)")
    parser.add_argument("--mode", choices=["doctor", "generate", "serve"], required=True)
    parser.add_argument("--image", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--steps", type=int, default=35)
    parser.add_argument("--guidance-scale", type=float, default=7.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--octree-depth", type=int, default=8, choices=[7, 8, 9, 10])
    parser.add_argument("--decoder", choices=["hierarchical", "flash"], default="hierarchical")
    parser.add_argument("--bg-remove", choices=["auto", "rembg", "none"], default="auto")
    parser.add_argument("--device", choices=["auto", "cuda", "xpu", "mps", "cpu"], default="auto")
    parser.add_argument("--dtype", choices=["auto", "fp16", "bf16", "fp32"], default="auto")
    parser.add_argument("--save-preprocessed", default=None)
    args = parser.parse_args()

    if args.mode == "doctor":
        sys.exit(cmd_doctor(args.device))
    if args.mode == "serve":
        sys.exit(cmd_serve(args))
    if not args.image or not args.out:
        parser.error("--mode generate requires --image and --out")
    sys.exit(cmd_generate(args))


if __name__ == "__main__":
    main()
