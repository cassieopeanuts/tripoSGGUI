#!/usr/bin/env python3
"""
mv_views.py
Cross-GPU, zero-nvdiffrast optional multi-view side-image generator for TripoSG Studio.

Supports two 100% optional backends (neither is auto-downloaded or bundled):
  1. MV-Adapter (Apache-2.0, commercial-friendly):
     Clone https://github.com/huanngzh/MV-Adapter into ./mv_adapter (or set TRIPOSG_MVADAPTER_DIR).
     Runs MVAdapterI2MVSDXLPipeline directly on ANY backend (NVIDIA CUDA, Intel Arc XPU,
     AMD ROCm, Apple Silicon MPS, or CPU) — NO nvdiffrast, NO cvcuda, NO BiRefNet, NO extra
     pip installs required!
  2. Custom external command hook (TRIPOSG_MV_CMD):
     Receives --input <front.png> --out-dir <dir> --prompt <text> --seed <int>.
     Expects any subset of: back.png, left.png, right.png, top.png.
     (Note: Zero123++ weights are CC-BY-NC 4.0, so they are NOT bundled as defaults.)
"""

from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import types
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent
os.environ.setdefault("HF_HOME", str(BASE_DIR / ".hf_cache"))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
# Enable CPU fallback for any PyTorch op not yet implemented on Apple Silicon Metal (MPS).
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
if os.environ.get("SSL_CERT_FILE") and not os.environ.get("REQUESTS_CA_BUNDLE"):
    os.environ["REQUESTS_CA_BUNDLE"] = os.environ["SSL_CERT_FILE"]


def locate_mvadapter_dir() -> Optional[Path]:
    env_dir = os.environ.get("TRIPOSG_MVADAPTER_DIR", "").strip()
    candidates = []
    if env_dir:
        candidates.append(Path(env_dir).expanduser())
    candidates.append(BASE_DIR / "mv_adapter")
    for p in candidates:
        if p.is_dir() and (p / "mvadapter" / "pipelines" / "pipeline_mvadapter_i2mv_sdxl.py").is_file():
            return p.resolve()
    return None


def _pick_device(req: str = "auto") -> str:
    import torch

    r = (req or os.environ.get("TRIPOSG_DEVICE") or "auto").lower()
    if r == "auto":
        if torch.cuda.is_available():
            return "cuda"
        if hasattr(torch, "xpu") and torch.xpu.is_available():
            return "xpu"
        if hasattr(torch, "backends") and hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return "mps"
        return "cpu"
    return r


def _pick_dtype(device: str):
    import torch

    req = (os.environ.get("TRIPOSG_DTYPE") or "auto").lower()
    if req == "bf16" and device != "cpu":
        return torch.bfloat16, "bf16"
    if req == "fp32" or device == "cpu":
        return torch.float32, "fp32"
    return torch.float16, "fp16"


def _vram_gb(device: str) -> float:
    import torch

    try:
        if device == "cuda" and torch.cuda.is_available():
            return torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
        if device == "xpu" and hasattr(torch, "xpu") and torch.xpu.is_available():
            return torch.xpu.get_device_properties(0).total_memory / (1024 ** 3)
        if device == "mps":
            try:
                return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 ** 3)
            except Exception:
                return 0.0
    except Exception:
        pass
    return 0.0


def _empty_cache(device: str) -> None:
    import torch

    try:
        if device == "cuda" and torch.cuda.is_available():
            torch.cuda.empty_cache()
        elif device == "xpu" and hasattr(torch, "xpu") and torch.xpu.is_available():
            torch.xpu.empty_cache()
        elif device == "mps" and hasattr(torch, "mps") and hasattr(torch.mps, "empty_cache"):
            torch.mps.empty_cache()
    except Exception:
        pass


def _sync_device(device: str) -> None:
    import torch

    try:
        if device == "cuda" and torch.cuda.is_available():
            torch.cuda.synchronize()
        elif device == "xpu" and hasattr(torch, "xpu") and torch.xpu.is_available():
            torch.xpu.synchronize()
        elif device == "mps" and hasattr(torch, "mps") and hasattr(torch.mps, "synchronize"):
            torch.mps.synchronize()
    except Exception:
        pass


def _ensure_mvadapter_stubs() -> None:
    """Stub unused optional CUDA/plotting imports pulled eagerly by mvadapter.utils.__init__.py.

    Must be called AFTER importing MVAdapterI2MVSDXLPipeline (which loads diffusers first),
    so diffusers' own importlib checks never see a stubbed matplotlib module.
    """

    def _stub(name: str, attrs: Tuple[str, ...] = ()) -> Optional[types.ModuleType]:
        if name in sys.modules:
            return sys.modules[name]
        if "." not in name and importlib.util.find_spec(name) is not None:
            return None
        mod = types.ModuleType(name)
        mod.__path__ = []
        for a in attrs:
            setattr(mod, a, object)
        sys.modules[name] = mod
        return mod

    nv = _stub("nvdiffrast")
    if nv is not None:
        nv.torch = _stub("nvdiffrast.torch")
    _stub("cvcuda")
    _stub("imageio")
    mp = _stub("matplotlib")
    if mp is not None:
        mp.pyplot = _stub("matplotlib.pyplot")
        mp.cm = _stub("matplotlib.cm")
        mp.colors = _stub("matplotlib.colors", ("LinearSegmentedColormap",))


def _prepare_reference_image(front_path: Path, size: int = 768):
    """Cut out foreground using TripoSG Studio's color-aware mask and center on neutral gray."""
    import numpy as np
    from PIL import Image

    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from baker import _extract_fg_mask

    rgb, fg = _extract_fg_mask(front_path, remove_holes=True, erode_px=1)
    ys, xs = np.nonzero(fg)
    if len(xs) > 0 and len(ys) > 0:
        x0, x1 = max(0, int(xs.min()) - 1), min(rgb.shape[1], int(xs.max()) + 2)
        y0, y1 = max(0, int(ys.min()) - 1), min(rgb.shape[0], int(ys.max()) + 2)
        rgb = rgb[y0:y1, x0:x1]
        fg = fg[y0:y1, x0:x1]

    rgba = np.dstack([rgb, (fg.astype(np.uint8) * 255)])
    crop = Image.fromarray(rgba, mode="RGBA")
    cw, ch = crop.size
    target = max(64, int(round(size * 0.90)))
    if ch >= cw:
        nw = max(1, int(round(cw * target / ch)))
        nh = target
    else:
        nw = target
        nh = max(1, int(round(ch * target / cw)))
    crop = crop.resize((nw, nh), Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (size, size), (128, 128, 128, 255))
    canvas.paste(crop, ((size - nw) // 2, (size - nh) // 2), crop)
    return canvas.convert("RGB")


def get_mv_status() -> Dict[str, Any]:
    """Report availability of optional multi-view generation backends."""
    custom_cmd = os.environ.get("TRIPOSG_MV_CMD", "").strip()
    mva_dir = locate_mvadapter_dir()

    if custom_cmd:
        return {
            "ready": True,
            "backend": "custom_cmd",
            "license": "user-configured",
            "path": custom_cmd,
            "supports_side_views": True,
            "message": "Using custom multi-view generator hook (TRIPOSG_MV_CMD).",
        }
    if mva_dir is not None:
        return {
            "ready": True,
            "backend": "mv_adapter",
            "license": "Apache-2.0",
            "path": str(mva_dir),
            "supports_side_views": True,
            "message": (
                f"MV-Adapter ready at {mva_dir} (cross-GPU CUDA/XPU/ROCm/MPS/CPU, zero nvdiffrast). "
                "First run downloads SDXL + MV-Adapter weights (~7.5 GB) into .hf_cache."
            ),
        }
    return {
        "ready": False,
        "backend": "none",
        "license": "Apache-2.0 (MV-Adapter)",
        "path": None,
        "supports_side_views": False,
        "install_cmd": (
            "git clone --depth 1 https://github.com/huanngzh/MV-Adapter.git mv_adapter\n"
            "# Cross-GPU ready! Uses your existing .venv torch (CUDA / XPU / ROCm / MPS / CPU).\n"
            "# No nvdiffrast, cvcuda, or extra pip packages required."
        ),
        "hook_env": "TRIPOSG_MV_CMD",
        "message": (
            "Optional AI multi-view backend not installed. "
            "Clone MV-Adapter (Apache-2.0, works on any GPU via cross-GPU shim) into ./mv_adapter, "
            "or set TRIPOSG_MVADAPTER_DIR / TRIPOSG_MV_CMD."
        ),
    }


def slice_mvadapter_grid(grid_path: Path, out_dir: Path, num_views: int = 6) -> Dict[str, Path]:
    """Slice an MV-Adapter horizontal multi-view strip into individual PNGs.

    MV-Adapter SDXL i2mv azimuth layouts:
      6-view: [0: 0° front, 1: 45°, 2: 90° right, 3: 180° back, 4: 270° left, 5: 315°]
      4-view: [0: 0° front, 1: 90° right, 2: 180° back, 3: 270° left]
    """
    from PIL import Image

    img = Image.open(grid_path).convert("RGB")
    w, h = img.size
    if num_views <= 0:
        num_views = 6
    cell_w = w // num_views
    if cell_w < 16:
        raise ValueError(f"MV-Adapter output image too narrow ({w}x{h}) for {num_views} views.")

    if num_views == 6:
        # Match Blender right-hand rule (+X left cam has nose on LEFT edge, -X right cam on RIGHT edge)
        mapping = {"left": 2, "back": 3, "right": 4}
    elif num_views == 4:
        mapping = {"left": 1, "back": 2, "right": 3}
    else:
        raise ValueError(f"Unsupported MV-Adapter view count: {num_views}")

    out_dir.mkdir(parents=True, exist_ok=True)
    saved: Dict[str, Path] = {}
    for slot, idx in mapping.items():
        crop = img.crop((idx * cell_w, 0, (idx + 1) * cell_w, h))
        dst = out_dir / f"{slot}.png"
        crop.save(dst, format="PNG")
        saved[slot] = dst
    return saved


def _load_custom_adapter_low_mem(
    pipe: Any,
    adapter_repo: str,
    weight_name: str,
    dtype: Any,
    model_file_override: Optional[Path] = None,
) -> int:
    """Stream safetensors adapter weights sequentially from disk without mmap.

    Prevents Windows `OSError: [Errno 1455] The paging file is too small` caused by
    `safetensors.safe_open()` memory-mapping the full 3.4 GB F32 file alongside an
    already-committed SDXL pipeline, and avoids allocating a duplicate 3.4 GB state_dict.
    """
    import struct
    import torch

    if model_file_override is not None:
        model_file = str(model_file_override)
    else:
        from huggingface_hub import hf_hub_download

        model_file = hf_hub_download(repo_id=adapter_repo, filename=weight_name)

    st_dtypes = {
        "F32": torch.float32,
        "F16": torch.float16,
        "BF16": torch.bfloat16,
        "I64": torch.int64,
        "I32": torch.int32,
        "I16": torch.int16,
        "I8": torch.int8,
        "U8": torch.uint8,
        "BOOL": torch.bool,
    }

    # Cast newly initialized adapter layers to target dtype BEFORE loading (halves CPU RAM)
    if getattr(pipe, "unet", None) is not None:
        pipe.unet.to(dtype=dtype)
    if getattr(pipe, "cond_encoder", None) is not None:
        pipe.cond_encoder.to(dtype=dtype)

    targets: Dict[str, List[Any]] = {}
    for mod in (getattr(pipe, "unet", None), getattr(pipe, "cond_encoder", None)):
        if mod is None:
            continue
        for k, p in mod.named_parameters():
            targets.setdefault(k, []).append(p)
        for k, b in mod.named_buffers():
            targets.setdefault(k, []).append(b)

    with open(model_file, "rb") as f:
        header_len = struct.unpack("<Q", f.read(8))[0]
        header = json.loads(f.read(header_len).decode("utf-8"))
        data_start = 8 + header_len
        header.pop("__metadata__", None)

        # Sort by file offset for sequential disk reads (huge win on HDDs)
        entries = sorted(header.items(), key=lambda kv: kv[1]["data_offsets"][0])
        loaded = 0
        with torch.no_grad():
            for key, meta in entries:
                dsts = targets.get(key)
                if not dsts:
                    continue
                t_dtype = st_dtypes.get(meta.get("dtype", ""))
                if t_dtype is None:
                    continue
                start, end = meta["data_offsets"]
                nbytes = int(end) - int(start)
                if nbytes <= 0:
                    continue
                f.seek(data_start + int(start))
                raw = f.read(nbytes)
                if len(raw) != nbytes:
                    raise IOError(f"Short read for adapter tensor {key}: got {len(raw)}/{nbytes} bytes")
                tensor = torch.frombuffer(bytearray(raw), dtype=t_dtype).reshape(tuple(meta["shape"]))
                for dst in dsts:
                    dst.copy_(tensor.to(dtype=dst.dtype) if tensor.dtype != dst.dtype else tensor)
                del raw, tensor
                loaded += 1
    return loaded


def _run_mvadapter_cross_gpu(
    mva_dir: Path,
    front_p: Path,
    out_p: Path,
    prompt: str,
    seed: int,
    steps: int = 30,
    guidance_scale: float = 3.0,
    resolution: Optional[int] = None,
    req_device: str = "auto",
) -> Tuple[Dict[str, Path], Dict[str, Any]]:
    import torch

    device = _pick_device(req_device)
    dtype, dtype_name = _pick_dtype(device)
    vram_gb = _vram_gb(device)

    env_res = os.environ.get("TRIPOSG_MV_RES", "").strip()
    if resolution is not None:
        size = int(resolution)
    elif env_res.isdigit():
        size = int(env_res)
    else:
        if device == "mps" and 0.0 < vram_gb <= 16.0:
            size = 512
        elif device == "xpu" and 0.0 < vram_gb < 14.0:
            # 768x768 x 4 views x CFG spikes >12 GB VRAM on Arc B580 & spills into
            # slow PCIe Shared GPU Memory; 512x512 stays inside dedicated VRAM (~4-6x faster).
            size = 512
        elif device == "cuda" and 0.0 < vram_gb < 11.0:
            size = 512
        else:
            size = 768

    if str(mva_dir) not in sys.path:
        sys.path.insert(0, str(mva_dir))

    from diffusers import AutoencoderKL
    from mvadapter.pipelines.pipeline_mvadapter_i2mv_sdxl import MVAdapterI2MVSDXLPipeline
    from mvadapter.schedulers.scheduling_shift_snr import ShiftSNRScheduler

    _ensure_mvadapter_stubs()
    from mvadapter.utils.geometry import get_plucker_embeds_from_cameras_ortho
    from mvadapter.utils.mesh_utils.camera import get_orthogonal_camera

    base_model = os.environ.get("TRIPOSG_MV_BASE_MODEL", "stabilityai/stable-diffusion-xl-base-1.0")
    vae_model = os.environ.get("TRIPOSG_MV_VAE_MODEL", "madebyollin/sdxl-vae-fp16-fix")
    adapter_repo = os.environ.get("TRIPOSG_MV_ADAPTER_REPO", "huanngzh/mv-adapter")
    azimuth_deg = [0, 90, 180, 270]
    num_views = len(azimuth_deg)

    print(
        f"[MV-ADAPTER] device={device} dtype={dtype_name} vram={vram_gb:.1f}GB "
        f"res={size} views={num_views} steps={steps}",
        flush=True,
    )

    print(
        f"[MV-ADAPTER] Loading SDXL VAE & pipeline ({dtype_name}, low_cpu_mem_usage)...",
        flush=True,
    )
    vae = AutoencoderKL.from_pretrained(vae_model, torch_dtype=dtype, low_cpu_mem_usage=True)
    pipe_load_kwargs: Dict[str, Any] = {
        "vae": vae,
        "torch_dtype": dtype,
        "low_cpu_mem_usage": True,
    }
    if dtype_name == "fp16":
        pipe_load_kwargs["variant"] = "fp16"
    try:
        pipe = MVAdapterI2MVSDXLPipeline.from_pretrained(base_model, **pipe_load_kwargs)
    except (OSError, ValueError):
        # Fallback if a custom TRIPOSG_MV_BASE_MODEL repo lacks .fp16.safetensors
        pipe_load_kwargs.pop("variant", None)
        pipe = MVAdapterI2MVSDXLPipeline.from_pretrained(base_model, **pipe_load_kwargs)
    pipe.scheduler = ShiftSNRScheduler.from_scheduler(
        pipe.scheduler,
        shift_mode="interpolated",
        shift_scale=8.0,
    )
    # IMPORTANT: NEVER call pipe.enable_attention_slicing() here — it replaces
    # MV-Adapter's custom cross-view attention processors and destroys reference conditioning!
    # Also avoid pipe.vae.enable_tiling() (very slow/hang-prone on XPU); we free the UNet
    # and decode 1 latent view at a time below instead.
    if hasattr(pipe, "vae") and pipe.vae is not None and hasattr(pipe.vae, "enable_slicing"):
        pipe.vae.enable_slicing()

    eff_prompt = f"{prompt.strip()}, high quality" if prompt and prompt.strip() else "high quality"
    neg_prompt = "watermark, ugly, deformed, noisy, blurry, low contrast"

    # Pre-encode prompts and free ~1.7 GB text encoders BEFORE allocating/loading the
    # 3.4 GB MV-Adapter weights — keeps peak CPU commit & GPU VRAM comfortably low.
    prompt_embeds_kwargs: Dict[str, Any] = {}
    try:
        print(f"[MV-ADAPTER] Encoding prompt & freeing text encoders (~1.7 GB RAM/VRAM)...", flush=True)
        if getattr(pipe, "text_encoder", None) is not None:
            pipe.text_encoder.to(device=device, dtype=dtype)
        if getattr(pipe, "text_encoder_2", None) is not None:
            pipe.text_encoder_2.to(device=device, dtype=dtype)
        with torch.inference_mode():
            p_emb, neg_emb, pooled_emb, neg_pooled_emb = pipe.encode_prompt(
                prompt=eff_prompt,
                device=device,
                num_images_per_prompt=1,  # pipe.__call__ duplicates by num_views!
                do_classifier_free_guidance=(float(guidance_scale) > 1.0),
                negative_prompt=neg_prompt,
            )
        prompt_embeds_kwargs = {
            "prompt_embeds": p_emb,
            "negative_prompt_embeds": neg_emb,
            "pooled_prompt_embeds": pooled_emb,
            "negative_pooled_prompt_embeds": neg_pooled_emb,
        }
        pipe.text_encoder = None
        pipe.text_encoder_2 = None
        gc.collect()
        _empty_cache(device)
    except Exception as enc_err:
        print(f"[MV-ADAPTER] Prompt pre-encode skipped ({enc_err}); keeping text encoders loaded.", flush=True)

    print(f"[MV-ADAPTER] Loading MV-Adapter weights ({adapter_repo}, streaming non-mmap)...", flush=True)
    pipe.init_custom_adapter(num_views=num_views)
    try:
        n_loaded = _load_custom_adapter_low_mem(
            pipe, adapter_repo, "mvadapter_i2mv_sdxl.safetensors", dtype=dtype
        )
        print(f"[MV-ADAPTER] Loaded {n_loaded} adapter tensors in {dtype_name} (0 mmap).", flush=True)
    except Exception as stream_err:
        print(f"[MV-ADAPTER] Streaming loader fallback ({stream_err}); using load_custom_adapter...", flush=True)
        pipe.load_custom_adapter(adapter_repo, weight_name="mvadapter_i2mv_sdxl.safetensors")
    gc.collect()

    if device == "cuda" and 0.0 < vram_gb < 10.0:
        print(f"[MV-ADAPTER] Enabling model CPU offload for {vram_gb:.1f} GB CUDA...", flush=True)
        pipe.enable_model_cpu_offload()
        if hasattr(pipe, "cond_encoder") and pipe.cond_encoder is not None:
            pipe.cond_encoder.to(device=device, dtype=dtype)
    else:
        print(f"[MV-ADAPTER] Moving pipeline to {device} ({dtype_name})...", flush=True)
        if hasattr(pipe, "unet") and pipe.unet is not None:
            pipe.unet.to(device=device, dtype=dtype)
        if hasattr(pipe, "vae") and pipe.vae is not None:
            pipe.vae.to(device=device, dtype=dtype)
        if hasattr(pipe, "cond_encoder") and pipe.cond_encoder is not None:
            pipe.cond_encoder.to(device=device, dtype=dtype)
        if getattr(pipe, "text_encoder", None) is not None:
            pipe.text_encoder.to(device=device, dtype=dtype)
        if getattr(pipe, "text_encoder_2", None) is not None:
            pipe.text_encoder_2.to(device=device, dtype=dtype)
    gc.collect()
    _empty_cache(device)

    cams = get_orthogonal_camera(
        elevation_deg=[0] * num_views,
        distance=[1.8] * num_views,
        left=-0.55,
        right=0.55,
        bottom=-0.55,
        top=0.55,
        azimuth_deg=[a - 90 for a in azimuth_deg],
        device=device,
    )
    plucker = get_plucker_embeds_from_cameras_ortho(cams.c2w, [1.1] * num_views, size)
    control_images = ((plucker + 1.0) / 2.0).clamp(0, 1).to(device=device, dtype=dtype)

    ref_img = _prepare_reference_image(front_p, size=size)
    try:
        generator = torch.Generator(device=device).manual_seed(int(seed))
    except Exception:
        generator = torch.Generator().manual_seed(int(seed))

    import inspect as _inspect
    import time as _time

    _diff_t0 = _time.perf_counter()

    def _on_step(_pipe: Any, step_idx: int, _t: Any, cb_kwargs: Dict[str, Any]) -> Dict[str, Any]:
        # Synchronize GPU per step so async backends (Intel XPU / CUDA) report REAL progress
        # & ETA instead of queuing all 20 steps in ~1s and freezing silently on "20/20".
        _sync_device(device)
        done = step_idx + 1
        tot = max(1, int(steps))
        elapsed = _time.perf_counter() - _diff_t0
        eta = max(0.0, (elapsed / done) * (tot - done))
        print(f"[MV-ADAPTER] Step {done}/{tot} ({elapsed:.1f}s elapsed, ~{eta:.0f}s left)", flush=True)
        return cb_kwargs

    pipe_kwargs: Dict[str, Any] = {
        "height": size,
        "width": size,
        "num_inference_steps": int(steps),
        "guidance_scale": float(guidance_scale),
        "num_images_per_prompt": num_views,
        "control_image": control_images,
        "control_conditioning_scale": 1.0,
        "reference_image": ref_img,
        "reference_conditioning_scale": 1.0,
        "cross_attention_kwargs": {"scale": 1.0},
    }
    if prompt_embeds_kwargs:
        pipe_kwargs.update(prompt_embeds_kwargs)
    else:
        pipe_kwargs["prompt"] = eff_prompt
        pipe_kwargs["negative_prompt"] = neg_prompt
    if int(seed) >= 0:
        pipe_kwargs["generator"] = generator
    try:
        if "callback_on_step_end" in _inspect.signature(pipe.__call__).parameters:
            pipe_kwargs["callback_on_step_end"] = _on_step
    except Exception:
        pass

    print(f"[MV-ADAPTER] Generating {num_views} views ({int(steps)} steps at {size}x{size})...", flush=True)
    pipe_kwargs["output_type"] = "latent"
    _diff_t0 = _time.perf_counter()
    with torch.inference_mode():
        latents = pipe(**pipe_kwargs).images
    _sync_device(device)
    _diff_dt = _time.perf_counter() - _diff_t0

    decode_device = "cpu" if device == "xpu" else device
    print(
        f"[MV-ADAPTER] Diffusion complete ({_diff_dt:.1f}s) — freeing UNet & moving VAE to {decode_device}...",
        flush=True,
    )

    # Free UNet + adapter (~8 GB VRAM) BEFORE VAE decode so decoding views
    # never overflows 12 GB VRAM or stalls on XPU/CUDA/MPS.
    vae_mod = pipe.vae
    scaling = float(getattr(vae_mod.config, "scaling_factor", 0.13025))
    try:
        pipe.unet = None
        pipe.cond_encoder = None
        del control_images
    except Exception:
        pass
    gc.collect()
    _empty_cache(device)

    from PIL import Image as _PILImage
    import numpy as _np

    # Move VAE to CPU fp32 on Intel XPU to avoid known LevelZero/oneDNN VAE decode hangs
    # (takes ~6-12s for 3 views on CPU with zero VRAM usage and exact quality).
    decode_dtype = torch.float32 if decode_device == "cpu" else vae_mod.dtype
    try:
        vae_mod = vae_mod.to(device=decode_device, dtype=decode_dtype)
    except Exception:
        decode_device = device
        decode_dtype = vae_mod.dtype

    # Match Blender right-hand rule in baker.py:
    # idx 1 (az=90) renders nose on LEFT edge -> Blender +X ("left")
    # idx 3 (az=270) renders nose on RIGHT edge -> Blender -X ("right")
    slot_map = {1: "left", 2: "back", 3: "right"}
    saved: Dict[str, Path] = {}
    print(f"[MV-ADAPTER] Decoding {len(slot_map)} views on {decode_device} ({str(decode_dtype).replace('torch.', '')})...", flush=True)
    with torch.inference_mode():
        for idx, slot in slot_map.items():
            if idx >= latents.shape[0]:
                continue
            z = (latents[idx : idx + 1].to(device=decode_device, dtype=decode_dtype)) / scaling
            decoded = vae_mod.decode(z, return_dict=False)[0]
            img_arr = (decoded[0].float().clamp(-1.0, 1.0) * 0.5 + 0.5).permute(1, 2, 0).cpu().numpy()
            img_u8 = (img_arr * 255.0).round().clip(0, 255).astype(_np.uint8)
            dst = out_p / f"{slot}.png"
            _PILImage.fromarray(img_u8, mode="RGB").save(dst, format="PNG")
            saved[slot] = dst
            print(f"[MV-ADAPTER] Decoded {slot}.png", flush=True)
    print(f"[MV-ADAPTER] Saved views: {', '.join(saved.keys())}", flush=True)

    del pipe, vae, vae_mod, latents
    gc.collect()
    _empty_cache(device)

    return saved, {
        "backend": "mv_adapter",
        "license": "Apache-2.0",
        "device": device,
        "dtype": dtype_name,
        "resolution": size,
        "num_views": num_views,
        "views": sorted(saved.keys()),
    }


QUALITY_STEPS: Dict[str, int] = {
    "fast": 16,
    "balanced": 20,
    "quality": 28,
}


def generate_side_views(
    front_path: Path,
    out_dir: Path,
    prompt: str = "",
    seed: int = 42,
    steps: Optional[int] = None,
    quality: Optional[str] = None,
    resolution: Optional[int] = None,
    device: str = "auto",
) -> Tuple[Dict[str, Path], Dict[str, Any]]:
    """Generate consistent back/left/right side views from a single front image on any GPU."""
    if steps is None:
        q_key = str(quality or "").strip().lower()
        if q_key in QUALITY_STEPS:
            steps = QUALITY_STEPS[q_key]
        else:
            env_steps = os.environ.get("TRIPOSG_MV_STEPS", "").strip()
            steps = int(env_steps) if env_steps.isdigit() else QUALITY_STEPS["balanced"]
    front_p = Path(front_path).resolve()
    out_p = Path(out_dir).resolve()
    if not front_p.is_file():
        raise FileNotFoundError(f"Front image not found: {front_p}")
    out_p.mkdir(parents=True, exist_ok=True)

    status = get_mv_status()
    if not status["ready"]:
        raise RuntimeError(status["message"])

    eff_prompt = (prompt or "clean 3D game asset, neutral studio lighting").strip()
    if status["backend"] == "custom_cmd":
        cmd = shlex.split(str(status["path"]), posix=(os.name != "nt"))
        cmd.extend(["--input", str(front_p), "--out-dir", str(out_p), "--prompt", eff_prompt, "--seed", str(int(seed))])
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError(f"Custom multi-view hook failed (exit={proc.returncode}): {proc.stderr.strip()[-400:]}")
        saved: Dict[str, Path] = {}
        for slot in ("back", "left", "right", "top"):
            cand = out_p / f"{slot}.png"
            if cand.is_file():
                saved[slot] = cand
        if not saved:
            raise RuntimeError("Custom multi-view hook succeeded but wrote none of back/left/right/top.png.")
        return saved, {"backend": "custom_cmd", "views": sorted(saved.keys())}

    return _run_mvadapter_cross_gpu(
        mva_dir=Path(str(status["path"])),
        front_p=front_p,
        out_p=out_p,
        prompt=eff_prompt,
        seed=seed,
        steps=steps,
        resolution=resolution,
        req_device=device,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Cross-GPU optional multi-view side-image generator (MV-Adapter / custom hook)")
    parser.add_argument("--mode", choices=["doctor", "generate"], default="doctor")
    parser.add_argument("--input", default=None)
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--prompt", default="")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--steps", type=int, default=None)
    parser.add_argument("--quality", choices=["fast", "balanced", "quality"], default=None)
    parser.add_argument("--resolution", type=int, default=None)
    parser.add_argument("--device", choices=["auto", "cuda", "xpu", "mps", "cpu"], default="auto")
    args = parser.parse_args()

    if args.mode == "doctor":
        st = get_mv_status()
        print(json.dumps(st, ensure_ascii=False, indent=2))
        sys.exit(0 if st["ready"] else 1)

    if not args.input or not args.out_dir:
        parser.error("--mode generate requires --input and --out-dir")
    saved, meta = generate_side_views(
        Path(args.input),
        Path(args.out_dir),
        prompt=args.prompt,
        seed=args.seed,
        steps=args.steps,
        quality=args.quality,
        resolution=args.resolution,
        device=args.device,
    )
    print("MV_RESULT_JSON=" + json.dumps({"ok": True, "files": {k: str(v) for k, v in saved.items()}, **meta}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
