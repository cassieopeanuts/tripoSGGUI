#!/usr/bin/env python3
"""
server.py
Standalone 100% offline local web GUI server for TripoSG Studio (cross-GPU, cross-OS).

Provides:
  - Front/Back drag-and-drop concept image slots with auto white-background RGBA cutout
  - Persistent warm TripoSG worker (CUDA / ROCm / XPU / MPS / CPU) with Cancel & Unload GPU
  - Blender 4+/5+ project-bake (Creature/Prop defaults, Box/Front-Back UV, Pivot, optional PS1 Look)
  - 10-preset decoupled auto-rigging (biped, tail, wings, quadruped, avian, arachnid, serpent, prop hinge/root)
  - Multi-clip auto-animation baker + external .glb/.gltf/.fbx quaternion retargeter
  - Live Three.js WebGL2 viewport with universal multi-source lighting & AnimationMixer player
"""

from __future__ import annotations

import argparse
import atexit
import base64
import datetime as dt
import io
import json
import mimetypes
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
STATIC_DIR = HERE / "static"
from studio_config import (
    BUILTIN_RIG_PRESETS,
    CONFIG_PATH as STUDIO_CONFIG_PATH,
    DEFAULT_PREFS,
    apply_config_env_defaults as _apply_studio_config_defaults,
    clean_cache,
    load_disk_doctor_cache,
    load_studio_config as _sc_load_studio_config,
    save_disk_doctor_cache,
    save_studio_config as _sc_save_studio_config,
    scan_caches,
)


def _load_studio_config() -> Dict[str, Any]:
    return _sc_load_studio_config(STUDIO_CONFIG_PATH)


def _save_studio_config(cfg: Dict[str, Any]) -> None:
    _sc_save_studio_config(cfg, STUDIO_CONFIG_PATH)


def _resolve_initial_storage_dir() -> Path:
    env_out = os.environ.get("TRIPOSG_OUTPUT_DIR", "").strip()
    if env_out:
        return Path(env_out).expanduser().resolve()
    cfg = _load_studio_config()
    cfg_out = str(cfg.get("output_dir") or "").strip()
    if cfg_out:
        try:
            return Path(cfg_out).expanduser().resolve()
        except Exception:
            pass
    return (HERE / "output").resolve()


_STUDIO_CFG_BOOT = _apply_studio_config_defaults()
STORAGE_DIR = _resolve_initial_storage_dir()
ANIM_LIB_DIR = (HERE / "anim_library").resolve()
ANIM_LIB_EXTS = (".glb", ".gltf", ".fbx")
CC0_ANIM_PACKS: List[Dict[str, str]] = [
    {
        "id": "quaternius_vol1",
        "name": "Quaternius Universal Anim Library Vol. 1",
        "size": "~15 MB",
        "clips": "120+ clips",
        "license": "CC0",
        "url": "https://quaternius.com/packs/universalanimationlibrary.html",
        "desc": "Core locomotion, melee, FPS/TPS, climb, swim & emotes (.glb/.fbx)",
    },
    {
        "id": "quaternius_vol2",
        "name": "Quaternius Universal Anim Library Vol. 2",
        "size": "~17 MB",
        "clips": "130+ clips",
        "license": "CC0",
        "url": "https://quaternius.com/packs/universalanimationlibrary2.html",
        "desc": "Zombie, parkour, magic, bows, shields, crouch & combat (.glb/.fbx)",
    },
    {
        "id": "kaykit_free",
        "name": "KayKit Character Animations Free 1.1",
        "size": "~14 MB",
        "clips": "160+ clips",
        "license": "CC0",
        "url": "https://kaylousberg.itch.io/kaykit-animations",
        "desc": "Stylized rigs, tools, dual-wield, dodge & tavern idles (.glb/.fbx)",
    },
    {
        "id": "mesh2motion",
        "name": "Mesh2Motion Assets (Creatures & Quadrupeds)",
        "size": "GitHub",
        "clips": "170+ clips",
        "license": "CC0",
        "url": "https://github.com/Mesh2Motion/mesh2motion-assets",
        "desc": "Humans, foxes, dragons, birds, spiders & monsters (.glb)",
    },
]
WORKER_PY = HERE / "worker.py"
REQ_DEVICE = os.environ.get("TRIPOSG_DEVICE", "auto").strip().lower() or "auto"
REQ_DTYPE = os.environ.get("TRIPOSG_DTYPE", "auto").strip().lower() or "auto"


def _resolve_worker_python() -> Path:
    env_py = os.environ.get("TRIPOSG_VENV_PYTHON", "").strip()
    if env_py and Path(env_py).is_file():
        return Path(env_py)
    for cand in (
        HERE / ".venv" / "Scripts" / "python.exe",
        HERE / ".venv" / "bin" / "python",
        HERE / ".venv_xpu" / "Scripts" / "python.exe",
        HERE / ".venv_xpu" / "bin" / "python",
    ):
        if cand.is_file():
            return cand
    return Path(sys.executable)


VENV_PY = _resolve_worker_python()

SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,96}$")
ALLOWED_KEYS = {"baked", "raw", "rigged", "animated", "front", "back", "left", "right", "top", "normal", "normal_back", "atlas", "normal_atlas", "roughness_atlas", "metallic_atlas", "gamepack"}
VALID_STYLES = ("pbr_clean", "hd_sculpt", "stylized", "lowpoly_flat", "ps1_retro", "pixel_3d")

if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from rigging import VALID_PRESETS as RIG_PRESETS, VALID_RIG_MODES as RIG_MODES, locate_blender, rig_mesh
from animator import DEFAULT_CLIPS as ANIM_DEFAULT_CLIPS, VALID_CLIPS as ANIM_VALID_CLIPS, animate_mesh
from baker import _extract_fg_mask, build_uv_template_png, optimize_glb, project_bake, render_4view_sheet, slice_4view_sheet
from mv_views import QUALITY_STEPS as MV_QUALITY_STEPS, generate_side_views, get_mv_status
from exporter import export_game_pack, export_stage_scene, mirror_model_folder, replace_glb_albedo_png

BATCH_LOCK = threading.Lock()
BATCH_STATE: Dict[str, Any] = {"running": False, "items": []}

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("model/gltf-binary", ".glb")
mimetypes.add_type("image/png", ".png")
mimetypes.add_type("image/jpeg", ".jpg")
mimetypes.add_type("image/webp", ".webp")

JOB_LOCK = threading.Lock()
JOB_STATE: Dict[str, Any] = {
    "status": "idle",  # idle | running | done | error | canceled
    "kind": None,      # generate | rebake | rig | animate
    "stage": "Ready",
    "progress": 0,
    "model_id": None,
    "final_view": None,
    "started_at": None,
    "finished_at": None,
    "error": None,
    "logs": [],
}

DOCTOR_CACHE: Optional[Dict[str, Any]] = None
DOCTOR_LOCK = threading.Lock()
CANCEL_EVENT = threading.Event()
ACTIVE_PROC_LOCK = threading.Lock()
ACTIVE_PROC: Optional[subprocess.Popen[str]] = None
EVENT_PREFIX = "__TRIPOSG_EVENT__:"


def _worker_env() -> Dict[str, str]:
    env = os.environ.copy()
    env.setdefault("HF_HOME", str(HERE / ".hf_cache"))
    env.setdefault("U2NET_HOME", str(HERE / ".u2net_cache"))
    env.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    env.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    env["PYTHONUNBUFFERED"] = "1"
    tmp_dir = HERE / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env.setdefault("TEMP", str(tmp_dir))
    env.setdefault("TMP", str(tmp_dir))
    if env.get("SSL_CERT_FILE") and not env.get("REQUESTS_CA_BUNDLE"):
        env["REQUESTS_CA_BUNDLE"] = env["SSL_CERT_FILE"]
    return env


def _set_active_proc(proc: Optional[subprocess.Popen[str]]) -> None:
    global ACTIVE_PROC
    with ACTIVE_PROC_LOCK:
        ACTIVE_PROC = proc


def _terminate_proc(proc: Optional[subprocess.Popen[str]]) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            # Kill full process tree so venv python launcher children don't leak RAM
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return
        proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)
    except Exception:
        pass


class _JobCanceledError(RuntimeError):
    pass


class WarmWorker:
    """Persistent TripoSG worker daemon so imports & model weights stay warm across generations."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.proc: Optional[subprocess.Popen[str]] = None
        self.loaded: bool = False

    def _reset_locked(self) -> None:
        p = self.proc
        self.proc = None
        self.loaded = False
        if p is not None:
            _terminate_proc(p)

    def ensure_started(self, on_line=None) -> subprocess.Popen[str]:
        if self.proc is not None and self.proc.poll() is None:
            return self.proc
        self.loaded = False
        cmd = [
            str(VENV_PY), "-u", str(WORKER_PY),
            "--mode", "serve",
            "--device", REQ_DEVICE,
            "--dtype", REQ_DTYPE,
        ]
        _append_log("$ " + " ".join(cmd))
        kwargs: Dict[str, Any] = {
            "cwd": str(HERE),
            "env": _worker_env(),
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
        proc = subprocess.Popen(cmd, **kwargs)
        self.proc = proc
        _set_active_proc(proc)
        try:
            assert proc.stdout is not None
            while True:
                if CANCEL_EVENT.is_set():
                    raise _JobCanceledError("Canceled while starting TripoSG worker.")
                line = proc.stdout.readline()
                if not line:
                    rc = proc.poll()
                    raise RuntimeError(f"TripoSG warm worker exited during startup (exit={rc}).")
                if line.startswith(EVENT_PREFIX):
                    ev = json.loads(line[len(EVENT_PREFIX):].strip())
                    if not ev.get("ok"):
                        raise RuntimeError(ev.get("error") or "TripoSG warm worker failed to start.")
                    self.loaded = bool(ev.get("loaded", False))
                    break
                _append_log(line)
                if on_line:
                    on_line(line)
        except Exception:
            self._reset_locked()
            _set_active_proc(None)
            raise
        return proc

    def generate(self, payload: Dict[str, Any], on_line=None) -> Dict[str, Any]:
        with self.lock:
            if CANCEL_EVENT.is_set():
                raise _JobCanceledError("Job canceled.")
            proc = self.ensure_started(on_line=on_line)
            _set_active_proc(proc)
            try:
                assert proc.stdin is not None and proc.stdout is not None
                req = {"cmd": "generate", **payload}
                proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                while True:
                    if CANCEL_EVENT.is_set():
                        raise _JobCanceledError("Job canceled.")
                    line = proc.stdout.readline()
                    if not line:
                        if CANCEL_EVENT.is_set():
                            raise _JobCanceledError("Job canceled.")
                        rc = proc.poll()
                        self._reset_locked()
                        raise RuntimeError(f"TripoSG warm worker exited unexpectedly (exit={rc}).")
                    if line.startswith(EVENT_PREFIX):
                        ev = json.loads(line[len(EVENT_PREFIX):].strip())
                        self.loaded = bool(ev.get("loaded", self.loaded))
                        if not ev.get("ok"):
                            raise RuntimeError(ev.get("error") or "TripoSG generation failed.")
                        return ev.get("summary") or {}
                    _append_log(line)
                    if on_line:
                        on_line(line)
            except _JobCanceledError:
                self._reset_locked()
                raise
            except (BrokenPipeError, OSError) as e:
                self._reset_locked()
                raise RuntimeError(f"Warm worker pipe broken: {e}") from e
            finally:
                _set_active_proc(None)

    def unload(self) -> None:
        with self.lock:
            p = self.proc
            self.proc = None
            self.loaded = False
            if p is not None and p.poll() is None:
                try:
                    if p.stdin is not None:
                        p.stdin.write('{"cmd":"quit"}\n')
                        p.stdin.flush()
                    p.wait(timeout=4.0)
                except Exception:
                    _terminate_proc(p)

    def cancel_active(self) -> None:
        CANCEL_EVENT.set()
        with ACTIVE_PROC_LOCK:
            p = ACTIVE_PROC
        if p is not None:
            if p is self.proc:
                self.loaded = False
                self.proc = None
            _terminate_proc(p)


WARM_WORKER = WarmWorker()
atexit.register(WARM_WORKER.unload)


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "").strip().lower()).strip("_")
    return s[:40] or "model"


def _append_log(line: str) -> None:
    clean = line.rstrip("\r\n")
    if not clean:
        return
    with JOB_LOCK:
        JOB_STATE["logs"].append(clean)
        if len(JOB_STATE["logs"]) > 260:
            JOB_STATE["logs"] = JOB_STATE["logs"][-260:]


def _set_job(**kwargs: Any) -> None:
    with JOB_LOCK:
        JOB_STATE.update(kwargs)


def _decode_data_url_to_png(data_url: str, dest: Path) -> Tuple[int, int]:
    from PIL import Image

    if "," in data_url:
        _header, b64 = data_url.split(",", 1)
    else:
        b64 = data_url
    raw = base64.b64decode(b64)
    img = Image.open(io.BytesIO(raw))
    img = img.convert("RGBA") if img.mode in ("RGBA", "LA", "P") else img.convert("RGB")
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, format="PNG")
    return img.size


def _maybe_make_white_cutout(src_png: Path, out_rgba: Path) -> Path:
    import cv2
    import numpy as np
    from PIL import Image

    img = Image.open(src_png).convert("RGBA")
    arr = np.asarray(img)
    alpha = arr[:, :, 3]
    if float((alpha < 250).mean()) >= 0.01:
        return src_png

    rgb = arr[:, :, :3]
    max_c = rgb.max(axis=2)
    min_c = rgb.min(axis=2)
    sat = max_c.astype(np.int16) - min_c.astype(np.int16)
    cand_bg = ((min_c >= 232) & (sat <= 18)).astype(np.uint8)

    border_px = np.concatenate([cand_bg[0, :], cand_bg[-1, :], cand_bg[:, 0], cand_bg[:, -1]])
    if float(border_px.mean()) < 0.72:
        return src_png

    _, labels = cv2.connectedComponents(cand_bg, connectivity=4)
    border_labels = (
        set(np.unique(labels[0, :]).tolist())
        | set(np.unique(labels[-1, :]).tolist())
        | set(np.unique(labels[:, 0]).tolist())
        | set(np.unique(labels[:, -1]).tolist())
    )
    border_labels.discard(0)
    fg = ~np.isin(labels, list(border_labels))
    fg_ratio = float(fg.mean())
    if fg_ratio < 0.03 or fg_ratio > 0.92:
        return src_png

    rgba = np.dstack([rgb, np.where(fg, 255, 0).astype(np.uint8)])
    Image.fromarray(rgba, mode="RGBA").save(out_rgba, format="PNG")
    return out_rgba


def _inspect_glb_quick(glb_path: Path) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "bytes": 0, "triangles": 0, "vertices": 0, "materials": 0,
        "textures": 0, "bones": 0, "animations": [], "height_m": 0.0,
    }
    if not glb_path.is_file():
        return out
    try:
        out["bytes"] = glb_path.stat().st_size
        with glb_path.open("rb") as f:
            header = f.read(12)
            if len(header) < 12:
                return out
            magic, _ver, _length = struct.unpack("<4sII", header)
            if magic != b"glTF":
                return out
            clen, ctype = struct.unpack("<I4s", f.read(8))
            if ctype != b"JSON":
                return out
            gltf = json.loads(f.read(clen).decode("utf-8", errors="replace"))
        accessors = gltf.get("accessors", [])
        tris = 0
        verts = 0
        min_y = float("inf")
        max_y = float("-inf")
        for mesh in gltf.get("meshes", []):
            for prim in mesh.get("primitives", []):
                attrs = prim.get("attributes", {})
                if "POSITION" in attrs:
                    acc = accessors[attrs["POSITION"]]
                    verts += int(acc.get("count", 0))
                    if "min" in acc and "max" in acc and len(acc["min"]) >= 2:
                        min_y = min(min_y, float(acc["min"][1]))
                        max_y = max(max_y, float(acc["max"][1]))
                if "indices" in prim:
                    tris += int(accessors[prim["indices"]].get("count", 0)) // 3
                elif "POSITION" in attrs:
                    tris += int(accessors[attrs["POSITION"]].get("count", 0)) // 3
        out["triangles"] = tris
        out["vertices"] = verts
        out["materials"] = len(gltf.get("materials", []))
        out["textures"] = len(gltf.get("textures", []))
        out["bones"] = sum(len(s.get("joints", [])) for s in gltf.get("skins", []))
        out["animations"] = [a.get("name", f"clip_{i}") for i, a in enumerate(gltf.get("animations", []))]
        if min_y != float("inf"):
            out["height_m"] = round(max_y - min_y, 2)
    except Exception:
        pass
    return out


def _resolve_model_entry(model_id: str) -> Optional[Tuple[Path, Dict[str, Optional[Path]], bool]]:
    if not SAFE_ID_RE.match(model_id or ""):
        return None
    d = (STORAGE_DIR / model_id).resolve()
    try:
        d.relative_to(STORAGE_DIR.resolve())
    except ValueError:
        return None
    if not d.is_dir():
        return None
    files: Dict[str, Optional[Path]] = {
        "baked": d / "model.glb",
        "raw": d / "raw_triposg.glb",
        "rigged": d / "rigged.glb",
        "animated": d / "animated.glb",
        "front": d / "front.png",
        "back": d / "back.png",
        "left": d / "left.png",
        "right": d / "right.png",
        "top": d / "top.png",
        "normal": d / "normal.png",
        "normal_back": d / "normal_back.png",
        "atlas": d / "atlas.png",
        "normal_atlas": d / "normal_atlas.png",
        "roughness_atlas": d / "roughness_atlas.png",
        "metallic_atlas": d / "metallic_atlas.png",
        "gamepack": d / "gamepack.zip",
    }
    return d, files, False


def _build_model_summary(model_id: str) -> Optional[Dict[str, Any]]:
    resolved = _resolve_model_entry(model_id)
    if not resolved:
        return None
    folder, files, builtin = resolved
    has_baked = bool(files["baked"] and files["baked"].is_file())
    has_raw = bool(files["raw"] and files["raw"].is_file())
    has_rigged = bool(files["rigged"] and files["rigged"].is_file())
    has_animated = bool(files["animated"] and files["animated"].is_file())
    has_front = bool(files["front"] and files["front"].is_file())
    has_back = bool(files["back"] and files["back"].is_file())
    has_left = bool(files["left"] and files["left"].is_file())
    has_right = bool(files["right"] and files["right"].is_file())
    has_top = bool(files["top"] and files["top"].is_file())
    has_normal = bool(files["normal"] and files["normal"].is_file())
    has_normal_back = bool(files["normal_back"] and files["normal_back"].is_file())
    has_atlas = bool(files["atlas"] and files["atlas"].is_file())
    has_normal_atlas = bool(files["normal_atlas"] and files["normal_atlas"].is_file())
    has_roughness_atlas = bool(files["roughness_atlas"] and files["roughness_atlas"].is_file())
    has_metallic_atlas = bool(files["metallic_atlas"] and files["metallic_atlas"].is_file())

    meta: Dict[str, Any] = {}
    meta_path = folder / "meta.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    primary_glb = files["baked"] if has_baked else (files["raw"] if has_raw else None)
    stats = _inspect_glb_quick(primary_glb) if primary_glb else _inspect_glb_quick(folder / "__none__")
    raw_stats = _inspect_glb_quick(files["raw"]) if has_raw else None
    rigged_stats = _inspect_glb_quick(files["rigged"]) if has_rigged else None
    animated_stats = _inspect_glb_quick(files["animated"]) if has_animated else None

    ts = int(max((p.stat().st_mtime for p in files.values() if p and p.is_file()), default=time.time()))
    urls = {
        k: (f"/api/files/{model_id}/{k}?v={ts}" if (files[k] and files[k].is_file()) else None)
        for k in ALLOWED_KEYS
    }

    return {
        "id": model_id,
        "name": meta.get("name") or model_id,
        "builtin": builtin,
        "mode": meta.get("mode", "creature"),
        "created_at": meta.get("created_at", ""),
        "mtime": ts,
        "has_baked": has_baked,
        "has_raw": has_raw,
        "has_rigged": has_rigged,
        "has_animated": has_animated,
        "has_front": has_front,
        "has_back": has_back,
        "has_left": has_left,
        "has_right": has_right,
        "has_top": has_top,
        "has_normal": has_normal,
        "has_normal_back": has_normal_back,
        "has_atlas": has_atlas,
        "has_normal_atlas": has_normal_atlas,
        "has_roughness_atlas": has_roughness_atlas,
        "has_metallic_atlas": has_metallic_atlas,
        "stats": stats,
        "raw_stats": raw_stats,
        "rigged_stats": rigged_stats,
        "animated_stats": animated_stats,
        "rig": meta.get("rig"),
        "animations": meta.get("animations"),
        "stage": meta.get("stage"),
        "params": meta.get("params") or {},
        "urls": urls,
    }


def _list_models() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    if STORAGE_DIR.is_dir():
        dirs = [p for p in STORAGE_DIR.iterdir() if p.is_dir() and SAFE_ID_RE.match(p.name)]
        dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for d in dirs:
            s = _build_model_summary(d.name)
            if s and (s["has_baked"] or s["has_raw"]):
                items.append(s)
    return items


def _get_doctor(force: bool = False) -> Dict[str, Any]:
    global DOCTOR_CACHE
    weights_dir = Path(os.environ.get("TRIPOSG_WEIGHTS_DIR") or (HERE / "weights")).resolve()
    with DOCTOR_LOCK:
        if DOCTOR_CACHE is not None and not force:
            return DOCTOR_CACHE
        if not force:
            cached = load_disk_doctor_cache(VENV_PY, REQ_DEVICE, weights_dir)
            if cached is not None:
                cached["unirig_ready"] = bool(os.environ.get("TRIPOSG_UNIRIG_CMD", "").strip())
                cached["mv_ready"] = bool(get_mv_status().get("ready", False))
                cached["from_disk_cache"] = True
                DOCTOR_CACHE = cached
                return cached
        try:
            proc = subprocess.run(
                [str(VENV_PY), str(WORKER_PY), "--mode", "doctor", "--device", REQ_DEVICE],
                cwd=str(HERE),
                env=_worker_env(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
            )
            data = json.loads(proc.stdout) if proc.stdout.strip() else {"ready": False, "error": proc.stderr.strip()}
            data["ready"] = (proc.returncode == 0)
        except Exception as e:
            data = {"ready": False, "error": str(e)}
        data["unirig_ready"] = bool(os.environ.get("TRIPOSG_UNIRIG_CMD", "").strip())
        data["mv_ready"] = bool(get_mv_status().get("ready", False))
        data["from_disk_cache"] = False
        save_disk_doctor_cache(VENV_PY, REQ_DEVICE, weights_dir, data)
        DOCTOR_CACHE = data
        return data


def _rig_presets_path() -> Path:
    return STORAGE_DIR / "_rig_presets.json"


def _load_rig_presets() -> List[Dict[str, Any]]:
    p = _rig_presets_path()
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [x for x in raw if isinstance(x, dict) and x.get("id") and x.get("name")]
        except Exception:
            pass
    return []


def _save_rig_presets(presets: List[Dict[str, Any]]) -> None:
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    _rig_presets_path().write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")


def _save_meta(folder: Path, name: str, mode: str, params: Dict[str, Any]) -> None:
    meta_path = folder / "meta.json"
    meta: Dict[str, Any] = {}
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    meta.update({
        "name": name,
        "mode": mode,
        "created_at": meta.get("created_at") or dt.datetime.now().isoformat(timespec="seconds"),
        "params": params,
    })
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def _rename_model_folder(folder: Path, old_id: str, new_name: str, builtin: bool) -> Tuple[Path, str, bool]:
    """Update meta.json['name'] and rename non-builtin asset folder on disk cleanly."""
    _update_meta_field(folder, "name", new_name)
    if builtin:
        return folder, old_id, False
    storage_root = STORAGE_DIR.resolve()
    try:
        folder.resolve().relative_to(storage_root)
    except ValueError:
        return folder, old_id, False

    base_slug = _slugify(new_name)
    candidate_id = base_slug
    if candidate_id != old_id:
        idx = 2
        while (storage_root / candidate_id).exists():
            # Allow case-only rename on Windows/macOS where exists() matches the same folder
            if (storage_root / candidate_id).resolve() == folder.resolve():
                break
            candidate_id = f"{base_slug[:70]}_{idx}"
            idx += 1
    if not SAFE_ID_RE.match(candidate_id):
        return folder, old_id, False
    new_folder = (storage_root / candidate_id).resolve()
    if new_folder == folder.resolve():
        return folder, old_id, False
    folder.rename(new_folder)
    return new_folder, candidate_id, True


def _update_meta_field(folder: Path, key: str, value: Any) -> None:
    meta_path = folder / "meta.json"
    meta: Dict[str, Any] = {}
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    meta[key] = value
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def _is_job_running() -> bool:
    with JOB_LOCK:
        return JOB_STATE["status"] == "running"


def _run_generate_job(model_id: str, folder: Path, cfg: Dict[str, Any]) -> None:
    ext_tmp: Optional[Path] = None
    ext_is_temp: bool = True
    try:
        front_png = folder / "front.png"
        back_png = folder / "back.png"
        left_png = folder / "left.png"
        right_png = folder / "right.png"
        top_png = folder / "top.png"
        normal_png = folder / "normal.png"
        normal_back_png = folder / "normal_back.png"
        raw_glb = folder / "raw_triposg.glb"
        baked_glb = folder / "model.glb"
        atlas_png = folder / "atlas.png"
        normal_atlas_png = folder / "normal_atlas.png"
        roughness_atlas_png = folder / "roughness_atlas.png"
        metallic_atlas_png = folder / "metallic_atlas.png"
        rigged_glb = folder / "rigged.glb"
        anim_glb = folder / "animated.glb"

        mode = str(cfg.get("mode", "creature"))
        bg_remove = str(cfg.get("bg_remove", "auto"))
        auto_rig = bool(cfg.get("auto_rig", False)) and mode != "raw"
        rig_cfg = cfg.get("rig") or {}
        if auto_rig and (rig_cfg.get("preset") == "prop" or rig_cfg.get("rig_mode") == "none"):
            auto_rig = False
        auto_animate = bool(cfg.get("auto_animate", False)) and auto_rig
        anim_cfg = cfg.get("animate") or {}
        if anim_cfg.get("external_anim_path"):
            ext_tmp = Path(anim_cfg["external_anim_path"])
            ext_is_temp = bool(anim_cfg.get("external_anim_is_temp", True))

        _set_job(stage="Preparing input image...", progress=4)
        gen_input = front_png
        if bg_remove == "auto":
            try:
                gen_input = _maybe_make_white_cutout(front_png, folder / "front_rgba.png")
                if gen_input != front_png:
                    _append_log("[STUDIO] Clean white background detected — extracted RGBA cutout (skipping rembg).")
            except Exception as e:
                _append_log(f"[STUDIO] Auto white-cutout skipped ({e}); falling back to rembg.")
                gen_input = front_png

        if WARM_WORKER.loaded:
            _set_job(stage="Using warm TripoSG pipeline...", progress=20)
        else:
            _set_job(stage="Starting TripoSG worker (first run only)...", progress=6)

        pipeline_ready = WARM_WORKER.loaded

        def on_gen_line(ln: str) -> None:
            nonlocal pipeline_ready
            if "Importing pipeline" in ln:
                _set_job(stage="Importing PyTorch/Diffusers (first run only)...", progress=8)
            elif "Loading weights" in ln:
                _set_job(stage="Loading TripoSG weights...", progress=12)
            elif "Loading pipeline components" in ln:
                m_load = re.search(r"(\d+)/(\d+)\s+\[", ln)
                if m_load:
                    done, tot = int(m_load.group(1)), max(1, int(m_load.group(2)))
                    _set_job(stage=f"Loading weights {done}/{tot}...", progress=12 + int(7 * min(1.0, done / tot)))
            elif "Moving pipeline to" in ln:
                _set_job(stage="Uploading weights to GPU...", progress=20)
            elif "Loaded pipeline" in ln or "Using warm pipeline" in ln:
                pipeline_ready = True
                _set_job(stage="Generating 3D shape...", progress=22)
            elif "step 1 query" in ln:
                _set_job(stage="Extracting SDF octree mesh...", progress=60)
            elif "final grids shape" in ln:
                _set_job(stage="Running Marching Cubes...", progress=68)
            elif pipeline_ready and "Loading pipeline components" not in ln:
                m = re.search(r"(\d+)/(\d+)\s+\[", ln)
                if m:
                    done, tot = int(m.group(1)), max(1, int(m.group(2)))
                    _set_job(stage=f"Denoising {done}/{tot} steps...", progress=22 + int(36 * min(1.0, done / tot)))

        WARM_WORKER.generate(
            {
                "image": str(gen_input),
                "out": str(raw_glb),
                "steps": int(cfg.get("steps", 35)),
                "guidance_scale": 7.0,
                "seed": int(cfg.get("seed", 42)),
                "octree_depth": int(cfg.get("octree_depth", 8)),
                "decoder": "hierarchical",
                "bg_remove": bg_remove,
            },
            on_line=on_gen_line,
        )
        if CANCEL_EVENT.is_set():
            raise _JobCanceledError("Job canceled.")
        if not raw_glb.is_file():
            raise RuntimeError("TripoSG did not produce raw_triposg.glb.")

        final_view = "raw"

        if mode == "raw" and cfg.get("optimize"):
            _set_job(stage="Optimizing raw GLB via gltfpack...", progress=82)
            tmp_opt = folder / "raw_triposg_opt.glb"
            optimize_glb(raw_glb, tmp_opt, on_line=_append_log)
            if tmp_opt.is_file():
                tmp_opt.replace(raw_glb)

        if mode != "raw":
            _set_job(stage="Decimating & baking texture atlas (Blender)...", progress=72)
            if not normal_png.is_file() and not normal_back_png.is_file() and not cfg.get("auto_pbr") and normal_atlas_png.is_file():
                try:
                    normal_atlas_png.unlink()
                except Exception:
                    pass
            if not cfg.get("auto_pbr") and roughness_atlas_png.is_file():
                try:
                    roughness_atlas_png.unlink()
                except Exception:
                    pass
            if not cfg.get("auto_pbr") and metallic_atlas_png.is_file():
                try:
                    metallic_atlas_png.unlink()
                except Exception:
                    pass
            project_bake(
                input_glb=raw_glb,
                front_path=front_png,
                output_glb=baked_glb,
                back_path=back_png if back_png.is_file() else None,
                left_path=left_png if left_png.is_file() else None,
                right_path=right_png if right_png.is_file() else None,
                top_path=top_png if top_png.is_file() else None,
                normal_path=normal_png if normal_png.is_file() else None,
                normal_back_path=normal_back_png if normal_back_png.is_file() else None,
                normal_mode=str(cfg.get("normal_mode", "project")),
                normal_strength=float(cfg.get("normal_strength", 1.0)),
                auto_pbr=bool(cfg.get("auto_pbr", False)),
                out_normal_atlas=normal_atlas_png if (normal_png.is_file() or normal_back_png.is_file() or cfg.get("auto_pbr")) else None,
                out_roughness_atlas=roughness_atlas_png if cfg.get("auto_pbr") else None,
                out_metallic_atlas=metallic_atlas_png if cfg.get("auto_pbr") else None,
                out_atlas=atlas_png,
                target_faces=int(cfg.get("target_faces", 8000)),
                target_height=float(cfg.get("target_height", 1.75)),
                scale_mode=str(cfg.get("scale_mode", "height")),
                snap_grid=float(cfg.get("snap_grid", 2.0)),
                tex_size=int(cfg.get("tex_size", 512)),
                uv_mode=str(cfg.get("uv_mode", "blend")),
                pivot=str(cfg.get("pivot", "bottom")),
                front_axis=str(cfg.get("front_axis", "-y")),
                ps1=bool(cfg.get("ps1", False)),
                style=str(cfg.get("visual_style", "ps1_retro" if cfg.get("ps1") else "pbr_clean")),
                optimize=bool(cfg.get("optimize", False)),
                remove_holes=bool(cfg.get("remove_holes", True)),
                erode_px=int(cfg.get("erode_px", 1)),
                hole_fill=str(cfg.get("hole_fill", "voronoi")),
                mesh_repair=str(cfg.get("mesh_repair", "auto")),
                mirror_side=bool(cfg.get("mirror_side", True)),
                on_line=_append_log,
                on_proc=_set_active_proc,
            )
            if CANCEL_EVENT.is_set():
                raise _JobCanceledError("Job canceled.")
            final_view = "baked"

        rig_ok = False
        if auto_rig and final_view == "baked":
            r_preset = str(rig_cfg.get("preset") or "biped")
            r_mode = str(rig_cfg.get("rig_mode") or "blender_auto")
            _set_job(stage=f"Auto-rigging ({r_preset} via {r_mode})...", progress=84)

            def on_chain_rig(ln: str) -> None:
                _append_log(ln)
                if "Created " in ln and " bones" in ln:
                    _set_job(stage="Computing skinning weights...", progress=89)

            info_rig = rig_mesh(
                input_glb=baked_glb,
                output_glb=rigged_glb,
                preset=r_preset,
                rig_mode=r_mode,
                normalize=bool(rig_cfg.get("normalize", True)),
                front_axis=str(cfg.get("front_axis", "-y")),
                hip_offset=float(rig_cfg.get("hip_offset", 0.0)),
                shoulder_offset=float(rig_cfg.get("shoulder_offset", 0.0)),
                shoulder_scale=float(rig_cfg.get("shoulder_scale", 1.0)),
                leg_scale=float(rig_cfg.get("leg_scale", 1.0)),
                tail_pitch=float(rig_cfg.get("tail_pitch", 0.0)),
                joint_overrides=rig_cfg.get("joint_overrides") or None,
                on_line=on_chain_rig,
                on_proc=_set_active_proc,
            )
            if CANCEL_EVENT.is_set():
                raise _JobCanceledError("Job canceled.")
            if info_rig.get("rigged") and rigged_glb.is_file():
                _update_meta_field(folder, "rig", info_rig)
                rig_ok = True
                final_view = "rigged"

        anim_ok = False
        clip_cnt = 0
        if auto_animate and rig_ok:
            clips = list(anim_cfg.get("clips") or [])
            if clips or (ext_tmp and ext_tmp.is_file()):
                _set_job(stage="Baking animations (Blender)...", progress=92)

                def on_chain_anim(ln: str) -> None:
                    if "it/s" in ln or "B/s" in ln:
                        with JOB_LOCK:
                            if JOB_STATE["logs"] and ("it/s" in JOB_STATE["logs"][-1] or "B/s" in JOB_STATE["logs"][-1]):
                                JOB_STATE["logs"][-1] = ln
                            else:
                                JOB_STATE["logs"].append(ln)
                    else:
                        _append_log(ln)
                    if "Baked procedural clip" in ln or "Retargeted external clip" in ln:
                        _set_job(stage=ln.strip().replace("[ANIM] ", ""), progress=96)

                info_anim = animate_mesh(
                    input_glb=rigged_glb,
                    output_glb=anim_glb,
                    clips=clips,
                    external_anim_glb=str(ext_tmp) if ext_tmp else None,
                    in_place=bool(anim_cfg.get("in_place", True)),
                    on_line=on_chain_anim,
                    on_proc=_set_active_proc,
                )
                if CANCEL_EVENT.is_set():
                    raise _JobCanceledError("Job canceled.")
                _update_meta_field(folder, "animations", info_anim)
                clip_cnt = len(info_anim.get("clips") or [])
                anim_ok = anim_glb.is_file()
                if anim_ok:
                    final_view = "animated"

        if anim_ok:
            done_stage = f"Generated, rigged & baked {clip_cnt} clip{'' if clip_cnt == 1 else 's'}!"
        elif rig_ok:
            done_stage = "Generated & auto-rigged!"
        else:
            done_stage = "Complete!"

        _set_job(
            status="done",
            stage=done_stage,
            progress=100,
            finished_at=time.time(),
            model_id=model_id,
            final_view=final_view,
            error=None,
        )
    except _JobCanceledError as e:
        _append_log(f"[STUDIO] {e}")
        _set_job(status="canceled", stage="Canceled", finished_at=time.time(), final_view=None, error=None)
    except Exception as e:
        if CANCEL_EVENT.is_set():
            _set_job(status="canceled", stage="Canceled", finished_at=time.time(), final_view=None, error=None)
            return
        _append_log(f"[ERROR] {e}")
        _set_job(status="error", stage="Failed", finished_at=time.time(), final_view=None, error=str(e))
    finally:
        if ext_is_temp and ext_tmp and ext_tmp.is_file():
            try:
                ext_tmp.unlink()
            except Exception:
                pass



def _run_mv_views_job(
    model_id: Optional[str],
    model_folder: Optional[Path],
    front_src: Path,
    tmp_dir: Path,
    prompt: str,
    seed: int,
    overwrite: bool,
    auto_rebake: bool,
    rebake_cfg: Optional[Dict[str, Any]] = None,
    quality: str = "balanced",
) -> None:
    try:
        if WARM_WORKER.loaded:
            _set_job(stage="Unloading TripoSG VRAM for AI Views...", progress=5)
            WARM_WORKER.unload()
        if CANCEL_EVENT.is_set():
            raise _JobCanceledError("Canceled.")

        out_mv = tmp_dir / "mv_out"
        q_key = quality if quality in MV_QUALITY_STEPS else "balanced"
        cmd = [
            str(VENV_PY), "-u", str(HERE / "mv_views.py"),
            "--mode", "generate",
            "--input", str(front_src),
            "--out-dir", str(out_mv),
            "--prompt", prompt,
            "--seed", str(seed),
            "--quality", q_key,
        ]
        _set_job(stage="AI Views: Starting MV-Adapter...", progress=8)
        _append_log(f"[MV] $ {' '.join(cmd)}")

        env = _worker_env()
        env["TQDM_DISABLE"] = "1"
        proc = subprocess.Popen(
            cmd,
            cwd=str(HERE),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        _set_active_proc(proc)
        step_re = re.compile(r"\[MV-ADAPTER\]\s+Step\s+(\d+)\s*/\s*(\d+)")
        meta: Dict[str, Any] = {}
        try:
            assert proc.stdout is not None
            for raw_ln in proc.stdout:
                if CANCEL_EVENT.is_set():
                    _terminate_proc(proc)
                    raise _JobCanceledError("AI Views canceled.")
                # Split carriage-return tqdm redraws into clean log entries
                parts = [p.strip() for p in raw_ln.replace("\r", "\n").splitlines() if p.strip()]
                for ln in parts:
                    if ln.startswith("MV_RESULT_JSON="):
                        try:
                            meta = json.loads(ln[len("MV_RESULT_JSON="):].strip())
                        except Exception:
                            pass
                        continue
                    if "it/s" in ln or "B/s" in ln:
                        with JOB_LOCK:
                            if JOB_STATE["logs"] and ("it/s" in JOB_STATE["logs"][-1] or "B/s" in JOB_STATE["logs"][-1]):
                                JOB_STATE["logs"][-1] = ln
                            else:
                                JOB_STATE["logs"].append(ln)
                    else:
                        _append_log(ln)
                    if "Loading SDXL VAE" in ln:
                        _set_job(stage="AI Views: Loading SDXL (first run downloads ~7.5 GB)...", progress=14)
                    elif "Encoding prompt" in ln:
                        _set_job(stage="AI Views: Encoding prompt & freeing text encoders...", progress=20)
                    elif "Loading MV-Adapter weights" in ln:
                        _set_job(stage="AI Views: Loading MV-Adapter weights (streaming)...", progress=28)
                    elif "Enabling CPU offload" in ln or "Moving pipeline to" in ln:
                        _set_job(stage="AI Views: Moving pipeline to GPU...", progress=38)
                    elif "Generating " in ln and "views (" in ln:
                        _set_job(stage="AI Views: Starting diffusion (syncing per step)...", progress=42)
                    elif "Diffusion complete" in ln:
                        _set_job(stage="AI Views: Diffusion done — freeing UNet & moving VAE...", progress=76 if auto_rebake else 90)
                    elif "Decoding " in ln and "views on" in ln:
                        _set_job(stage="AI Views: Decoding generated images...", progress=80 if auto_rebake else 94)
                    elif "Decoded " in ln and ln.endswith(".png"):
                        _set_job(stage=f"AI Views: {ln.replace('[MV-ADAPTER] ', '')}", progress=82 if auto_rebake else 96)
                    else:
                        m = step_re.search(ln)
                        if m:
                            cur, tot = int(m.group(1)), max(1, int(m.group(2)))
                            span = 30.0 if auto_rebake else 48.0
                            pct = min(92, 42 + int(span * cur / tot))
                            detail = ln.split("(", 1)[1].rstrip(")") if "(" in ln and ln.endswith(")") else ""
                            suffix = f" ({detail})" if detail else ""
                            _set_job(stage=f"AI Views: Step {cur}/{tot}{suffix}", progress=pct)
            rc = proc.wait()
        finally:
            _set_active_proc(None)

        if CANCEL_EVENT.is_set():
            raise _JobCanceledError("AI Views canceled.")
        if rc != 0:
            tail = ""
            with JOB_LOCK:
                tail = "\n".join(JOB_STATE["logs"][-6:])
            raise RuntimeError(f"MV-Adapter exited with code {rc}. {tail}")

        saved = {
            slot: (out_mv / f"{slot}.png")
            for slot in ("back", "left", "right", "top")
            if (out_mv / f"{slot}.png").is_file()
        }
        if not saved:
            raise RuntimeError("No side views were generated by MV-Adapter.")

        views_b64: Dict[str, str] = {}
        copied: List[str] = []
        for slot, p_out in saved.items():
            views_b64[slot] = "data:image/png;base64," + base64.b64encode(p_out.read_bytes()).decode("ascii")
            if model_folder is not None and model_id and not str(model_id).startswith("builtin:"):
                dst_file = model_folder / f"{slot}.png"
                if overwrite or not dst_file.is_file():
                    shutil.copy2(p_out, dst_file)
                    copied.append(slot)
        _append_log(f"[MV] Ready views: {', '.join(sorted(saved.keys()))}" + (f" (saved: {', '.join(copied)})" if copied else ""))

        if auto_rebake and model_folder is not None and model_id and (model_folder / "raw_triposg.glb").is_file():
            cfg = dict(rebake_cfg or {})
            cfg["uv_mode"] = "blend"
            meta_path = model_folder / "meta.json"
            if meta_path.is_file():
                try:
                    mjson = json.loads(meta_path.read_text(encoding="utf-8"))
                    if isinstance(mjson.get("params"), dict):
                        mjson["params"]["uv_mode"] = "blend"
                        meta_path.write_text(json.dumps(mjson, indent=2), encoding="utf-8")
                except Exception:
                    pass
            _set_job(stage="AI Views done — re-baking with Seamless Blend (Blender)...", progress=76)
            _run_rebake_job(model_id, model_folder, cfg, start_progress=76)
            with JOB_LOCK:
                if JOB_STATE["status"] == "done":
                    JOB_STATE["kind"] = "ai_repair"
                    JOB_STATE["stage"] = "AI Seam Repair complete!"
                    JOB_STATE["mv_views"] = views_b64
                    JOB_STATE["mv_overwrite"] = overwrite
            return

        _set_job(
            status="done",
            kind="mv_views",
            stage=f"Generated {len(saved)} AI view(s)!",
            progress=100,
            finished_at=time.time(),
            model_id=model_id,
            mv_views=views_b64,
            mv_overwrite=overwrite,
            error=None,
        )
    except _JobCanceledError as e:
        _append_log(f"[STUDIO] {e}")
        _set_job(status="canceled", stage="Canceled", finished_at=time.time(), error=None)
    except Exception as e:
        if CANCEL_EVENT.is_set():
            _set_job(status="canceled", stage="Canceled", finished_at=time.time(), error=None)
            return
        _append_log(f"[ERROR] {e}")
        _set_job(status="error", stage="AI Views failed", finished_at=time.time(), error=str(e))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _run_rebake_job(model_id: str, folder: Path, cfg: Dict[str, Any], start_progress: int = 25) -> None:
    try:
        front_png = folder / "front.png"
        back_png = folder / "back.png"
        left_png = folder / "left.png"
        right_png = folder / "right.png"
        top_png = folder / "top.png"
        normal_png = folder / "normal.png"
        normal_back_png = folder / "normal_back.png"
        raw_glb = folder / "raw_triposg.glb"
        baked_glb = folder / "model.glb"
        atlas_png = folder / "atlas.png"
        normal_atlas_png = folder / "normal_atlas.png"
        roughness_atlas_png = folder / "roughness_atlas.png"
        metallic_atlas_png = folder / "metallic_atlas.png"

        if not raw_glb.is_file() or not front_png.is_file():
            raise RuntimeError("Missing raw_triposg.glb or front.png for re-bake.")

        if not normal_png.is_file() and not normal_back_png.is_file() and not cfg.get("auto_pbr") and normal_atlas_png.is_file():
            try:
                normal_atlas_png.unlink()
            except Exception:
                pass
        if not cfg.get("auto_pbr") and roughness_atlas_png.is_file():
            try:
                roughness_atlas_png.unlink()
            except Exception:
                pass
        if not cfg.get("auto_pbr") and metallic_atlas_png.is_file():
            try:
                metallic_atlas_png.unlink()
            except Exception:
                pass

        _set_job(stage="Re-baking atlas & decimation (Blender)...", progress=start_progress)
        project_bake(
            input_glb=raw_glb,
            front_path=front_png,
            output_glb=baked_glb,
            back_path=back_png if back_png.is_file() else None,
            left_path=left_png if left_png.is_file() else None,
            right_path=right_png if right_png.is_file() else None,
            top_path=top_png if top_png.is_file() else None,
            normal_path=normal_png if normal_png.is_file() else None,
            normal_back_path=normal_back_png if normal_back_png.is_file() else None,
            normal_mode=str(cfg.get("normal_mode", "project")),
            normal_strength=float(cfg.get("normal_strength", 1.0)),
            auto_pbr=bool(cfg.get("auto_pbr", False)),
            out_normal_atlas=normal_atlas_png if (normal_png.is_file() or normal_back_png.is_file() or cfg.get("auto_pbr")) else None,
            out_roughness_atlas=roughness_atlas_png if cfg.get("auto_pbr") else None,
            out_metallic_atlas=metallic_atlas_png if cfg.get("auto_pbr") else None,
            out_atlas=atlas_png,
            target_faces=int(cfg.get("target_faces", 8000)),
            target_height=float(cfg.get("target_height", 1.75)),
            scale_mode=str(cfg.get("scale_mode", "height")),
            snap_grid=float(cfg.get("snap_grid", 2.0)),
            tex_size=int(cfg.get("tex_size", 512)),
            uv_mode=str(cfg.get("uv_mode", "blend")),
            pivot=str(cfg.get("pivot", "bottom")),
            front_axis=str(cfg.get("front_axis", "-y")),
            ps1=bool(cfg.get("ps1", False)),
            style=str(cfg.get("visual_style", "ps1_retro" if cfg.get("ps1") else "pbr_clean")),
            optimize=bool(cfg.get("optimize", False)),
            remove_holes=bool(cfg.get("remove_holes", True)),
            erode_px=int(cfg.get("erode_px", 1)),
            hole_fill=str(cfg.get("hole_fill", "voronoi")),
            mesh_repair=str(cfg.get("mesh_repair", "auto")),
            mirror_side=bool(cfg.get("mirror_side", True)),
            on_line=_append_log,
            on_proc=_set_active_proc,
        )
        if CANCEL_EVENT.is_set():
            raise _JobCanceledError("Re-bake canceled.")
        _set_job(status="done", stage="Re-bake complete!", progress=100, finished_at=time.time(), model_id=model_id, error=None)
    except _JobCanceledError as e:
        _append_log(f"[STUDIO] {e}")
        _set_job(status="canceled", stage="Canceled", finished_at=time.time(), error=None)
    except Exception as e:
        if CANCEL_EVENT.is_set():
            _set_job(status="canceled", stage="Canceled", finished_at=time.time(), error=None)
            return
        _append_log(f"[ERROR] {e}")
        _set_job(status="error", stage="Failed", finished_at=time.time(), error=str(e))


def _sanitize_joint_overrides(raw: Any) -> Dict[str, List[float]]:
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, List[float]] = {}
    for k, v in raw.items():
        if len(out) >= 128:
            break
        ks = str(k).strip()
        if not re.match(r"^[A-Za-z0-9_]+\.(head|tail)$", ks):
            continue
        if not isinstance(v, (list, tuple)) or len(v) != 3:
            continue
        try:
            vals = [float(v[0]), float(v[1]), float(v[2])]
        except (TypeError, ValueError):
            continue
        if not all(x == x and abs(x) != float("inf") for x in vals):
            continue
        out[ks] = [round(max(-0.5, min(1.5, x)), 5) for x in vals]
    return out


def _run_rig_job(model_id: str, folder: Path, cfg: Dict[str, Any]) -> None:
    try:
        baked_glb = folder / "model.glb"
        raw_glb = folder / "raw_triposg.glb"
        src_glb = baked_glb if baked_glb.is_file() else raw_glb
        if not src_glb.is_file():
            raise RuntimeError("No model.glb or raw_triposg.glb found to rig.")

        preset = str(cfg.get("preset") or "biped")
        rig_mode = str(cfg.get("rig_mode") or "blender_auto")
        _set_job(stage=f"Rigging ({preset} via {rig_mode})...", progress=28)

        def on_rig_line(ln: str) -> None:
            _append_log(ln)
            if "Mesh ready:" in ln:
                _set_job(stage="Fitting skeleton landmarks...", progress=48)
            elif "Created " in ln and " bones" in ln:
                _set_job(stage="Computing skinning weights...", progress=68)
            elif "RIG_RESULT_JSON=" in ln:
                _set_job(stage="Finalizing rigged.glb...", progress=92)

        info = rig_mesh(
            input_glb=src_glb,
            output_glb=folder / "rigged.glb",
            preset=preset,
            rig_mode=rig_mode,
            normalize=bool(cfg.get("normalize", True)),
            front_axis=str(cfg.get("front_axis") or "-y"),
            hip_offset=float(cfg.get("hip_offset", 0.0)),
            shoulder_offset=float(cfg.get("shoulder_offset", 0.0)),
            shoulder_scale=float(cfg.get("shoulder_scale", 1.0)),
            leg_scale=float(cfg.get("leg_scale", 1.0)),
            tail_pitch=float(cfg.get("tail_pitch", 0.0)),
            joint_overrides=cfg.get("joint_overrides") or None,
            on_line=on_rig_line,
            on_proc=_set_active_proc,
        )
        if CANCEL_EVENT.is_set():
            raise _JobCanceledError("Rigging canceled.")
        if info.get("rigged"):
            _update_meta_field(folder, "rig", info)
            auto_animate = bool(cfg.get("auto_animate", False))
            anim_cfg = cfg.get("animate") or {}
            clips = list(anim_cfg.get("clips") or [])
            out_rigged = folder / "rigged.glb"
            if auto_animate and clips and out_rigged.is_file():
                _set_job(stage=f"Baking {len(clips)} animation clips...", progress=78)
                anim_glb = folder / "animated.glb"
                anim_info = animate_mesh(
                    input_glb=out_rigged,
                    output_glb=anim_glb,
                    clips=clips,
                    in_place=bool(anim_cfg.get("in_place", True)),
                    on_line=on_rig_line,
                    on_proc=_set_active_proc,
                )
                if CANCEL_EVENT.is_set():
                    raise _JobCanceledError("Rig & animate canceled.")
                if anim_info.get("animated") and anim_glb.is_file():
                    _update_meta_field(folder, "animations", anim_info)
                    _set_job(status="done", stage=f"Rigged ({info.get('bones', 0)}b) & baked {len(anim_info.get('clips') or [])} clips!", progress=100, finished_at=time.time(), model_id=model_id, final_view="animated", error=None)
                    return
            _set_job(status="done", stage=f"Auto-rig complete ({info.get('bones', 0)} bones)!", progress=100, finished_at=time.time(), model_id=model_id, final_view="rigged", error=None)
        else:
            _set_job(status="done", stage="Rigging skipped (static/none)", progress=100, finished_at=time.time(), model_id=model_id, final_view="baked", error=None)
    except _JobCanceledError as e:
        _append_log(f"[STUDIO] {e}")
        _set_job(status="canceled", stage="Canceled", finished_at=time.time(), error=None)
    except Exception as e:
        if CANCEL_EVENT.is_set():
            _set_job(status="canceled", stage="Canceled", finished_at=time.time(), error=None)
            return
        _append_log(f"[ERROR] {e}")
        _set_job(status="error", stage="Failed", finished_at=time.time(), error=str(e))


def _resolve_anim_library_file(rel: str) -> Optional[Path]:
    raw = str(rel or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or ":" in raw:
        return None
    parts = [p for p in raw.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    root = ANIM_LIB_DIR.resolve()
    try:
        target = (root / Path(*parts)).resolve()
        target.relative_to(root)
    except ValueError:
        return None
    if target.suffix.lower() not in ANIM_LIB_EXTS or not target.is_file():
        return None
    return target


def _scan_anim_library() -> List[Dict[str, Any]]:
    if not ANIM_LIB_DIR.is_dir():
        return []
    root = ANIM_LIB_DIR.resolve()
    items: List[Dict[str, Any]] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if p.suffix.lower() not in ANIM_LIB_EXTS:
            continue
        try:
            rel_p = p.resolve().relative_to(root)
        except ValueError:
            continue
        if any(part.startswith(".") or part == "__MACOSX" for part in rel_p.parts):
            continue
        pack = rel_p.parts[0] if len(rel_p.parts) > 1 else "library"
        items.append({
            "rel": rel_p.as_posix(),
            "name": p.stem.replace("_", " "),
            "filename": p.name,
            "pack": pack,
            "ext": p.suffix.lower().lstrip("."),
            "bytes": p.stat().st_size,
        })
    return items


def _import_anim_library_bytes(filename: str, data: bytes) -> Dict[str, Any]:
    ANIM_LIB_DIR.mkdir(parents=True, exist_ok=True)
    root = ANIM_LIB_DIR.resolve()
    fn = Path(str(filename or "anim.glb").replace("\\", "/")).name
    low = fn.lower()
    added: List[str] = []

    if low.endswith(".zip"):
        pack_slug = _slugify(Path(fn).stem) or "pack"
        pack_dir = (root / pack_slug).resolve()
        pack_dir.relative_to(root)
        pack_dir.mkdir(parents=True, exist_ok=True)
        total_bytes = 0
        count = 0
        max_bytes = 250 * 1024 * 1024
        max_files = 400
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                norm = info.filename.replace("\\", "/")
                if norm.startswith("/") or ":" in norm:
                    continue
                parts = [p for p in norm.split("/") if p]
                if not parts or any(p in (".", "..") for p in parts):
                    continue
                if any(p.startswith(".") or p == "__MACOSX" for p in parts):
                    continue
                sfx = Path(parts[-1]).suffix.lower()
                if sfx not in (".glb", ".gltf", ".fbx", ".bin"):
                    continue
                if count >= max_files:
                    break
                total_bytes += max(0, info.file_size)
                if total_bytes > max_bytes:
                    raise ValueError("ZIP archive exceeds 250 MB safety limit for extracted animation files.")
                dest = (pack_dir / Path(*parts)).resolve()
                try:
                    dest.relative_to(pack_dir)
                except ValueError:
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, dest.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                count += 1
                if sfx in ANIM_LIB_EXTS:
                    added.append(dest.relative_to(root).as_posix())
        if not added:
            raise ValueError("No .glb, .gltf, or .fbx animation files found inside that .zip.")
    elif Path(low).suffix in ANIM_LIB_EXTS:
        ext = Path(low).suffix
        custom_dir = (root / "custom").resolve()
        custom_dir.mkdir(parents=True, exist_ok=True)
        stem = _slugify(Path(fn).stem) or "clip"
        dest = (custom_dir / f"{stem}{ext}").resolve()
        dest.relative_to(root)
        dest.write_bytes(data)
        added.append(dest.relative_to(root).as_posix())
    else:
        raise ValueError("Unsupported format. Drop a .zip pack or a .glb / .gltf / .fbx animation file.")

    return {"ok": True, "added": added, "clips": _scan_anim_library(), "library_dir": str(root)}


def _run_animate_job(model_id: str, folder: Path, cfg: Dict[str, Any]) -> None:
    ext_tmp: Optional[Path] = Path(cfg["external_anim_path"]) if cfg.get("external_anim_path") else None
    ext_is_temp = bool(cfg.get("external_anim_is_temp", True))
    try:
        rigged_glb = folder / "rigged.glb"
        if not rigged_glb.is_file():
            raise RuntimeError("Missing rigged.glb — run Auto-Rig first.")
        _set_job(stage="Baking animations (Blender)...", progress=24)

        def on_anim_line(ln: str) -> None:
            _append_log(ln)
            if "Baked procedural clip" in ln or "Retargeted external clip" in ln:
                _set_job(stage=ln.strip().replace("[ANIM] ", ""), progress=68)
            elif "ANIM_RESULT_JSON=" in ln:
                _set_job(stage="Finalizing animated.glb...", progress=92)

        info = animate_mesh(
            input_glb=rigged_glb,
            output_glb=folder / "animated.glb",
            clips=list(cfg.get("clips") or []),
            external_anim_glb=str(ext_tmp) if ext_tmp else None,
            in_place=bool(cfg.get("in_place", True)),
            on_line=on_anim_line,
            on_proc=_set_active_proc,
        )
        if CANCEL_EVENT.is_set():
            raise _JobCanceledError("Animation bake canceled.")
        _update_meta_field(folder, "animations", info)
        cnt = len(info.get("clips") or [])
        _set_job(
            status="done",
            stage=f"Baked {cnt} animation clip{'' if cnt == 1 else 's'}!",
            progress=100,
            finished_at=time.time(),
            model_id=model_id,
            final_view="animated",
            error=None,
        )
    except _JobCanceledError as e:
        _append_log(f"[STUDIO] {e}")
        _set_job(status="canceled", stage="Canceled", finished_at=time.time(), error=None)
    except Exception as e:
        if CANCEL_EVENT.is_set():
            _set_job(status="canceled", stage="Canceled", finished_at=time.time(), error=None)
            return
        _append_log(f"[ERROR] {e}")
        _set_job(status="error", stage="Failed", finished_at=time.time(), error=str(e))
    finally:
        if ext_is_temp and ext_tmp and ext_tmp.is_file():
            try:
                ext_tmp.unlink()
            except Exception:
                pass



def _open_folder_cross_os(folder: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(str(folder))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


class StudioHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        if self.path.startswith("/api/job"):
            return
        sys.stderr.write(f"[HTTP] {self.address_string()} - {format % args}\n")

    def _send_json(self, payload: Any, code: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, cache_control: str = "no-store", download_name: Optional[str] = None) -> None:
        if not path.is_file():
            self._send_json({"error": "File not found"}, 404)
            return
        ctype, _ = mimetypes.guess_type(str(path))
        sfx = path.suffix.lower()
        if sfx in (".js", ".mjs"):
            ctype = "application/javascript; charset=utf-8"
        elif sfx == ".css":
            ctype = "text/css; charset=utf-8"
        elif sfx == ".html":
            ctype = "text/html; charset=utf-8"
        elif sfx == ".glb":
            ctype = "model/gltf-binary"
        elif not ctype:
            ctype = "application/octet-stream"
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        if download_name:
            self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> Dict[str, Any]:
        clen = int(self.headers.get("Content-Length") or 0)
        if clen <= 0:
            return {}
        if clen > 90 * 1024 * 1024:
            raise ValueError("Payload too large (> 90 MB).")
        return json.loads(self.rfile.read(clen).decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html")
            return

        if path.startswith("/static/") or path.startswith("/vendor/"):
            rel = path[len("/static/"):] if path.startswith("/static/") else path.lstrip("/")
            target = (STATIC_DIR / rel).resolve()
            try:
                target.relative_to(STATIC_DIR.resolve())
            except ValueError:
                self._send_json({"error": "Forbidden"}, 403)
                return
            cc = "public, max-age=3600" if path.startswith("/vendor/") else "no-store"
            self._send_file(target, cache_control=cc)
            return

        if path == "/api/doctor":
            doc = dict(_get_doctor(force=qs.get("refresh", ["0"])[0] == "1"))
            doc["worker_warm"] = WARM_WORKER.loaded
            self._send_json(doc)
            return

        if path == "/api/mv-status":
            self._send_json(get_mv_status())
            return

        if path == "/api/storage":
            self._send_json({
                "path": str(STORAGE_DIR),
                "default_path": str((HERE / "output").resolve()),
                "env_override": bool(os.environ.get("TRIPOSG_OUTPUT_DIR", "").strip()),
                "model_count": len(_list_models()),
            })
            return

        if path == "/api/rig-presets":
            self._send_json({"presets": _load_rig_presets(), "builtin_presets": BUILTIN_RIG_PRESETS})
            return

        if path == "/api/anim-library":
            self._send_json({
                "clips": _scan_anim_library(),
                "packs": CC0_ANIM_PACKS,
                "library_dir": str(ANIM_LIB_DIR),
            })
            return

        if path == "/api/settings":
            cfg = _load_studio_config()
            weights_dir = Path(os.environ.get("TRIPOSG_WEIGHTS_DIR") or cfg.get("weights_dir") or (HERE / "weights")).resolve()
            self._send_json({
                "weights_dir": str(weights_dir),
                "output_dir": str(STORAGE_DIR),
                "device": REQ_DEVICE,
                "blender_bin": os.environ.get("BLENDER_BIN") or cfg.get("blender_bin") or (locate_blender() or ""),
                "prefs": {**DEFAULT_PREFS, **(cfg.get("prefs") if isinstance(cfg.get("prefs"), dict) else {})},
                "caches": scan_caches(weights_dir, STORAGE_DIR),
                "env_overrides": {
                    "weights_dir": bool(os.environ.get("TRIPOSG_WEIGHTS_DIR", "").strip()) and os.environ.get("TRIPOSG_WEIGHTS_DIR", "").strip() != str(cfg.get("weights_dir") or ""),
                    "output_dir": bool(os.environ.get("TRIPOSG_OUTPUT_DIR", "").strip()),
                },
            })
            return

        if path == "/api/batch":
            with BATCH_LOCK:
                self._send_json(dict(BATCH_STATE))
            return

        if path == "/api/models":
            self._send_json({"models": _list_models()})
            return

        if path == "/api/job":
            with JOB_LOCK:
                snap = dict(JOB_STATE)
                snap["logs"] = list(JOB_STATE["logs"][-120:])
            snap["worker_warm"] = WARM_WORKER.loaded
            if snap["started_at"]:
                snap["elapsed_s"] = round(max(0.0, (snap["finished_at"] or time.time()) - snap["started_at"]), 1)
            else:
                snap["elapsed_s"] = 0.0
            self._send_json(snap)
            return

        m = re.match(r"^/api/files/([a-zA-Z0-9_-]+)/([a-z_]+)$", path)
        if m:
            model_id, key = m.group(1), m.group(2)
            if key not in ALLOWED_KEYS:
                self._send_json({"error": "Invalid file key"}, 400)
                return
            resolved = _resolve_model_entry(model_id)
            if not resolved:
                self._send_json({"error": "Model not found"}, 404)
                return
            folder, files, _builtin = resolved
            fp = files.get(key)
            if not fp or not fp.is_file():
                self._send_json({"error": f"Asset '{key}' not found"}, 404)
                return
            dl_name = None
            if qs.get("download", ["0"])[0] == "1":
                dl_stem = model_id
                mp = folder / "meta.json"
                if mp.is_file():
                    try:
                        m_name = str(json.loads(mp.read_text(encoding="utf-8")).get("name") or "").strip()
                        if m_name:
                            dl_stem = _slugify(m_name)
                    except Exception:
                        pass
                dl_name = f"{dl_stem}_{key}{fp.suffix}"
            self._send_file(fp, cache_control="no-store", download_name=dl_name)
            return

        m_rs = re.match(r"^/api/ref-sheet/([a-zA-Z0-9_-]+)$", path)
        if m_rs:
            model_id = m_rs.group(1)
            mode = qs.get("mode", ["textured"])[0].strip().lower()
            if mode not in ("textured", "clay"):
                mode = "textured"
            resolved = _resolve_model_entry(model_id)
            if not resolved:
                self._send_json({"error": "Model not found"}, 404)
                return
            folder, files, _builtin = resolved
            glb_p = files.get("baked") or files.get("rigged") or files.get("animated") or files.get("raw")
            if not glb_p or not glb_p.is_file():
                self._send_json({"error": "No GLB mesh available for 4-View Sheet."}, 404)
                return
            try:
                out_png = folder / f"_ref_sheet_{mode}.png"
                render_4view_sheet(
                    glb_p,
                    out_png,
                    atlas_path=files.get("atlas"),
                    cell_size=512,
                    mode=mode,
                )
                dl = f"{model_id}_4view_{mode}.png" if qs.get("download", ["0"])[0] == "1" else None
                self._send_file(out_png, cache_control="no-store", download_name=dl)
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return

        m_uv = re.match(r"^/api/uv-template/([a-zA-Z0-9_-]+)$", path)
        if m_uv:
            model_id = m_uv.group(1)
            overlay = qs.get("atlas", ["1"])[0] != "0"
            resolved = _resolve_model_entry(model_id)
            if not resolved:
                self._send_json({"error": "Model not found"}, 404)
                return
            folder, files, _builtin = resolved
            glb_p = files.get("baked") or files.get("rigged") or files.get("animated")
            if not glb_p or not glb_p.is_file():
                self._send_json({"error": "No baked GLB available for UV template."}, 404)
                return
            try:
                out_png = folder / ("_uv_template_atlas.png" if overlay else "_uv_template_wire.png")
                build_uv_template_png(glb_p, out_png, atlas_path=files.get("atlas"), tex_size=1024, overlay_atlas=overlay)
                dl = f"{model_id}_uv_wire.png" if qs.get("download", ["0"])[0] == "1" else None
                self._send_file(out_png, cache_control="no-store", download_name=dl)
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return

        self._send_json({"error": "Not found"}, 404)

    def do_POST(self) -> None:
        global STORAGE_DIR, REQ_DEVICE
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()
        except Exception as e:
            self._send_json({"error": f"Invalid JSON body: {e}"}, 400)
            return

        if path == "/api/mv-views":
            import tempfile as _tf

            if _is_job_running():
                self._send_json({"ok": False, "error": "Another job is already running."}, 409)
                return
            st = get_mv_status()
            if not st["ready"]:
                self._send_json({"ok": False, "error": st["message"], "status": st}, 400)
                return
            img_data = body.get("image_data_url")
            model_id = str(body.get("model_id") or "").strip() or None
            prompt = str(body.get("prompt") or "").strip()
            seed = int(body.get("seed", 42))
            quality = str(body.get("quality") or "balanced").strip().lower()
            if quality not in MV_QUALITY_STEPS:
                quality = "balanced"
            overwrite = bool(body.get("overwrite", False))
            auto_rebake = bool(body.get("auto_rebake", False))

            tmp_dir = Path(_tf.mkdtemp(prefix="triposg_mvreq_"))
            src_path: Optional[Path] = None
            model_folder: Optional[Path] = None
            rebake_cfg: Optional[Dict[str, Any]] = None
            if model_id:
                resolved = _resolve_model_entry(model_id)
                if resolved:
                    model_folder = resolved[0]
                    if resolved[1].get("front") and resolved[1]["front"].is_file():
                        src_path = resolved[1]["front"]
                    meta_p = model_folder / "meta.json"
                    if meta_p.is_file():
                        try:
                            rebake_cfg = dict(json.loads(meta_p.read_text(encoding="utf-8")).get("params") or {})
                        except Exception:
                            rebake_cfg = {}
            if isinstance(img_data, str) and img_data.startswith("data:image/"):
                src_path = tmp_dir / "front.png"
                try:
                    _decode_data_url_to_png(img_data, src_path)
                except Exception as e:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    self._send_json({"ok": False, "error": f"Invalid front image: {e}"}, 400)
                    return
            if not src_path or not src_path.is_file():
                shutil.rmtree(tmp_dir, ignore_errors=True)
                self._send_json({"ok": False, "error": "Load or drop a FRONT concept image first."}, 400)
                return

            if isinstance(body.get("rebake_params"), dict) and rebake_cfg is not None:
                rebake_cfg.update(body["rebake_params"])

            job_kind = "ai_repair" if (auto_rebake and model_folder is not None and (model_folder / "raw_triposg.glb").is_file()) else "mv_views"
            with JOB_LOCK:
                if JOB_STATE["status"] == "running":
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    self._send_json({"ok": False, "error": "Another job is already running."}, 409)
                    return
                CANCEL_EVENT.clear()
                JOB_STATE.update({
                    "status": "running",
                    "kind": job_kind,
                    "stage": "Queued AI multi-view generation...",
                    "progress": 3,
                    "model_id": model_id,
                    "final_view": "baked" if job_kind == "ai_repair" else None,
                    "mv_views": None,
                    "mv_overwrite": overwrite,
                    "started_at": time.time(),
                    "finished_at": None,
                    "error": None,
                    "logs": [f"[STUDIO] Starting {'AI Seam Repair (MV-Adapter → Seamless Blend)' if job_kind == 'ai_repair' else 'AI Views (MV-Adapter)'} — first run downloads ~7.5 GB weights into .hf_cache."],
                })
            threading.Thread(
                target=_run_mv_views_job,
                args=(model_id, model_folder, src_path, tmp_dir, prompt, seed, overwrite, auto_rebake, rebake_cfg, quality),
                daemon=True,
            ).start()
            self._send_json({"ok": True, "status": "running", "kind": job_kind, "model_id": model_id}, 202)
            return

        if path == "/api/mask-preview":
            import tempfile as _tf
            import numpy as _np
            from PIL import Image as _Image

            remove_holes = bool(body.get("remove_holes", True))
            erode_px = max(0, min(3, int(body.get("erode_px", 1))))
            img_data = body.get("image_data_url")
            model_id = str(body.get("model_id") or "")
            slot = str(body.get("slot") or "front")
            if slot not in ("front", "back", "left", "right", "top"):
                self._send_json({"error": "Invalid slot."}, 400)
                return

            tmp_file = None
            src_path: Optional[Path] = None
            try:
                if img_data:
                    tf = _tf.NamedTemporaryFile(prefix="triposg_mprev_", suffix=".png", delete=False)
                    tmp_file = Path(tf.name)
                    tf.close()
                    _decode_data_url_to_png(str(img_data), tmp_file)
                    src_path = tmp_file
                elif model_id:
                    resolved = _resolve_model_entry(model_id)
                    if not resolved:
                        self._send_json({"error": "Model not found."}, 404)
                        return
                    fp = resolved[1].get(slot)
                    if not fp or not fp.is_file():
                        self._send_json({"error": f"Slot '{slot}' has no image."}, 404)
                        return
                    src_path = fp
                else:
                    self._send_json({"error": "Provide image_data_url or model_id+slot."}, 400)
                    return

                rgb, fg, info = _extract_fg_mask(src_path, remove_holes=remove_holes, erode_px=erode_px, return_info=True)
                h, w = rgb.shape[:2]
                max_dim = 512
                if max(h, w) > max_dim:
                    sc = max_dim / float(max(h, w))
                    nw, nh = max(1, int(round(w * sc))), max(1, int(round(h * sc)))
                    rgb_s = _np.asarray(_Image.fromarray(rgb, mode="RGB").resize((nw, nh), _Image.Resampling.BILINEAR))
                    fg_s = _np.asarray(_Image.fromarray((fg.astype(_np.uint8) * 255), mode="L").resize((nw, nh), _Image.Resampling.NEAREST)) > 127
                else:
                    rgb_s, fg_s = rgb, fg
                if remove_holes:
                    _, fg_nh = _extract_fg_mask(src_path, remove_holes=False, erode_px=erode_px)
                    if fg_nh.shape != fg_s.shape:
                        fg_nh_s = _np.asarray(_Image.fromarray((fg_nh.astype(_np.uint8) * 255), mode="L").resize((fg_s.shape[1], fg_s.shape[0]), _Image.Resampling.NEAREST)) > 127
                    else:
                        fg_nh_s = fg_nh
                    hole_mask = fg_nh_s & (~fg_s)
                else:
                    hole_mask = _np.zeros_like(fg_s)

                outer_bg = (~fg_s) & (~hole_mask)
                overlay = rgb_s.astype(_np.float32).copy()
                yy, xx = _np.mgrid[:overlay.shape[0], :overlay.shape[1]]
                chk = (((xx // 8) + (yy // 8)) % 2).astype(_np.float32)
                bg_tint = _np.where(chk[..., None] > 0.5, _np.array([150.0, 28.0, 42.0]), _np.array([85.0, 16.0, 28.0]))
                overlay[outer_bg] = overlay[outer_bg] * 0.28 + bg_tint[outer_bg] * 0.72
                overlay[hole_mask] = overlay[hole_mask] * 0.15 + _np.array([255.0, 40.0, 220.0]) * 0.85
                overlay_u8 = _np.clip(overlay, 0, 255).astype(_np.uint8)
                mask_u8 = _np.where(fg_s, 255, 0).astype(_np.uint8)

                def _to_data_url(pil_img) -> str:
                    buf = io.BytesIO()
                    pil_img.save(buf, format="PNG")
                    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

                self._send_json({
                    **info,
                    "width": int(w),
                    "height": int(h),
                    "mask_data_url": _to_data_url(_Image.fromarray(mask_u8, mode="L")),
                    "overlay_data_url": _to_data_url(_Image.fromarray(overlay_u8, mode="RGB")),
                })
            except Exception as e:
                self._send_json({"error": f"Mask preview failed: {e}"}, 500)
            finally:
                if tmp_file and tmp_file.is_file():
                    try:
                        tmp_file.unlink()
                    except Exception:
                        pass
            return

        if path == "/api/generate":
            if _is_job_running():
                self._send_json({"error": "Another job is already running."}, 409)
                return
            if not body.get("front_data_url"):
                self._send_json({"error": "Front image is required."}, 400)
                return
            raw_name = str(body.get("name") or "model").strip() or "model"
            model_id = f"{_slugify(raw_name)}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
            folder = STORAGE_DIR / model_id
            folder.mkdir(parents=True, exist_ok=True)
            try:
                _decode_data_url_to_png(body["front_data_url"], folder / "front.png")
                for slot in ("back", "left", "right", "top", "normal", "normal_back"):
                    if body.get(f"{slot}_data_url"):
                        _decode_data_url_to_png(body[f"{slot}_data_url"], folder / f"{slot}.png")
            except Exception as e:
                shutil.rmtree(folder, ignore_errors=True)
                self._send_json({"error": f"Failed to decode image: {e}"}, 400)
                return

            mode = str(body.get("mode") or "creature")
            if mode not in ("creature", "prop", "hand", "head", "modular", "ps1", "raw"):
                mode = "creature"
            front_axis = str(body.get("front_axis") or "-y")
            if front_axis not in ("-y", "+y", "-x", "+x"):
                front_axis = "-y"
            uv_mode = str(body.get("uv_mode") or "blend")
            if uv_mode not in ("front_back", "quad", "box", "blend"):
                uv_mode = "blend"
            pivot = str(body.get("pivot") or ("wrist" if mode == "hand" else "bottom"))
            if pivot not in ("bottom", "center", "handle", "wrist"):
                pivot = "bottom"
            scale_mode = str(body.get("scale_mode") or ("longest" if mode == "hand" else ("grid" if mode == "modular" else "height")))
            if scale_mode not in ("height", "longest", "grid"):
                scale_mode = "height"
            snap_grid = max(0.1, min(20.0, float(body.get("snap_grid", 2.0))))
            visual_style = str(body.get("visual_style") or ("ps1_retro" if body.get("ps1") or mode == "ps1" else "pbr_clean"))
            if visual_style not in VALID_STYLES:
                visual_style = "pbr_clean"
            normal_mode = str(body.get("normal_mode") or "project")
            if normal_mode not in ("project", "uv"):
                normal_mode = "project"
            normal_strength = max(0.0, min(2.0, float(body.get("normal_strength", 1.0))))
            auto_pbr = bool(body.get("auto_pbr", False))
            def_faces = 6000 if mode in ("prop", "modular") else (1800 if mode == "ps1" else 8000)
            def_tex = 256 if mode == "ps1" else 512
            def_h = 0.42 if mode == "hand" else (0.38 if mode == "head" else (1.0 if mode == "prop" else 1.75))
            params = {
                "steps": max(5, min(100, int(body.get("steps", 35)))),
                "octree_depth": int(body.get("octree_depth", 8)) if int(body.get("octree_depth", 8)) in (7, 8, 9, 10) else 8,
                "seed": int(body.get("seed", 42)),
                "target_faces": max(0, min(100000, int(body.get("target_faces", def_faces)))),
                "target_height": max(0.05, min(20.0, float(body.get("target_height", def_h)))),
                "scale_mode": scale_mode,
                "snap_grid": snap_grid,
                "tex_size": int(body.get("tex_size", def_tex)) if int(body.get("tex_size", def_tex)) in (128, 256, 512, 1024) else def_tex,
                "visual_style": visual_style,
                "ps1": (visual_style == "ps1_retro"),
                "uv_mode": uv_mode,
                "pivot": pivot,
                "normal_mode": normal_mode,
                "normal_strength": normal_strength,
                "auto_pbr": auto_pbr,
                "remove_holes": bool(body.get("remove_holes", True)),
                "erode_px": max(0, min(3, int(body.get("erode_px", 1)))),
                "hole_fill": "inpaint" if str(body.get("hole_fill", "voronoi")).lower() == "inpaint" else "voronoi",
                "mesh_repair": str(body.get("mesh_repair", "auto")).lower() if str(body.get("mesh_repair", "auto")).lower() in ("auto", "solid", "remesh", "direct") else "auto",
                "bg_remove": str(body.get("bg_remove", "auto")) if str(body.get("bg_remove", "auto")) in ("auto", "rembg", "none") else "auto",
                "front_axis": front_axis,
                "optimize": bool(body.get("optimize", False)),
            }
            _save_meta(folder, raw_name, mode, params)

            auto_rig = bool(body.get("auto_rig", False)) and mode != "raw"
            raw_rig = body.get("rig") if isinstance(body.get("rig"), dict) else {}
            r_preset = str(raw_rig.get("preset") or "biped").lower()
            if r_preset not in RIG_PRESETS:
                r_preset = "biped"
            r_mode = str(raw_rig.get("rig_mode") or "blender_auto").lower()
            if r_mode not in RIG_MODES:
                r_mode = "blender_auto"
            rig_cfg = {
                "preset": r_preset,
                "rig_mode": r_mode,
                "normalize": bool(raw_rig.get("normalize", True)),
                "hip_offset": max(-0.15, min(0.15, float(raw_rig.get("hip_offset", 0.0)))),
                "shoulder_offset": max(-0.15, min(0.15, float(raw_rig.get("shoulder_offset", 0.0)))),
                "shoulder_scale": max(0.65, min(1.40, float(raw_rig.get("shoulder_scale", 1.0)))),
                "leg_scale": max(0.65, min(1.50, float(raw_rig.get("leg_scale", 1.0)))),
                "tail_pitch": max(-0.45, min(0.45, float(raw_rig.get("tail_pitch", 0.0)))),
                "joint_overrides": _sanitize_joint_overrides(raw_rig.get("joint_overrides")),
            }
            if r_preset == "prop" or r_mode == "none":
                auto_rig = False

            auto_animate = bool(body.get("auto_animate", False)) and auto_rig
            raw_anim = body.get("animate") if isinstance(body.get("animate"), dict) else {}
            raw_clips = raw_anim.get("clips")
            anim_clips = [str(c) for c in raw_clips if str(c) in ANIM_VALID_CLIPS] if isinstance(raw_clips, list) else list(ANIM_DEFAULT_CLIPS)

            ext_tmp_path: Optional[Path] = None
            ext_is_temp = True
            lib_rel = raw_anim.get("anim_library_rel") if auto_animate else None
            ext_data_url = raw_anim.get("external_data_url") if auto_animate else None
            if lib_rel:
                resolved_lib = _resolve_anim_library_file(str(lib_rel))
                if resolved_lib:
                    ext_tmp_path = resolved_lib
                    ext_is_temp = False
                else:
                    _append_log(f"[STUDIO] Anim library clip not found: {lib_rel}")
            elif ext_data_url:
                try:
                    fname = str(raw_anim.get("external_filename") or "clip.glb").lower()
                    ext = ".fbx" if fname.endswith(".fbx") else (".gltf" if fname.endswith(".gltf") else ".glb")
                    payload_b64 = ext_data_url.split(",", 1)[1] if "," in ext_data_url else ext_data_url
                    ext_tmp_path = folder / f"_tmp_ext_anim_{int(time.time())}{ext}"
                    ext_tmp_path.write_bytes(base64.b64decode(payload_b64))
                except Exception as e:
                    if ext_tmp_path and ext_tmp_path.is_file():
                        ext_tmp_path.unlink(missing_ok=True)
                    ext_tmp_path = None
                    _append_log(f"[STUDIO] External anim skipped ({e})")

            anim_cfg = {
                "clips": anim_clips,
                "in_place": bool(raw_anim.get("in_place", True)),
                "external_anim_path": str(ext_tmp_path) if ext_tmp_path else None,
                "external_anim_is_temp": ext_is_temp,
            }

            with JOB_LOCK:
                if JOB_STATE["status"] == "running":
                    if ext_is_temp and ext_tmp_path and ext_tmp_path.is_file():
                        ext_tmp_path.unlink(missing_ok=True)
                    self._send_json({"error": "Another job is already running."}, 409)
                    return
                CANCEL_EVENT.clear()
                chain_desc = ""
                if auto_animate:
                    chain_desc = f" -> rig({r_preset}) -> animate({len(anim_clips)} clips)"
                elif auto_rig:
                    chain_desc = f" -> rig({r_preset})"
                JOB_STATE.update({
                    "status": "running", "kind": "generate", "stage": "Queued...",
                    "progress": 2, "model_id": model_id, "final_view": None, "started_at": time.time(),
                    "finished_at": None, "error": None,
                    "logs": [f"[STUDIO] Starting generation: {raw_name} ({model_id}){chain_desc}"],
                })
            cfg = {**params, "mode": mode, "auto_rig": auto_rig, "rig": rig_cfg, "auto_animate": auto_animate, "animate": anim_cfg}
            threading.Thread(target=_run_generate_job, args=(model_id, folder, cfg), daemon=True).start()
            self._send_json({"model_id": model_id, "status": "running"}, 202)
            return

        if path == "/api/rebake":
            if _is_job_running():
                self._send_json({"error": "Another job is already running."}, 409)
                return
            src_id = str(body.get("model_id") or "")
            resolved = _resolve_model_entry(src_id)
            if not resolved:
                self._send_json({"error": "Model not found."}, 404)
                return
            folder, files, _builtin = resolved
            if not (files["raw"] and files["raw"].is_file()):
                self._send_json({"error": "Model has no raw_triposg.glb to re-bake."}, 400)
                return
            try:
                if body.get("front_data_url"):
                    _decode_data_url_to_png(body["front_data_url"], folder / "front.png")
                for slot in ("back", "left", "right", "top", "normal", "normal_back"):
                    if body.get(f"clear_{slot}") and (folder / f"{slot}.png").is_file():
                        (folder / f"{slot}.png").unlink()
                    elif body.get(f"{slot}_data_url"):
                        _decode_data_url_to_png(body[f"{slot}_data_url"], folder / f"{slot}.png")
            except Exception as e:
                self._send_json({"error": f"Failed to decode image: {e}"}, 400)
                return

            mode = str(body.get("mode") or "creature")
            if mode not in ("creature", "prop", "hand", "head", "modular", "ps1"):
                mode = "creature"
            front_axis = str(body.get("front_axis") or "-y")
            if front_axis not in ("-y", "+y", "-x", "+x"):
                front_axis = "-y"
            uv_mode = str(body.get("uv_mode") or "blend")
            if uv_mode not in ("front_back", "quad", "box", "blend"):
                uv_mode = "blend"
            pivot = str(body.get("pivot") or ("wrist" if mode == "hand" else "bottom"))
            if pivot not in ("bottom", "center", "handle", "wrist"):
                pivot = "bottom"
            scale_mode = str(body.get("scale_mode") or ("longest" if mode == "hand" else ("grid" if mode == "modular" else "height")))
            if scale_mode not in ("height", "longest", "grid"):
                scale_mode = "height"
            snap_grid = max(0.1, min(20.0, float(body.get("snap_grid", 2.0))))
            visual_style = str(body.get("visual_style") or ("ps1_retro" if body.get("ps1") or mode == "ps1" else "pbr_clean"))
            if visual_style not in VALID_STYLES:
                visual_style = "pbr_clean"
            normal_mode = str(body.get("normal_mode") or "project")
            if normal_mode not in ("project", "uv"):
                normal_mode = "project"
            normal_strength = max(0.0, min(2.0, float(body.get("normal_strength", 1.0))))
            auto_pbr = bool(body.get("auto_pbr", False))
            params = {
                "steps": int(body.get("steps", 35)),
                "octree_depth": int(body.get("octree_depth", 8)) if int(body.get("octree_depth", 8)) in (7, 8, 9, 10) else 8,
                "seed": int(body.get("seed", 42)),
                "target_faces": max(0, min(100000, int(body.get("target_faces", 6000 if mode in ("prop", "modular") else 8000)))),
                "target_height": max(0.05, min(20.0, float(body.get("target_height", 0.42 if mode == "hand" else (1.0 if mode == "prop" else 1.75))))),
                "scale_mode": scale_mode,
                "snap_grid": snap_grid,
                "tex_size": int(body.get("tex_size", 512)) if int(body.get("tex_size", 512)) in (128, 256, 512, 1024) else 512,
                "visual_style": visual_style,
                "ps1": (visual_style == "ps1_retro"),
                "uv_mode": uv_mode,
                "pivot": pivot,
                "normal_mode": normal_mode,
                "normal_strength": normal_strength,
                "auto_pbr": auto_pbr,
                "remove_holes": bool(body.get("remove_holes", True)),
                "erode_px": max(0, min(3, int(body.get("erode_px", 1)))),
                "hole_fill": "inpaint" if str(body.get("hole_fill", "voronoi")).lower() == "inpaint" else "voronoi",
                "mesh_repair": str(body.get("mesh_repair", "auto")).lower() if str(body.get("mesh_repair", "auto")).lower() in ("auto", "solid", "remesh", "direct") else "auto",
                "bg_remove": str(body.get("bg_remove", "auto")),
                "front_axis": front_axis,
                "optimize": bool(body.get("optimize", False)),
            }
            model_name = src_id
            meta_path = folder / "meta.json"
            if meta_path.is_file():
                try:
                    model_name = json.loads(meta_path.read_text(encoding="utf-8")).get("name") or src_id
                except Exception:
                    pass
            _save_meta(folder, model_name, mode, params)
            with JOB_LOCK:
                if JOB_STATE["status"] == "running":
                    self._send_json({"error": "Another job is already running."}, 409)
                    return
                CANCEL_EVENT.clear()
                JOB_STATE.update({
                    "status": "running", "kind": "rebake", "stage": "Queued re-bake...",
                    "progress": 10, "model_id": src_id, "started_at": time.time(),
                    "finished_at": None, "error": None,
                    "logs": [f"[STUDIO] Starting re-bake: {src_id}"],
                })
            threading.Thread(target=_run_rebake_job, args=(src_id, folder, params), daemon=True).start()
            self._send_json({"model_id": src_id, "status": "running"}, 202)
            return

        if path == "/api/rig":
            if _is_job_running():
                self._send_json({"error": "Another job is already running."}, 409)
                return
            src_id = str(body.get("model_id") or "")
            resolved = _resolve_model_entry(src_id)
            if not resolved:
                self._send_json({"error": "Model not found."}, 404)
                return
            folder, files, _builtin = resolved
            if not ((files["baked"] and files["baked"].is_file()) or (files["raw"] and files["raw"].is_file())):
                self._send_json({"error": "Model has no GLB mesh to rig."}, 400)
                return
            preset = str(body.get("preset") or "biped").lower()
            if preset not in RIG_PRESETS:
                preset = "biped"
            rig_mode = str(body.get("rig_mode") or "blender_auto").lower()
            if rig_mode not in RIG_MODES:
                rig_mode = "blender_auto"
            front_axis = str(body.get("front_axis") or "-y")
            if front_axis not in ("-y", "+y", "-x", "+x"):
                front_axis = "-y"
            raw_anim = body.get("animate") if isinstance(body.get("animate"), dict) else {}
            raw_clips = raw_anim.get("clips")
            anim_clips = [str(c) for c in raw_clips if str(c) in ANIM_VALID_CLIPS] if isinstance(raw_clips, list) else list(ANIM_DEFAULT_CLIPS)
            rig_cfg = {
                "preset": preset,
                "rig_mode": rig_mode,
                "normalize": bool(body.get("normalize", True)),
                "front_axis": front_axis,
                "hip_offset": max(-0.15, min(0.15, float(body.get("hip_offset", 0.0)))),
                "shoulder_offset": max(-0.15, min(0.15, float(body.get("shoulder_offset", 0.0)))),
                "shoulder_scale": max(0.65, min(1.40, float(body.get("shoulder_scale", 1.0)))),
                "leg_scale": max(0.65, min(1.50, float(body.get("leg_scale", 1.0)))),
                "tail_pitch": max(-0.45, min(0.45, float(body.get("tail_pitch", 0.0)))),
                "joint_overrides": _sanitize_joint_overrides(body.get("joint_overrides")),
                "auto_animate": bool(body.get("auto_animate", False)),
                "animate": {
                    "clips": anim_clips,
                    "in_place": bool(raw_anim.get("in_place", True)),
                },
            }
            with JOB_LOCK:
                if JOB_STATE["status"] == "running":
                    self._send_json({"error": "Another job is already running."}, 409)
                    return
                CANCEL_EVENT.clear()
                JOB_STATE.update({
                    "status": "running", "kind": "rig", "stage": "Queued auto-rig...",
                    "progress": 10, "model_id": src_id, "started_at": time.time(),
                    "finished_at": None, "error": None,
                    "logs": [f"[STUDIO] Starting auto-rig: {src_id} (preset={preset}, mode={rig_mode})"],
                })
            threading.Thread(target=_run_rig_job, args=(src_id, folder, rig_cfg), daemon=True).start()
            self._send_json({"model_id": src_id, "status": "running"}, 202)
            return

        if path == "/api/anim-library/import":
            fname = str(body.get("filename") or "").strip()
            data_url = str(body.get("data_url") or "")
            if not fname or not data_url:
                self._send_json({"ok": False, "error": "Missing animation filename or file data."}, 400)
                return
            try:
                payload_b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
                raw_bytes = base64.b64decode(payload_b64)
                res = _import_anim_library_bytes(fname, raw_bytes)
                self._send_json(res, 200)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 400)
            return

        if path == "/api/animate":
            if _is_job_running():
                self._send_json({"error": "Another job is already running."}, 409)
                return
            src_id = str(body.get("model_id") or "")
            resolved = _resolve_model_entry(src_id)
            if not resolved:
                self._send_json({"error": "Model not found."}, 404)
                return
            folder, files, _builtin = resolved
            if not (files["rigged"] and files["rigged"].is_file()):
                self._send_json({"error": "Model has no rigged.glb yet — click Auto-Rig Model first."}, 400)
                return
            raw_clips = body.get("clips")
            clips = [str(c) for c in raw_clips if str(c) in ANIM_VALID_CLIPS] if isinstance(raw_clips, list) else list(ANIM_DEFAULT_CLIPS)

            ext_tmp_path: Optional[Path] = None
            ext_is_temp = True
            if body.get("anim_library_rel"):
                resolved_lib = _resolve_anim_library_file(str(body["anim_library_rel"]))
                if not resolved_lib:
                    self._send_json({"error": "Selected CC0 library animation file was not found."}, 404)
                    return
                ext_tmp_path = resolved_lib
                ext_is_temp = False
            elif body.get("external_data_url"):
                try:
                    fname = str(body.get("external_filename") or "clip.glb").lower()
                    ext = ".fbx" if fname.endswith(".fbx") else (".gltf" if fname.endswith(".gltf") else ".glb")
                    payload_b64 = body["external_data_url"].split(",", 1)[1] if "," in body["external_data_url"] else body["external_data_url"]
                    ext_tmp_path = folder / f"_tmp_ext_anim_{int(time.time())}{ext}"
                    ext_tmp_path.write_bytes(base64.b64decode(payload_b64))
                except Exception as e:
                    if ext_tmp_path and ext_tmp_path.is_file():
                        ext_tmp_path.unlink(missing_ok=True)
                    self._send_json({"error": f"Failed to decode external clip: {e}"}, 400)
                    return

            if not clips and not ext_tmp_path:
                self._send_json({"error": "Select at least one clip or attach a .glb/.fbx file."}, 400)
                return
            with JOB_LOCK:
                if JOB_STATE["status"] == "running":
                    if ext_is_temp and ext_tmp_path and ext_tmp_path.is_file():
                        ext_tmp_path.unlink(missing_ok=True)
                    self._send_json({"error": "Another job is already running."}, 409)
                    return
                CANCEL_EVENT.clear()
                JOB_STATE.update({
                    "status": "running", "kind": "animate", "stage": "Queued animation bake...",
                    "progress": 10, "model_id": src_id, "started_at": time.time(),
                    "finished_at": None, "error": None,
                    "logs": [f"[STUDIO] Starting animation bake: {src_id} (clips={clips or 'external-only'})"],
                })
            anim_cfg = {
                "clips": clips,
                "in_place": bool(body.get("in_place", True)),
                "external_anim_path": str(ext_tmp_path) if ext_tmp_path else None,
                "external_anim_is_temp": ext_is_temp,
            }
            threading.Thread(target=_run_animate_job, args=(src_id, folder, anim_cfg), daemon=True).start()
            self._send_json({"model_id": src_id, "status": "running"}, 202)
            return

        if path == "/api/export-pack":
            if _is_job_running():
                self._send_json({"error": "Another job is already running."}, 409)
                return
            model_id = str(body.get("model_id") or "")
            engine = str(body.get("engine") or "generic").strip().lower()
            resolved = _resolve_model_entry(model_id)
            if not resolved:
                self._send_json({"error": "Model not found."}, 404)
                return
            folder, _files, _is_builtin = resolved
            out_zip = folder / "gamepack.zip"
            try:
                res = export_game_pack(folder, model_id, out_zip, engine=engine, on_line=_append_log, on_proc=_set_active_proc)
                res["download_url"] = f"/api/files/{model_id}/gamepack?download=1"
                self._send_json(res, 200)
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return

        if path == "/api/ref-sheet/import":
            model_id = str(body.get("model_id") or "")
            data_url = str(body.get("image_data_url") or "")
            if not data_url.startswith("data:image/"):
                self._send_json({"ok": False, "error": "Missing 4-view sheet image."}, 400)
                return
            resolved = _resolve_model_entry(model_id)
            if not resolved:
                self._send_json({"ok": False, "error": "Model not found."}, 404)
                return
            folder, _files, builtin = resolved
            if builtin:
                self._send_json({"ok": False, "error": "Built-in models are read-only."}, 400)
                return
            try:
                raw_sheet = folder / "_ref_sheet_imported.png"
                _decode_data_url_to_png(data_url, raw_sheet)
                saved = slice_4view_sheet(raw_sheet, folder)
                views_b64: Dict[str, str] = {}
                for slot, fp in saved.items():
                    views_b64[slot] = "data:image/png;base64," + base64.b64encode(fp.read_bytes()).decode("ascii")
                self._send_json({"ok": True, "model_id": model_id, "views": views_b64})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 500)
            return

        if path == "/api/atlas-save":
            model_id = str(body.get("model_id") or "")
            data_url = str(body.get("atlas_data_url") or "")
            if not data_url.startswith("data:image/"):
                self._send_json({"ok": False, "error": "Missing atlas image data."}, 400)
                return
            resolved = _resolve_model_entry(model_id)
            if not resolved:
                self._send_json({"ok": False, "error": "Model not found."}, 404)
                return
            folder, _files, builtin = resolved
            if builtin:
                self._send_json({"ok": False, "error": "Built-in models are read-only."}, 400)
                return
            atlas_p = folder / "atlas.png"
            try:
                _decode_data_url_to_png(data_url, atlas_p)
                png_bytes = atlas_p.read_bytes()
                updated = []
                for gname in ("model.glb", "rigged.glb", "animated.glb"):
                    gp = folder / gname
                    if gp.is_file() and replace_glb_albedo_png(gp, png_bytes):
                        updated.append(gname)
                self._send_json({"ok": True, "model_id": model_id, "updated_glbs": updated})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 500)
            return

        if path == "/api/settings":
            if _is_job_running():
                self._send_json({"ok": False, "error": "Wait for the active job to finish before changing settings."}, 409)
                return
            cfg = _load_studio_config()
            if "weights_dir" in body and str(body["weights_dir"]).strip():
                wd = Path(str(body["weights_dir"]).strip()).expanduser().resolve()
                wd.mkdir(parents=True, exist_ok=True)
                cfg["weights_dir"] = str(wd)
                os.environ["TRIPOSG_WEIGHTS_DIR"] = str(wd)
            if "output_dir" in body and str(body["output_dir"]).strip():
                od = Path(str(body["output_dir"]).strip()).expanduser().resolve()
                od.mkdir(parents=True, exist_ok=True)
                cfg["output_dir"] = str(od)
                STORAGE_DIR = od
            if "device" in body and str(body["device"]).strip().lower() in ("auto", "cuda", "xpu", "mps", "cpu"):
                dev = str(body["device"]).strip().lower()
                cfg["device"] = dev
                REQ_DEVICE = dev
                os.environ["TRIPOSG_DEVICE"] = dev
            if "blender_bin" in body:
                bb = str(body["blender_bin"]).strip()
                cfg["blender_bin"] = bb
                if bb and Path(bb).is_file():
                    os.environ["BLENDER_BIN"] = bb
            if isinstance(body.get("prefs"), dict):
                prefs = {**DEFAULT_PREFS, **(cfg.get("prefs") if isinstance(cfg.get("prefs"), dict) else {})}
                for k in ("visual_style", "uv_mode", "mv_quality"):
                    if k in body["prefs"]:
                        prefs[k] = str(body["prefs"][k])
                if "target_faces" in body["prefs"]:
                    prefs["target_faces"] = max(400, min(25000, int(body["prefs"]["target_faces"])))
                if "mirror_side" in body["prefs"]:
                    prefs["mirror_side"] = bool(body["prefs"]["mirror_side"])
                if "octree_depth" in body["prefs"]:
                    od_v = int(body["prefs"]["octree_depth"])
                    prefs["octree_depth"] = od_v if od_v in (0, 7, 8, 9, 10) else 0
                cfg["prefs"] = prefs
            _save_studio_config(cfg)
            weights_dir = Path(os.environ.get("TRIPOSG_WEIGHTS_DIR") or (HERE / "weights")).resolve()
            self._send_json({
                "ok": True,
                "models": _list_models(),
                "rig_presets": _load_rig_presets(),
                "caches": scan_caches(weights_dir, STORAGE_DIR),
                "prefs": {**DEFAULT_PREFS, **(cfg.get("prefs") if isinstance(cfg.get("prefs"), dict) else {})},
            })
            return

        if path == "/api/cache/clean":
            if _is_job_running():
                self._send_json({"ok": False, "error": "Wait for the active job to finish before cleaning caches."}, 409)
                return
            target = str(body.get("target") or "").strip().lower()
            res = clean_cache(target)
            if not res.get("ok"):
                self._send_json(res, 400)
                return
            weights_dir = Path(os.environ.get("TRIPOSG_WEIGHTS_DIR") or (HERE / "weights")).resolve()
            res["caches"] = scan_caches(weights_dir, STORAGE_DIR)
            self._send_json(res, 200)
            return

        if path == "/api/mirror":
            if _is_job_running():
                self._send_json({"error": "Another job is already running."}, 409)
                return
            src_id = str(body.get("model_id") or "")
            resolved = _resolve_model_entry(src_id)
            if not resolved:
                self._send_json({"error": "Model not found."}, 404)
                return
            src_folder, _src_files, _builtin = resolved
            meta_f = src_folder / "meta.json"
            base_name = src_id
            if meta_f.is_file():
                try:
                    base_name = json.loads(meta_f.read_text(encoding="utf-8")).get("name") or src_id
                except Exception:
                    pass
            new_name = f"{base_name} (Mirrored)"
            if "Right" in base_name:
                new_name = base_name.replace("Right", "Left")
            elif "Left" in base_name:
                new_name = base_name.replace("Left", "Right")
            dst_id = f"{_slugify(new_name)}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
            dst_folder = STORAGE_DIR / dst_id

            with JOB_LOCK:
                CANCEL_EVENT.clear()
                JOB_STATE.update({
                    "status": "running", "kind": "mirror", "stage": "Mirroring L<->R (Blender)...",
                    "progress": 25, "model_id": dst_id, "final_view": None,
                    "started_at": time.time(), "finished_at": None, "error": None,
                    "logs": [f"[MIRROR] Creating mirrored copy of {src_id} -> {dst_id}"],
                })

            def _run_mirror():
                try:
                    info = mirror_model_folder(src_folder, dst_folder, new_name, on_line=_append_log, on_proc=_set_active_proc)
                    _set_job(
                        status="done",
                        stage=f"Mirrored ({info.get('preset') or 'mesh'})!",
                        progress=100,
                        finished_at=time.time(),
                        model_id=dst_id,
                        final_view=info.get("final_view", "baked"),
                        error=None,
                    )
                except Exception as e:
                    _append_log(f"[ERROR] {e}")
                    _set_job(status="error", stage="Failed", finished_at=time.time(), final_view=None, error=str(e))

            threading.Thread(target=_run_mirror, daemon=True).start()
            self._send_json({"model_id": dst_id, "status": "running"}, 202)
            return

        if path == "/api/batch":
            if _is_job_running():
                self._send_json({"error": "Another job is already running."}, 409)
                return
            items = body.get("items") or []
            settings = body.get("settings") or {}
            if not isinstance(items, list) or not items:
                self._send_json({"error": "Provide at least one image in items[]."}, 400)
                return
            if len(items) > 40:
                self._send_json({"error": "Batch queue capped at 40 items."}, 400)
                return

            with BATCH_LOCK:
                BATCH_STATE["running"] = True
                BATCH_STATE["items"] = [
                    {"index": i, "name": str(it.get("name") or f"item_{i+1}"), "status": "queued", "model_id": None, "error": None}
                    for i, it in enumerate(items)
                ]

            def _run_batch():
                CANCEL_EVENT.clear()
                for idx, it in enumerate(items):
                    if CANCEL_EVENT.is_set():
                        with BATCH_LOCK:
                            BATCH_STATE["items"][idx]["status"] = "canceled"
                        continue
                    with BATCH_LOCK:
                        BATCH_STATE["items"][idx]["status"] = "running"
                    nm = str(it.get("name") or f"batch_{idx+1}").strip() or f"batch_{idx+1}"
                    mid = f"{_slugify(nm)}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}_{idx}"
                    fld = STORAGE_DIR / mid
                    fld.mkdir(parents=True, exist_ok=True)
                    try:
                        _decode_data_url_to_png(it["front_data_url"], fld / "front.png")
                    except Exception as e:
                        shutil.rmtree(fld, ignore_errors=True)
                        with BATCH_LOCK:
                            BATCH_STATE["items"][idx]["status"] = "error"
                            BATCH_STATE["items"][idx]["error"] = str(e)
                        continue
                    mode = str(settings.get("mode") or "prop")
                    vs = str(settings.get("visual_style") or "pbr_clean")
                    if vs not in VALID_STYLES:
                        vs = "pbr_clean"
                    params = {
                        "steps": max(5, min(100, int(settings.get("steps", 35)))),
                        "octree_depth": int(settings.get("octree_depth", 8)) if int(settings.get("octree_depth", 8)) in (7, 8, 9, 10) else 8,
                        "seed": int(settings.get("seed", 42)),
                        "target_faces": int(settings.get("target_faces", 6000)),
                        "target_height": float(settings.get("target_height", 1.0)),
                        "scale_mode": str(settings.get("scale_mode", "height")),
                        "snap_grid": float(settings.get("snap_grid", 2.0)),
                        "tex_size": int(settings.get("tex_size", 512)),
                        "visual_style": vs,
                        "ps1": (vs == "ps1_retro"),
                        "uv_mode": str(settings.get("uv_mode", "blend")),
                        "pivot": str(settings.get("pivot", "bottom")),
                        "normal_mode": "project",
                        "normal_strength": 1.0,
                        "auto_pbr": bool(settings.get("auto_pbr", False)),
                        "remove_holes": bool(settings.get("remove_holes", True)),
                        "erode_px": max(0, min(3, int(settings.get("erode_px", 1)))),
                        "hole_fill": "inpaint" if str(settings.get("hole_fill", "voronoi")).lower() == "inpaint" else "voronoi",
                        "mesh_repair": str(settings.get("mesh_repair", "auto")).lower() if str(settings.get("mesh_repair", "auto")).lower() in ("auto", "solid", "remesh", "direct") else "auto",
                        "bg_remove": str(settings.get("bg_remove", "auto")),
                        "front_axis": str(settings.get("front_axis", "-y")),
                        "optimize": bool(settings.get("optimize", False)),
                    }
                    _save_meta(fld, nm, mode, params)
                    with JOB_LOCK:
                        JOB_STATE.update({
                            "status": "running", "kind": "generate",
                            "stage": f"[Batch {idx+1}/{len(items)}] {nm}...",
                            "progress": 5, "model_id": mid, "final_view": None,
                            "started_at": time.time(), "finished_at": None, "error": None,
                            "logs": [f"[BATCH] ({idx+1}/{len(items)}) Starting {nm} ({mid})"],
                        })
                    rig_s = settings.get("rig") if isinstance(settings.get("rig"), dict) else {}
                    anim_s = settings.get("animate") if isinstance(settings.get("animate"), dict) else {}
                    cfg = {
                        **params,
                        "mode": mode,
                        "auto_rig": bool(settings.get("auto_rig", False)),
                        "rig": rig_s,
                        "auto_animate": bool(settings.get("auto_animate", False)),
                        "animate": anim_s,
                    }
                    _run_generate_job(mid, fld, cfg)
                    with JOB_LOCK:
                        st = JOB_STATE["status"]
                        err = JOB_STATE.get("error")
                    with BATCH_LOCK:
                        BATCH_STATE["items"][idx]["status"] = st
                        BATCH_STATE["items"][idx]["model_id"] = mid
                        BATCH_STATE["items"][idx]["error"] = err
                with BATCH_LOCK:
                    BATCH_STATE["running"] = False

            threading.Thread(target=_run_batch, daemon=True).start()
            self._send_json({"ok": True, "count": len(items)}, 202)
            return

        if path == "/api/worker/unload":
            if _is_job_running():
                self._send_json({"error": "Cancel or wait for the active job before unloading GPU."}, 409)
                return
            WARM_WORKER.unload()
            self._send_json({"ok": True, "worker_warm": False})
            return

        if path == "/api/stage/export":
            if _is_job_running():
                self._send_json({"error": "Another job is already running."}, 409)
                return
            raw_items = body.get("items")
            if not isinstance(raw_items, list) or not raw_items:
                self._send_json({"error": "Add at least one model to the Stage first."}, 400)
                return
            scene_name = str(body.get("name") or "Stage Assembly").strip() or "Stage Assembly"
            resolved_items: List[Dict[str, Any]] = []
            first_thumb: Optional[Path] = None
            for it in raw_items:
                if not isinstance(it, dict):
                    continue
                mid = str(it.get("model_id") or "")
                res_m = _resolve_model_entry(mid)
                if not res_m:
                    continue
                _f, files, _bi = res_m
                pref = str(it.get("variant") or "")
                glb_p = None
                if pref in ("animated", "rigged", "baked", "raw") and files.get(pref) and files[pref].is_file():
                    glb_p = files[pref]
                else:
                    for k in ("animated", "rigged", "baked", "raw"):
                        if files.get(k) and files[k].is_file():
                            glb_p = files[k]
                            break
                if not glb_p:
                    continue
                if first_thumb is None and files.get("front") and files["front"].is_file():
                    first_thumb = files["front"]
                pidx = it.get("parent_index")
                resolved_items.append({
                    "model_id": mid,
                    "name": str(it.get("name") or mid),
                    "glb_path": str(glb_p),
                    "world_rest_matrix_gltf": it.get("world_rest_matrix_gltf"),
                    "parent_index": int(pidx) if isinstance(pidx, int) else None,
                    "socket_bone": str(it.get("socket_bone") or "").strip() or None,
                    "clip": str(it.get("clip") or "").strip() or None,
                    "visible": bool(it.get("visible", True)),
                })
            if not resolved_items:
                self._send_json({"error": "No valid GLB models found in stage list."}, 400)
                return
            new_id = f"{_slugify(scene_name)}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
            new_folder = STORAGE_DIR / new_id
            new_folder.mkdir(parents=True, exist_ok=True)
            if first_thumb and first_thumb.is_file():
                try:
                    shutil.copy2(first_thumb, new_folder / "front.png")
                except Exception:
                    pass
            with JOB_LOCK:
                if JOB_STATE["status"] == "running":
                    shutil.rmtree(new_folder, ignore_errors=True)
                    self._send_json({"error": "Another job is already running."}, 409)
                    return
                CANCEL_EVENT.clear()
                JOB_STATE.update({
                    "status": "running",
                    "kind": "stage_export",
                    "stage": "Queued stage export...",
                    "progress": 10,
                    "model_id": new_id,
                    "final_view": None,
                    "started_at": time.time(),
                    "finished_at": None,
                    "error": None,
                    "logs": [f"[STUDIO] Exporting combined stage: {scene_name} ({len(resolved_items)} items)"],
                })

            def _run_st() -> None:
                try:
                    _set_job(stage=f"Combining {len(resolved_items)} staged models (Blender)...", progress=30)
                    out_model = new_folder / "model.glb"
                    res = export_stage_scene(items=resolved_items, out_glb=out_model, on_line=_append_log, on_proc=_set_active_proc)
                    if CANCEL_EVENT.is_set():
                        raise _JobCanceledError("Stage export canceled.")
                    anims = list(res.get("animations") or [])
                    final_view = "baked"
                    if anims:
                        shutil.copy2(out_model, new_folder / "animated.glb")
                        final_view = "animated"
                    meta = {
                        "name": scene_name,
                        "mode": "stage",
                        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
                        "params": {"visual_style": "pbr_clean", "target_faces": int(res.get("triangles", 0))},
                        "stage": {
                            "items": [{"name": it.get("name"), "model_id": it.get("model_id"), "parent_index": it.get("parent_index"), "socket_bone": it.get("socket_bone"), "clip": it.get("clip")} for it in resolved_items],
                            "bones": int(res.get("bones", 0)),
                            "triangles": int(res.get("triangles", 0)),
                        },
                    }
                    if anims:
                        meta["animations"] = {"animated": True, "output_glb": str(new_folder / "animated.glb"), "bytes": res.get("bytes", 0), "bones": int(res.get("bones", 0)), "clips": [{"name": a, "source": "stage"} for a in anims]}
                    (new_folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                    (new_folder / "stage.json").write_text(json.dumps({"scene_name": scene_name, "items": resolved_items}, ensure_ascii=False, indent=2), encoding="utf-8")
                    _set_job(status="done", stage=f"Exported combined stage ({len(resolved_items)} items)!", progress=100, finished_at=time.time(), model_id=new_id, final_view=final_view, error=None)
                except _JobCanceledError as e:
                    _append_log(f"[STUDIO] {e}")
                    _set_job(status="canceled", stage="Canceled", finished_at=time.time(), error=None)
                except Exception as e:
                    if CANCEL_EVENT.is_set():
                        _set_job(status="canceled", stage="Canceled", finished_at=time.time(), error=None)
                        return
                    _append_log(f"[ERROR] {e}")
                    _set_job(status="error", stage="Failed", finished_at=time.time(), error=str(e))

            threading.Thread(target=_run_st, daemon=True).start()
            self._send_json({"model_id": new_id, "status": "running"}, 202)
            return

        if path == "/api/cancel":
            if not _is_job_running():
                self._send_json({"ok": True, "status": "idle"})
                return
            WARM_WORKER.cancel_active()
            self._send_json({"ok": True, "status": "canceling"})
            return

        if path == "/api/shutdown":
            client_ip = self.client_address[0] if self.client_address else ""
            if client_ip not in ("127.0.0.1", "::1", "localhost"):
                self._send_json({"error": "Forbidden"}, 403)
                return
            self._send_json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return

        if path == "/api/open-folder":
            resolved = _resolve_model_entry(str(body.get("model_id") or ""))
            if not resolved:
                self._send_json({"error": "Model not found."}, 404)
                return
            _open_folder_cross_os(resolved[0])
            self._send_json({"ok": True, "path": str(resolved[0])})
            return

        if path == "/api/storage":
            if _is_job_running():
                self._send_json({"ok": False, "error": "Wait for the active job to finish before changing the assets folder."}, 409)
                return
            raw_path = str(body.get("path") or "").strip()
            if not raw_path:
                self._send_json({"ok": False, "error": "Folder path cannot be empty."}, 400)
                return
            try:
                new_dir = Path(raw_path).expanduser().resolve()
                new_dir.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                self._send_json({"ok": False, "error": f"Cannot use folder: {e}"}, 400)
                return
            STORAGE_DIR = new_dir
            cfg = _load_studio_config()
            cfg["output_dir"] = str(STORAGE_DIR)
            _save_studio_config(cfg)
            models = _list_models()
            self._send_json({"ok": True, "path": str(STORAGE_DIR), "models": models, "model_count": len(models), "rig_presets": _load_rig_presets()})
            return

        if path == "/api/storage/browse":
            try:
                init_dir = str(STORAGE_DIR)
                code = (
                    "import tkinter as tk; from tkinter import filedialog; "
                    "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); "
                    f"p = filedialog.askdirectory(title='Select TripoSG Studio Saved Assets Folder', initialdir={init_dir!r}); "
                    "print(p or ''); r.destroy()"
                )
                proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
                if proc.returncode != 0:
                    self._send_json({"ok": False, "error": "Folder dialog unavailable — type or paste the path manually."}, 500)
                    return
                chosen = (proc.stdout or "").strip()
                if not chosen:
                    self._send_json({"ok": True, "canceled": True, "path": ""})
                    return
                self._send_json({"ok": True, "canceled": False, "path": str(Path(chosen).resolve())})
            except Exception as e:
                self._send_json({"ok": False, "error": f"Browse failed: {e}"}, 500)
            return

        if path == "/api/rig-presets":
            name = str(body.get("name") or "").strip()[:60]
            base_preset = str(body.get("base_preset") or "biped").strip().lower()
            if not name:
                self._send_json({"ok": False, "error": "Preset name cannot be empty."}, 400)
                return
            if base_preset not in RIG_PRESETS:
                self._send_json({"ok": False, "error": f"Invalid base skeleton preset: {base_preset}"}, 400)
                return
            offsets = body.get("offsets") if isinstance(body.get("offsets"), dict) else {}
            joint_overrides = body.get("joint_overrides") if isinstance(body.get("joint_overrides"), dict) else {}
            pid = _slugify(name) or f"preset_{int(time.time())}"
            presets = _load_rig_presets()
            entry = {
                "id": pid,
                "name": name,
                "base_preset": base_preset,
                "offsets": {
                    "hip_offset": round(float(offsets.get("hip_offset", 0.0)), 4),
                    "shoulder_offset": round(float(offsets.get("shoulder_offset", 0.0)), 4),
                    "shoulder_scale": round(float(offsets.get("shoulder_scale", 1.0)), 4),
                    "leg_scale": round(float(offsets.get("leg_scale", 1.0)), 4),
                    "tail_pitch": round(float(offsets.get("tail_pitch", 0.0)), 4),
                },
                "joint_overrides": joint_overrides,
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            replaced = False
            for i, existing in enumerate(presets):
                if existing.get("id") == pid:
                    presets[i] = entry
                    replaced = True
                    break
            if not replaced:
                presets.append(entry)
            _save_rig_presets(presets)
            self._send_json({"ok": True, "preset": entry, "presets": presets})
            return

        if path == "/api/rig-presets/delete":
            pid = str(body.get("id") or "").strip()
            presets = _load_rig_presets()
            kept = [x for x in presets if x.get("id") != pid]
            if len(kept) == len(presets):
                self._send_json({"ok": False, "error": "Preset not found."}, 404)
                return
            _save_rig_presets(kept)
            self._send_json({"ok": True, "presets": kept})
            return

        if path == "/api/rename":
            if _is_job_running():
                self._send_json({"error": "Wait for the active job to finish before renaming."}, 409)
                return
            model_id = str(body.get("model_id") or "")
            new_name = str(body.get("name") or "").strip()
            if not new_name:
                self._send_json({"error": "Name cannot be empty."}, 400)
                return
            if len(new_name) > 80:
                new_name = new_name[:80].strip()
            resolved = _resolve_model_entry(model_id)
            if not resolved:
                self._send_json({"error": "Model not found."}, 404)
                return
            folder, _files, builtin = resolved
            try:
                _new_folder, new_id, folder_renamed = _rename_model_folder(folder, model_id, new_name, builtin)
            except PermissionError:
                self._send_json({
                    "ok": False,
                    "error": "Saved name in library, but folder is locked by another app (close Explorer/viewer and retry rename).",
                }, 409)
                return
            except Exception as e:
                self._send_json({"ok": False, "error": f"Could not rename folder on disk: {e}"}, 500)
                return
            self._send_json({
                "ok": True,
                "old_model_id": model_id,
                "model_id": new_id,
                "name": new_name,
                "folder_renamed": folder_renamed,
            })
            return

        if path == "/api/delete":
            if _is_job_running():
                self._send_json({"error": "Wait for the active job to finish before deleting."}, 409)
                return
            model_id = str(body.get("model_id") or "")
            if not SAFE_ID_RE.match(model_id):
                self._send_json({"error": "Invalid model ID."}, 400)
                return
            target = (STORAGE_DIR / model_id).resolve()
            try:
                target.relative_to(STORAGE_DIR.resolve())
            except ValueError:
                self._send_json({"error": "Forbidden"}, 403)
                return
            if not target.is_dir():
                self._send_json({"error": "Model not found."}, 404)
                return
            shutil.rmtree(target)
            self._send_json({"ok": True, "deleted": model_id})
            return

        self._send_json({"error": "Not found"}, 404)


class StudioHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def _replace_existing_server(host: str, port: int) -> None:
    if not _port_in_use(host, port):
        return
    try:
        req = urllib.request.Request(
            f"http://{host}:{port}/api/shutdown",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=2.0).read()
        for _ in range(15):
            if not _port_in_use(host, port):
                return
            time.sleep(0.2)
    except Exception:
        pass
    if os.name == "nt":
        my_pid = os.getpid()
        ps = (
            f"Get-CimInstance Win32_Process | "
            f"Where-Object {{ $_.ProcessId -ne {my_pid} -and $_.Name -match '^python' -and $_.CommandLine -match 'server\\.py' }} | "
            f"ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    else:
        subprocess.run(["pkill", "-f", f"python.*{HERE / 'server.py'}"], capture_output=True)
    for _ in range(15):
        if not _port_in_use(host, port):
            return
        time.sleep(0.2)


def main() -> None:
    parser = argparse.ArgumentParser(description="TripoSG Studio local web server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--replace", action="store_true", help="Gracefully stop any existing server on this port first")
    args = parser.parse_args()

    if args.replace:
        _replace_existing_server(args.host, args.port)

    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    server = StudioHTTPServer((args.host, args.port), StudioHandler)
    server.daemon_threads = True
    url = f"http://{args.host}:{args.port}"
    print(f"TripoSG Studio running at {url}")
    print(f"Output directory: {STORAGE_DIR}")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down TripoSG Studio...")
    finally:
        WARM_WORKER.unload()
        server.server_close()


if __name__ == "__main__":
    main()
