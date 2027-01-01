#!/usr/bin/env python3
"""Shared config, disk-backed doctor cache, cache management & built-in rig proportion presets."""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / ".triposg_studio_config.json"
DOCTOR_DISK_CACHE_PATH = HERE / ".triposg_doctor_cache.json"

DEFAULT_PREFS: Dict[str, Any] = {
    "visual_style": "pbr_clean",
    "target_faces": 8000,
    "uv_mode": "blend",
    "mv_quality": "balanced",
    "mirror_side": True,
    "octree_depth": 0,  # 0 = Auto (9 on >=10GB VRAM / >=24GB unified RAM, else 8)
}

# Built-in starter bone-offset presets (never overwrite user-saved _rig_presets.json)
BUILTIN_RIG_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "builtin_chibi",
        "name": "Chibi / Stylized (Big Head)",
        "base_preset": "biped",
        "builtin": True,
        "offsets": {
            "hip_offset": -0.14,
            "shoulder_offset": -0.14,
            "shoulder_scale": 0.82,
            "leg_scale": 1.38,
            "tail_pitch": 0.0,
        },
        "joint_overrides": {},
    },
    {
        "id": "builtin_chibi_cat",
        "name": "Chibi Cat / Tailed Mascot",
        "base_preset": "creature_tail",
        "builtin": True,
        "offsets": {
            "hip_offset": -0.15,
            "shoulder_offset": -0.15,
            "shoulder_scale": 0.80,
            "leg_scale": 1.45,
            "tail_pitch": 0.0,
        },
        "joint_overrides": {},
    },
    {
        "id": "builtin_heroic",
        "name": "Heroic Humanoid",
        "base_preset": "biped",
        "builtin": True,
        "offsets": {
            "hip_offset": 0.03,
            "shoulder_offset": 0.04,
            "shoulder_scale": 1.15,
            "leg_scale": 1.05,
            "tail_pitch": 0.0,
        },
        "joint_overrides": {},
    },
    {
        "id": "builtin_tall_slim",
        "name": "Tall / Slim",
        "base_preset": "biped",
        "builtin": True,
        "offsets": {
            "hip_offset": 0.08,
            "shoulder_offset": 0.06,
            "shoulder_scale": 0.88,
            "leg_scale": 0.90,
            "tail_pitch": 0.0,
        },
        "joint_overrides": {},
    },
    {
        "id": "builtin_dwarf",
        "name": "Chunky / Dwarf",
        "base_preset": "biped",
        "builtin": True,
        "offsets": {
            "hip_offset": -0.09,
            "shoulder_offset": -0.06,
            "shoulder_scale": 1.24,
            "leg_scale": 1.22,
            "tail_pitch": 0.0,
        },
        "joint_overrides": {},
    },
    {
        "id": "builtin_wolf",
        "name": "Wolf / Hound (Quadruped)",
        "base_preset": "quadruped",
        "builtin": True,
        "offsets": {
            "hip_offset": 0.0,
            "shoulder_offset": 0.02,
            "shoulder_scale": 1.0,
            "leg_scale": 1.08,
            "tail_pitch": 0.12,
        },
        "joint_overrides": {},
    },
]


def load_studio_config(path: Path | None = None) -> Dict[str, Any]:
    target = path or CONFIG_PATH
    if target.is_file():
        try:
            d = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {}


def save_studio_config(cfg: Dict[str, Any], path: Path | None = None) -> None:
    target = path or CONFIG_PATH
    try:
        target.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def apply_config_env_defaults(path: Path | None = None) -> Dict[str, Any]:
    cfg = load_studio_config(path)
    if cfg.get("weights_dir"):
        os.environ.setdefault("TRIPOSG_WEIGHTS_DIR", str(cfg["weights_dir"]))
    dev = str(cfg.get("device") or "").strip().lower()
    if dev in ("cuda", "xpu", "mps", "cpu", "auto"):
        os.environ.setdefault("TRIPOSG_DEVICE", dev)
    if cfg.get("blender_bin") and Path(str(cfg["blender_bin"])).is_file():
        os.environ.setdefault("BLENDER_BIN", str(cfg["blender_bin"]))
    return cfg


def load_disk_doctor_cache(venv_py: Path, req_device: str, weights_dir: Path, max_age_s: float = 86400 * 7) -> Dict[str, Any] | None:
    if not DOCTOR_DISK_CACHE_PATH.is_file():
        return None
    try:
        raw = json.loads(DOCTOR_DISK_CACHE_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        if raw.get("venv_py") != str(venv_py) or raw.get("req_device") != req_device:
            return None
        if raw.get("weights_dir") != str(weights_dir):
            return None
        if (time.time() - float(raw.get("saved_at", 0))) > max_age_s:
            return None
        data = raw.get("data")
        if isinstance(data, dict) and data.get("ready"):
            return data
    except Exception:
        pass
    return None


def save_disk_doctor_cache(venv_py: Path, req_device: str, weights_dir: Path, data: Dict[str, Any]) -> None:
    if not data.get("ready"):
        return
    try:
        DOCTOR_DISK_CACHE_PATH.write_text(
            json.dumps(
                {
                    "venv_py": str(venv_py),
                    "req_device": req_device,
                    "weights_dir": str(weights_dir),
                    "saved_at": time.time(),
                    "data": data,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception:
        pass


def _dir_size_bytes(p: Path) -> int:
    if not p.exists():
        return 0
    if p.is_file():
        try:
            return int(p.stat().st_size)
        except OSError:
            return 0
    total = 0
    for root, _dirs, files in os.walk(p):
        for fn in files:
            try:
                total += int((Path(root) / fn).stat().st_size)
            except OSError:
                pass
    return total


def _find_redundant_sdxl_fp32_files(hf_cache: Path) -> List[Path]:
    """Identify fp32 SDXL base blobs (>1 GB, non-fp16) when fp16 variant also exists."""
    sdxl_dir = hf_cache / "hub" / "models--stabilityai--stable-diffusion-xl-base-1.0"
    if not sdxl_dir.is_dir():
        return []
    snapshots = sdxl_dir / "snapshots"
    if not snapshots.is_dir():
        return []
    fp16_present = any(p.name.endswith(".fp16.safetensors") for p in snapshots.rglob("*.safetensors"))
    if not fp16_present:
        return []
    redundant: List[Path] = []
    seen_targets: set[Path] = set()
    for p in snapshots.rglob("*.safetensors"):
        if p.name.endswith(".fp16.safetensors"):
            continue
        try:
            real_p = p.resolve()
            if real_p in seen_targets:
                continue
            if real_p.is_file() and real_p.stat().st_size >= 400 * 1024 * 1024:
                seen_targets.add(real_p)
                redundant.append(real_p)
                if p != real_p:
                    redundant.append(p)
        except OSError:
            pass
    return redundant


def scan_caches(weights_dir: Path, storage_dir: Path) -> Dict[str, Any]:
    hf_cache = Path(os.environ.get("HF_HOME") or (HERE / ".hf_cache"))
    u2net_cache = Path(os.environ.get("U2NET_HOME") or (HERE / ".u2net_cache"))
    bria_dir = u2net_cache / "models" / "bria-rmbg"
    tmp_dir = HERE / ".tmp"
    mv_dir = HERE / "mv_adapter"

    fp32_files = _find_redundant_sdxl_fp32_files(hf_cache)
    fp32_bytes = sum(int(p.stat().st_size) for p in fp32_files if p.is_file() and not p.is_symlink())

    return {
        "weights_dir": str(weights_dir),
        "weights_bytes": _dir_size_bytes(weights_dir),
        "output_dir": str(storage_dir),
        "output_bytes": _dir_size_bytes(storage_dir),
        "hf_cache_bytes": _dir_size_bytes(hf_cache),
        "sdxl_fp32_bytes": fp32_bytes,
        "u2net_cache_bytes": _dir_size_bytes(u2net_cache),
        "bria_rmbg_bytes": _dir_size_bytes(bria_dir),
        "tmp_bytes": _dir_size_bytes(tmp_dir),
        "mv_adapter_bytes": _dir_size_bytes(mv_dir),
    }


def clean_cache(target: str) -> Dict[str, Any]:
    hf_cache = Path(os.environ.get("HF_HOME") or (HERE / ".hf_cache"))
    u2net_cache = Path(os.environ.get("U2NET_HOME") or (HERE / ".u2net_cache"))
    freed = 0
    if target == "sdxl_fp32":
        for p in _find_redundant_sdxl_fp32_files(hf_cache):
            try:
                if p.is_symlink():
                    p.unlink(missing_ok=True)
                elif p.is_file():
                    freed += int(p.stat().st_size)
                    p.unlink(missing_ok=True)
            except OSError:
                pass
        return {"ok": True, "target": target, "freed_bytes": freed}
    if target == "bria_rmbg":
        bria_dir = u2net_cache / "models" / "bria-rmbg"
        if bria_dir.is_dir():
            freed = _dir_size_bytes(bria_dir)
            shutil.rmtree(bria_dir, ignore_errors=True)
        return {"ok": True, "target": target, "freed_bytes": freed}
    if target == "tmp":
        tmp_dir = HERE / ".tmp"
        if tmp_dir.is_dir():
            freed = _dir_size_bytes(tmp_dir)
            for child in tmp_dir.iterdir():
                try:
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
                except OSError:
                    pass
        return {"ok": True, "target": target, "freed_bytes": freed}
    return {"ok": False, "error": f"Unknown cache target: {target}"}
