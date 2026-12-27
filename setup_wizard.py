#!/usr/bin/env python3
"""TripoSG Studio — Cross-Platform Setup Wizard (GUI + CLI).

Pure stdlib Python (zero extra dependencies before .venv exists):
  - Auto-detects OS, CPU/chip, RAM, GPUs (CUDA / Intel Arc XPU / AMD ROCm / Apple Silicon MPS),
    Python version, Blender 4.2+/5.x, git, and free disk space.
  - Guides users through critical choices via a clean dark GUI questionnaire (tkinter),
    or an interactive CLI questionnaire (--cli / headless environments).
  - Installs .venv, PyTorch backend (with safe switching), requirements.txt, optional
    MV-Adapter (Apache-2.0), and TripoSG weights (~8 GB).
  - Saves preferences to .triposg_studio_config.json and creates a native windowless
    Desktop / App shortcut (Windows .lnk, macOS .app, Linux .desktop).

Usage:
  python setup_wizard.py            # GUI wizard (falls back to CLI if no display)
  python setup_wizard.py --cli      # Interactive terminal questionnaire
  python setup_wizard.py --detect-json
  python setup_wizard.py --shortcut-only
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / ".triposg_studio_config.json"

BACKEND_META: Dict[str, Dict[str, str]] = {
    "cuda": {
        "label": "NVIDIA CUDA (cu124)",
        "desc": "Best for NVIDIA GPUs with 8 GB+ VRAM (RTX 20xx / 30xx / 40xx / 50xx).",
        "index": "https://download.pytorch.org/whl/cu124",
    },
    "xpu": {
        "label": "Intel Arc XPU",
        "desc": "Best for Intel Arc GPUs (e.g. A770 / B580 12 GB).",
        "index": "https://download.pytorch.org/whl/xpu",
    },
    "rocm": {
        "label": "AMD ROCm (rocm6.2, Linux)",
        "desc": "For supported AMD Radeon GPUs on Linux.",
        "index": "https://download.pytorch.org/whl/rocm6.2",
    },
    "mps": {
        "label": "Apple Silicon Metal (MPS)",
        "desc": "Best for M1 / M2 / M3 / M4 Macs (native arm64 Python).",
        "index": "",
    },
    "cpu": {
        "label": "CPU Only (slow fallback)",
        "desc": "Works on any machine without a supported GPU (much slower).",
        "index": "https://download.pytorch.org/whl/cpu",
    },
}


def load_config() -> Dict[str, Any]:
    if CONFIG_PATH.is_file():
        try:
            d = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {}


def save_config(updates: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()
    cfg.update(updates)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def _run_quiet(cmd: List[str], timeout: int = 8) -> Tuple[int, str]:
    kwargs: Dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = subprocess.run(cmd, **kwargs)
        return p.returncode, (p.stdout or "").strip()
    except Exception:
        return 1, ""


def find_blender() -> Optional[str]:
    env_b = os.environ.get("BLENDER_BIN", "").strip()
    if env_b and Path(env_b).is_file():
        return str(Path(env_b).resolve())
    cfg_b = str(load_config().get("blender_bin") or "").strip()
    if cfg_b and Path(cfg_b).is_file():
        return str(Path(cfg_b).resolve())
    on_path = shutil.which("blender")
    if on_path:
        return on_path

    candidates: List[str] = []
    if os.name == "nt":
        for root in (
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        ):
            candidates.extend(sorted(glob.glob(os.path.join(root, "Blender Foundation", "Blender*", "blender.exe")), reverse=True))
    elif sys.platform == "darwin":
        for root in ("/Applications", str(Path.home() / "Applications")):
            candidates.extend(sorted(glob.glob(os.path.join(root, "Blender*.app", "Contents", "MacOS", "Blender")), reverse=True))
    else:
        candidates.extend([
            "/usr/bin/blender",
            "/usr/local/bin/blender",
            "/snap/bin/blender",
        ])
    for c in candidates:
        if Path(c).is_file():
            return str(Path(c).resolve())
    return None


def _disk_free_gb(path: Path) -> float:
    p = path
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        usage = shutil.disk_usage(str(p))
        return round(usage.free / (1024 ** 3), 1)
    except Exception:
        return 0.0


def _detect_ram_gb() -> float:
    try:
        if sys.platform == "darwin":
            rc, out = _run_quiet(["sysctl", "-n", "hw.memsize"])
            if rc == 0 and out.isdigit():
                return round(int(out) / (1024 ** 3), 1)
        elif os.name == "nt":
            rc, out = _run_quiet(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"])
            if rc == 0 and out.isdigit():
                return round(int(out) / (1024 ** 3), 1)
        elif Path("/proc/meminfo").is_file():
            for ln in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
                if ln.startswith("MemTotal:"):
                    kb = int(ln.split()[1])
                    return round(kb / (1024 ** 2), 1)
    except Exception:
        pass
    return 0.0


def detect_system() -> Dict[str, Any]:
    os_name = platform.system()
    arch = platform.machine().lower()
    ram_gb = _detect_ram_gb()
    chip = platform.processor() or arch
    is_rosetta = False
    gpus: List[str] = []
    has_nv = False
    has_intel_arc = False
    has_rocm = False
    nv_vram_mb = 0

    if os_name == "Darwin":
        rc, out = _run_quiet(["sysctl", "-n", "machdep.cpu.brand_string"])
        if rc == 0 and out:
            chip = out
        rc_t, out_t = _run_quiet(["sysctl", "-n", "sysctl.proc_translated"])
        is_rosetta = (rc_t == 0 and out_t.strip() == "1")
        if arch in ("arm64", "aarch64") or is_rosetta:
            gpus.append(f"{chip} ({ram_gb:.0f} GB unified RAM, Metal MPS)")
    elif os_name == "Windows":
        rc, out = _run_quiet([
            "powershell", "-NoProfile", "-Command",
            "foreach ($g in (Get-CimInstance Win32_VideoController)) { "
            "if ($g.Name -notlike '*Basic*' -and $g.Name -notlike '*Remote*' -and $g.Name -notlike '*Virtual*') { $g.Name } }",
        ])
        if rc == 0 and out:
            for ln in out.splitlines():
                name = ln.strip()
                if not name:
                    continue
                gpus.append(name)
                low = name.lower()
                if "nvidia" in low:
                    has_nv = True
                if "intel" in low and ("arc" in low or "battlemage" in low):
                    has_intel_arc = True
    else:
        if shutil.which("lspci"):
            rc, out = _run_quiet(["lspci"])
            if rc == 0:
                for ln in out.splitlines():
                    low = ln.lower()
                    if any(k in low for k in ("vga", "3d controller", "display controller")):
                        gpus.append(ln.split(":", 2)[-1].strip())
                        if "nvidia" in low:
                            has_nv = True
                        if "intel" in low and ("arc" in low or "battlemage" in low or "dg2" in low):
                            has_intel_arc = True
        if shutil.which("rocminfo"):
            has_rocm = True

    if shutil.which("nvidia-smi"):
        has_nv = True
        rc, out = _run_quiet(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
        if rc == 0 and out:
            first = out.splitlines()[0].split(",")
            if len(first) >= 2:
                try:
                    nv_vram_mb = int(first[1].strip())
                except ValueError:
                    pass
                if not any("nvidia" in g.lower() for g in gpus):
                    gpus.append(f"{first[0].strip()} ({nv_vram_mb} MiB)")

    # Recommend best backend & explain why
    tip = ""
    if os_name == "Darwin":
        if arch in ("arm64", "aarch64"):
            recommended = "mps"
            if 0 < ram_gb < 16:
                tip = "<16 GB unified memory detected — closing heavy apps and using octree=8 is recommended."
        elif is_rosetta:
            recommended = "mps"
            tip = "Rosetta x86_64 terminal detected! Run inside a native arm64 terminal: arch -arm64 ./install.sh mps"
        else:
            recommended = "cpu"
            tip = "Intel Mac detected (no Apple Silicon MPS) — CPU fallback selected."
    elif has_nv and has_intel_arc and 0 < nv_vram_mb < 8000:
        recommended = "xpu"
        tip = f"Both NVIDIA ({nv_vram_mb} MiB) and Intel Arc detected. TripoSG needs 8 GB+ VRAM, so Intel Arc XPU is recommended."
    elif has_nv:
        recommended = "cuda"
        if 0 < nv_vram_mb < 8000:
            tip = f"NVIDIA GPU has {nv_vram_mb} MiB VRAM (< 8 GB). Generation may be tight; consider CPU/lower octree if OOM occurs."
    elif has_intel_arc:
        recommended = "xpu"
    elif has_rocm and os_name == "Linux":
        recommended = "rocm"
    else:
        recommended = "cpu"
        tip = "No supported CUDA / Intel Arc / ROCm / MPS GPU detected — CPU mode will work but is slow."

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = (3, 10) <= (sys.version_info.major, sys.version_info.minor) <= (3, 13)
    blender = find_blender()
    git_ok = bool(shutil.which("git"))
    free_gb = _disk_free_gb(HERE)

    available_backends = ["mps", "cpu"] if os_name == "Darwin" else (["cuda", "xpu", "rocm", "cpu"] if os_name == "Linux" else ["cuda", "xpu", "cpu"])
    if recommended not in available_backends:
        recommended = available_backends[-1]

    return {
        "os": os_name,
        "arch": arch,
        "chip": chip,
        "ram_gb": ram_gb,
        "is_rosetta": is_rosetta,
        "gpus": gpus,
        "has_nvidia": has_nv,
        "nvidia_vram_mb": nv_vram_mb,
        "has_intel_arc": has_intel_arc,
        "has_rocm": has_rocm,
        "recommended_backend": recommended,
        "available_backends": available_backends,
        "tip": tip,
        "python_version": py_ver,
        "python_ok": py_ok,
        "blender_path": blender,
        "git_available": git_ok,
        "free_disk_gb": free_gb,
    }


def _venv_python() -> Path:
    if os.name == "nt":
        return HERE / ".venv" / "Scripts" / "python.exe"
    return HERE / ".venv" / "bin" / "python"


def _venv_pythonw() -> Path:
    if os.name == "nt":
        cand = HERE / ".venv" / "Scripts" / "pythonw.exe"
        if cand.is_file():
            return cand
        sys_pw = Path(sys.executable).with_name("pythonw.exe")
        if sys_pw.is_file():
            return sys_pw
    return _venv_python() if _venv_python().is_file() else Path(sys.executable)


def _detect_installed_torch_backend(vpy: Path) -> str:
    code = (
        "import importlib.util; s=importlib.util.find_spec('torch'); "
        "t=__import__('torch') if s else None; "
        "print('none' if not t else ('xpu' if '+xpu' in t.__version__ else "
        "('rocm' if getattr(t.version,'hip',None) else "
        "('cuda' if t.version.cuda else "
        "('mps' if (hasattr(t,'backends') and hasattr(t.backends,'mps') and t.backends.mps.is_available()) else 'cpu')))))"
    )
    rc, out = _run_quiet([str(vpy), "-c", code], timeout=20)
    return out.strip() if rc == 0 and out.strip() else "none"


def create_desktop_launcher(log: Callable[[str], None] = print) -> Optional[Path]:
    """Create a native windowless Desktop / App shortcut for TripoSG Studio."""
    launcher_py = HERE / "launcher.py"
    if not launcher_py.is_file():
        log("[WARN] launcher.py missing — skipped shortcut creation.")
        return None

    os_name = platform.system()
    if os_name == "Windows":
        desktop = Path.home() / "Desktop"
        try:
            rc, out = _run_quiet(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"])
            if rc == 0 and out:
                desktop = Path(out.strip())
        except Exception:
            pass
        lnk_path = desktop / "TripoSG Studio.lnk"
        pyw = _venv_pythonw()
        ps_script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$sc = $ws.CreateShortcut({str(lnk_path)!r}); "
            f"$sc.TargetPath = {str(pyw)!r}; "
            f"$sc.Arguments = '\"{launcher_py}\"'; "
            f"$sc.WorkingDirectory = {str(HERE)!r}; "
            "$sc.Description = 'TripoSG Studio — Local Image to 3D'; "
            "$sc.Save()"
        )
        rc, out = _run_quiet(["powershell", "-NoProfile", "-Command", ps_script], timeout=15)
        if rc == 0 and lnk_path.is_file():
            log(f"[OK] Created Desktop shortcut: {lnk_path}")
            return lnk_path
        log(f"[WARN] Could not create Windows shortcut: {out}")
        return None

    if os_name == "Darwin":
        app_dir = Path.home() / "Applications" / "TripoSG Studio.app"
        macos_dir = app_dir / "Contents" / "MacOS"
        macos_dir.mkdir(parents=True, exist_ok=True)
        plist = app_dir / "Contents" / "Info.plist"
        plist.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0"><dict>\n'
            '  <key>CFBundleName</key><string>TripoSG Studio</string>\n'
            '  <key>CFBundleDisplayName</key><string>TripoSG Studio</string>\n'
            '  <key>CFBundleIdentifier</key><string>local.triposg.studio</string>\n'
            '  <key>CFBundleVersion</key><string>1.3.1</string>\n'
            '  <key>CFBundleExecutable</key><string>TripoSGStudio</string>\n'
            '  <key>CFBundlePackageType</key><string>APPL</string>\n'
            '</dict></plist>\n',
            encoding="utf-8",
        )
        py_bin = str(_venv_python() if _venv_python().is_file() else Path(sys.executable))
        exe = macos_dir / "TripoSGStudio"
        exe.write_text(
            "#!/usr/bin/env bash\n"
            f'cd "{HERE}"\n'
            'export PYTORCH_ENABLE_MPS_FALLBACK="${PYTORCH_ENABLE_MPS_FALLBACK:-1}"\n'
            f'exec "{py_bin}" "{launcher_py}"\n',
            encoding="utf-8",
        )
        exe.chmod(0o755)
        log(f"[OK] Created macOS app launcher: {app_dir}")
        return app_dir

    # Linux (.desktop)
    apps_dir = Path.home() / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    desktop_file = apps_dir / "triposg-studio.desktop"
    py_bin = str(_venv_python() if _venv_python().is_file() else Path(sys.executable))
    desktop_file.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=TripoSG Studio\n"
        "Comment=Offline local Image-to-3D Studio (MIT)\n"
        f'Exec="{py_bin}" "{launcher_py}"\n'
        f"Path={HERE}\n"
        "Terminal=false\n"
        "Categories=Graphics;3DGraphics;\n",
        encoding="utf-8",
    )
    desktop_file.chmod(0o755)
    log(f"[OK] Created Linux app entry: {desktop_file}")
    return desktop_file


def _stream_cmd(cmd: List[str], env: Optional[Dict[str, str]], log: Callable[[str], None]) -> int:
    log(f"$ {' '.join(cmd)}")
    kwargs: Dict[str, Any] = {
        "cwd": str(HERE),
        "env": env or os.environ.copy(),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(cmd, **kwargs)
    assert proc.stdout is not None
    last_tqdm = False
    for raw in proc.stdout:
        parts = [p.strip() for p in raw.replace("\r", "\n").splitlines() if p.strip()]
        for ln in parts:
            is_prog = ("it/s" in ln or "B/s" in ln or "━" in ln)
            if is_prog and last_tqdm:
                log(f"\r{ln}")
            else:
                log(ln)
            last_tqdm = is_prog
    return proc.wait()


def run_install(
    opts: Dict[str, Any],
    log: Callable[[str], None],
    progress: Callable[[int, str], None],
) -> bool:
    backend = str(opts.get("backend") or "cpu").lower()
    weights_dir = Path(str(opts.get("weights_dir") or (HERE / "weights"))).expanduser().resolve()
    output_dir = Path(str(opts.get("output_dir") or (HERE / "output"))).expanduser().resolve()
    blender_bin = str(opts.get("blender_bin") or "").strip()
    install_mv = bool(opts.get("install_mv", False))
    download_weights = bool(opts.get("download_weights", True))
    make_shortcut = bool(opts.get("create_shortcut", True))

    try:
        weights_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        log(f"[ERROR] Could not create folders: {e}")
        return False

    cfg_save: Dict[str, Any] = {
        "backend": backend,
        "device": backend if backend in ("cuda", "xpu", "mps", "cpu") else "auto",
        "weights_dir": str(weights_dir),
        "output_dir": str(output_dir),
    }
    if blender_bin:
        cfg_save["blender_bin"] = blender_bin
    save_config(cfg_save)
    log(f"[CONFIG] Saved preferences to {CONFIG_PATH.name}")

    # Step 1: Virtualenv
    progress(10, "Creating virtual environment (.venv)...")
    vpy = _venv_python()
    if not vpy.is_file():
        rc = _stream_cmd([sys.executable, "-m", "venv", str(HERE / ".venv")], None, log)
        if rc != 0 or not vpy.is_file():
            log("[ERROR] Failed to create .venv. Make sure Python 3.10–3.13 is installed.")
            return False
    _stream_cmd([str(vpy), "-m", "pip", "install", "--upgrade", "pip"], None, log)

    # Step 2: PyTorch
    progress(25, f"Installing PyTorch for {backend.upper()}...")
    cur_bk = _detect_installed_torch_backend(vpy)
    if cur_bk != "none" and cur_bk != backend:
        log(f"[INFO] Switching PyTorch backend from {cur_bk} -> {backend} ...")
        _stream_cmd([str(vpy), "-m", "pip", "uninstall", "-y", "torch", "torchvision"], None, log)
    torch_cmd = [str(vpy), "-m", "pip", "install", "torch", "torchvision"]
    idx = BACKEND_META.get(backend, {}).get("index", "")
    if idx:
        torch_cmd.extend(["--index-url", idx])
    if _stream_cmd(torch_cmd, None, log) != 0:
        log(f"[ERROR] PyTorch install failed for backend '{backend}'.")
        return False

    # Step 3: Requirements
    progress(50, "Installing TripoSG Studio dependencies...")
    if _stream_cmd([str(vpy), "-m", "pip", "install", "-r", str(HERE / "requirements.txt")], None, log) != 0:
        log("[ERROR] Installing requirements.txt failed.")
        return False

    # Step 4: Optional MV-Adapter (Apache-2.0)
    if install_mv:
        progress(65, "Setting up optional AI Multi-View (MV-Adapter, Apache-2.0)...")
        mva_dir = HERE / "mv_adapter"
        if mva_dir.is_dir():
            log("[OK] mv_adapter already exists — skipping clone.")
        elif not shutil.which("git"):
            log("[WARN] git is not installed; skipping MV-Adapter clone. Install git and clone manually later.")
        else:
            rc = _stream_cmd(["git", "clone", "--depth", "1", "https://github.com/huanngzh/MV-Adapter.git", str(mva_dir)], None, log)
            if rc != 0:
                log("[WARN] Could not clone MV-Adapter (continuing without optional AI Views).")

    # Step 5: Download TripoSG weights (~8 GB)
    if download_weights:
        progress(75, "Downloading MIT TripoSG weights (~8 GB)...")
        env = os.environ.copy()
        env["TRIPOSG_WEIGHTS_DIR"] = str(weights_dir)
        env["PYTHONUNBUFFERED"] = "1"
        if _stream_cmd([str(vpy), "-u", str(HERE / "download_weights.py")], env, log) != 0:
            log("[WARN] Weight download had an issue — you can re-run the Setup Wizard anytime to resume.")
    else:
        log("[SKIP] Skipped TripoSG weights download (re-run Setup Wizard later to download).")

    # Step 6: Shortcut
    if make_shortcut:
        progress(94, "Creating Desktop / App launcher...")
        create_desktop_launcher(log)

    progress(100, "Setup complete! Ready to launch TripoSG Studio.")
    log("[DONE] TripoSG Studio is configured and ready!")
    return True


def run_cli_wizard(info: Dict[str, Any]) -> int:
    print("=" * 64)
    print("  TripoSG Studio — Interactive Setup Wizard (CLI)")
    print("=" * 64)
    print(f"OS:       {info['os']} ({info['arch']})  |  RAM: {info['ram_gb']:.1f} GB  |  Free Disk: {info['free_disk_gb']:.1f} GB")
    print(f"Python:   {info['python_version']} ({'OK' if info['python_ok'] else 'WARN: recommend 3.10-3.13'})")
    print(f"Blender:  {info['blender_path'] or ('Not found — install via brew install --cask blender' if info['os'] == 'Darwin' else 'Not found (install 4.2+/5.x for baking & rigging)')}")
    if info["gpus"]:
        print("GPUs:     " + " ; ".join(info["gpus"]))
    if info["tip"]:
        print(f"\n[TIP] {info['tip']}")
    print()

    cfg = load_config()
    backends = info["available_backends"]
    default_bk = cfg.get("backend") if cfg.get("backend") in backends else info["recommended_backend"]
    print("1) Select compute backend:")
    for i, bk in enumerate(backends, 1):
        star = " (Recommended)" if bk == info["recommended_backend"] else ""
        print(f"   [{i}] {BACKEND_META[bk]['label']}{star} — {BACKEND_META[bk]['desc']}")
    raw = input(f"   Choice [1-{len(backends)}, Enter={default_bk}]: ").strip()
    if raw.isdigit() and 1 <= int(raw) <= len(backends):
        backend = backends[int(raw) - 1]
    elif raw in backends:
        backend = raw
    else:
        backend = default_bk

    def_w = str(cfg.get("weights_dir") or (HERE / "weights"))
    w_in = input(f"\n2) Weights folder (~8 GB, SSD recommended) [{def_w}]: ").strip()
    weights_dir = w_in or def_w

    def_o = str(cfg.get("output_dir") or (HERE / "output"))
    o_in = input(f"\n3) Saved assets folder [{def_o}]: ").strip()
    output_dir = o_in or def_o

    mv_in = input("\n4) Clone optional AI Multi-View (MV-Adapter, Apache-2.0, works on any GPU)? [y/N]: ").strip().lower()
    install_mv = mv_in in ("y", "yes")

    dl_in = input("\n5) Download TripoSG ~8 GB weights now? [Y/n]: ").strip().lower()
    download_weights = dl_in not in ("n", "no")

    sc_in = input("\n6) Create windowless Desktop / App shortcut? [Y/n]: ").strip().lower()
    create_shortcut = sc_in not in ("n", "no")

    print("\nStarting installation...\n")
    ok = run_install(
        {
            "backend": backend,
            "weights_dir": weights_dir,
            "output_dir": output_dir,
            "blender_bin": info["blender_path"] or "",
            "install_mv": install_mv,
            "download_weights": download_weights,
            "create_shortcut": create_shortcut,
        },
        log=lambda m: print(m.lstrip("\r"), flush=True),
        progress=lambda pct, st: print(f"\n[{pct:3d}%] {st}", flush=True),
    )
    if ok:
        print("\nLaunch anytime from your Desktop / App shortcut, or: python launcher.py")
    return 0 if ok else 1


def run_gui_wizard(info: Dict[str, Any]) -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    cfg = load_config()
    BG = "#0d111a"
    CARD = "#141a27"
    BORDER = "#263147"
    TEXT = "#e8edf7"
    MUTED = "#90a0bd"
    ACCENT = "#f59e0b"
    OK = "#34d399"
    WARN = "#fbbf24"
    ERR = "#f87171"

    root = tk.Tk()
    root.title("TripoSG Studio — Setup Wizard")
    root.geometry("760x710")
    root.minsize(700, 640)
    root.configure(bg=BG)

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure("TProgressbar", troughcolor="#1b2333", background=ACCENT, bordercolor=BORDER, lightcolor=ACCENT, darkcolor=ACCENT)

    # Header
    hdr = tk.Frame(root, bg=BG, padx=20, pady=14)
    hdr.pack(fill="x")
    tk.Label(hdr, text="TripoSG Studio — Setup Wizard", font=("Segoe UI", 16, "bold"), fg=TEXT, bg=BG).pack(anchor="w")
    tk.Label(hdr, text="One-time configuration for Windows, macOS (Apple Silicon) & Linux — MIT • 100% Offline", font=("Segoe UI", 9), fg=MUTED, bg=BG).pack(anchor="w")

    # System Check Card
    sys_card = tk.Frame(root, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=10)
    sys_card.pack(fill="x", padx=20, pady=(0, 10))
    tk.Label(sys_card, text="SYSTEM CHECK", font=("Segoe UI", 9, "bold"), fg=MUTED, bg=CARD).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))

    def _row(r: int, label: str, val: str, color: str = TEXT) -> tk.Label:
        tk.Label(sys_card, text=label, font=("Segoe UI", 9, "bold"), fg=MUTED, bg=CARD, width=12, anchor="w").grid(row=r, column=0, sticky="w", pady=1)
        lbl = tk.Label(sys_card, text=val, font=("Segoe UI", 9), fg=color, bg=CARD, anchor="w", wraplength=540, justify="left")
        lbl.grid(row=r, column=1, sticky="w", pady=1)
        return lbl

    _row(1, "Platform", f"{info['os']} ({info['arch']})  •  {info['ram_gb']:.1f} GB RAM  •  {info['free_disk_gb']:.1f} GB free disk")
    gpu_txt = "  |  ".join(info["gpus"]) if info["gpus"] else "No dedicated GPU detected (CPU fallback)"
    _row(2, "GPUs", gpu_txt, OK if info["gpus"] else WARN)
    _row(3, "Python", f"{info['python_version']} ({'OK' if info['python_ok'] else 'Recommend Python 3.10–3.13'})", OK if info["python_ok"] else WARN)

    blender_var = tk.StringVar(value=info["blender_path"] or "")
    blender_lbl = _row(
        4, "Blender",
        blender_var.get() or "Not found — needed for baking, rigging & animations",
        OK if blender_var.get() else WARN,
    )

    def _browse_blender() -> None:
        p = filedialog.askopenfilename(title="Locate Blender executable")
        if p:
            blender_var.set(p)
            blender_lbl.config(text=p, fg=OK)

    bl_btns = tk.Frame(sys_card, bg=CARD)
    bl_btns.grid(row=4, column=2, sticky="e", padx=(8, 0))
    tk.Button(bl_btns, text="Locate…", command=_browse_blender, bg="#1d2638", fg=TEXT, relief="flat", padx=8, pady=2, font=("Segoe UI", 8)).pack(side="left", padx=2)
    if not blender_var.get():
        tk.Button(bl_btns, text="Download", command=lambda: webbrowser.open("https://www.blender.org/download/"), bg="#1d2638", fg=ACCENT, relief="flat", padx=8, pady=2, font=("Segoe UI", 8)).pack(side="left", padx=2)

    if info["tip"]:
        tk.Label(sys_card, text=f"TIP: {info['tip']}", font=("Segoe UI", 8), fg=WARN, bg=CARD, wraplength=680, justify="left").grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))

    # Questionnaire Card
    q_card = tk.Frame(root, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=10)
    q_card.pack(fill="x", padx=20, pady=(0, 10))
    tk.Label(q_card, text="SETUP PREFERENCES", font=("Segoe UI", 9, "bold"), fg=MUTED, bg=CARD).pack(anchor="w", pady=(0, 6))

    backend_var = tk.StringVar(value=cfg.get("backend") if cfg.get("backend") in info["available_backends"] else info["recommended_backend"])
    tk.Label(q_card, text="Compute Backend:", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD).pack(anchor="w")
    bk_frame = tk.Frame(q_card, bg=CARD)
    bk_frame.pack(fill="x", pady=(2, 8))
    for bk in info["available_backends"]:
        meta = BACKEND_META[bk]
        rec = "  (Recommended)" if bk == info["recommended_backend"] else ""
        rb = tk.Radiobutton(
            bk_frame,
            text=f"{meta['label']}{rec} — {meta['desc']}",
            variable=backend_var,
            value=bk,
            bg=CARD,
            fg=TEXT,
            activebackground=CARD,
            activeforeground=ACCENT,
            selectcolor=BG,
            font=("Segoe UI", 9),
            anchor="w",
        )
        rb.pack(fill="x", anchor="w")

    def _folder_row(label: str, default_val: str) -> tk.StringVar:
        v = tk.StringVar(value=default_val)
        fr = tk.Frame(q_card, bg=CARD)
        fr.pack(fill="x", pady=3)
        tk.Label(fr, text=label, font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, width=22, anchor="w").pack(side="left")
        tk.Entry(fr, textvariable=v, bg=BG, fg=TEXT, insertbackground=TEXT, relief="flat", highlightbackground=BORDER, highlightthickness=1).pack(side="left", fill="x", expand=True, padx=(0, 6), ipady=3)

        def _pick() -> None:
            d = filedialog.askdirectory(initialdir=v.get() or str(HERE), title=f"Select {label}")
            if d:
                v.set(d)

        tk.Button(fr, text="Browse…", command=_pick, bg="#1d2638", fg=TEXT, relief="flat", padx=10, pady=3, font=("Segoe UI", 8)).pack(side="right")
        return v

    weights_var = _folder_row("Weights (~8 GB, SSD):", str(cfg.get("weights_dir") or (HERE / "weights")))
    output_var = _folder_row("Saved Assets Folder:", str(cfg.get("output_dir") or (HERE / "output")))

    mv_var = tk.BooleanVar(value=(HERE / "mv_adapter").is_dir())
    dl_var = tk.BooleanVar(value=True)
    sc_var = tk.BooleanVar(value=True)
    opts_frame = tk.Frame(q_card, bg=CARD)
    opts_frame.pack(fill="x", pady=(8, 0))
    for var, text in (
        (mv_var, "Install optional AI Multi-View (MV-Adapter, Apache-2.0 — works on any GPU; ~7.5 GB downloads on first use)"),
        (dl_var, "Download MIT TripoSG 3D weights now (~8 GB)"),
        (sc_var, "Create windowless Desktop / App shortcut (no terminal window on launch)"),
    ):
        tk.Checkbutton(
            opts_frame, text=text, variable=var,
            bg=CARD, fg=TEXT, activebackground=CARD, activeforeground=TEXT, selectcolor=BG,
            font=("Segoe UI", 9), anchor="w",
        ).pack(fill="x", anchor="w")

    # Progress & Log Area
    prog_frame = tk.Frame(root, bg=BG, padx=20)
    prog_frame.pack(fill="both", expand=True)
    status_var = tk.StringVar(value="Ready to install.")
    tk.Label(prog_frame, textvariable=status_var, font=("Segoe UI", 9, "bold"), fg=ACCENT, bg=BG, anchor="w").pack(fill="x", pady=(2, 3))
    bar = ttk.Progressbar(prog_frame, mode="determinate", maximum=100)
    bar.pack(fill="x", pady=(0, 6))
    log_box = tk.Text(prog_frame, height=9, bg="#0a0e16", fg="#b8c4dc", font=("Consolas", 8), relief="flat", highlightbackground=BORDER, highlightthickness=1, wrap="word")
    log_box.pack(fill="both", expand=True)

    # Bottom Actions
    btns = tk.Frame(root, bg=BG, padx=20, pady=12)
    btns.pack(fill="x")
    install_btn = tk.Button(btns, text="Install & Configure", bg=ACCENT, fg="#141414", font=("Segoe UI", 10, "bold"), relief="flat", padx=20, pady=7)
    install_btn.pack(side="left")

    def _launch_now() -> None:
        launcher_py = HERE / "launcher.py"
        py_exe = _venv_pythonw()
        kwargs: Dict[str, Any] = {"cwd": str(HERE)}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(py_exe), str(launcher_py)], **kwargs)
        root.destroy()

    launch_btn = tk.Button(btns, text="Launch TripoSG Studio", command=_launch_now, bg="#1b3a2f", fg=OK, font=("Segoe UI", 10, "bold"), relief="flat", padx=18, pady=7, state="disabled")
    launch_btn.pack(side="left", padx=10)
    tk.Button(btns, text="Close", command=root.destroy, bg="#1d2638", fg=MUTED, font=("Segoe UI", 9), relief="flat", padx=14, pady=7).pack(side="right")

    def _append_log(msg: str) -> None:
        def _do() -> None:
            if msg.startswith("\r"):
                log_box.delete("end-2l", "end-1l")
                log_box.insert("end-1l", msg[1:])
            else:
                log_box.insert("end", msg + "\n")
            log_box.see("end")
        root.after(0, _do)

    def _set_progress(pct: int, text: str) -> None:
        def _do() -> None:
            bar["value"] = pct
            status_var.set(f"[{pct}%] {text}")
        root.after(0, _do)

    def _start_install() -> None:
        install_btn.config(state="disabled", text="Installing…")
        opts = {
            "backend": backend_var.get(),
            "weights_dir": weights_var.get().strip(),
            "output_dir": output_var.get().strip(),
            "blender_bin": blender_var.get().strip(),
            "install_mv": mv_var.get(),
            "download_weights": dl_var.get(),
            "create_shortcut": sc_var.get(),
        }

        def _worker() -> None:
            ok = run_install(opts, _append_log, _set_progress)
            def _finish() -> None:
                if ok:
                    install_btn.config(state="normal", text="Re-run Setup")
                    launch_btn.config(state="normal", bg=OK, fg="#0a1210")
                else:
                    status_var.set("Setup encountered an error — check log above.")
                    install_btn.config(state="normal", text="Retry Setup")
                    messagebox.showerror("Setup Failed", "Check the log window for details.")
            root.after(0, _finish)

        threading.Thread(target=_worker, daemon=True).start()

    install_btn.config(command=_start_install)
    root.mainloop()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="TripoSG Studio Setup Wizard")
    parser.add_argument("--cli", action="store_true", help="Force interactive CLI questionnaire")
    parser.add_argument("--detect-json", action="store_true", help="Print detected system info JSON and exit")
    parser.add_argument("--shortcut-only", action="store_true", help="Only create the Desktop / App shortcut")
    args = parser.parse_args()

    if args.shortcut_only:
        create_desktop_launcher(print)
        return 0

    info = detect_system()
    if args.detect_json:
        print(json.dumps(info, indent=2))
        return 0

    if args.cli:
        return run_cli_wizard(info)

    # Try native tkinter GUI; gracefully fall back to CLI on headless machines
    try:
        import tkinter  # noqa: F401
        if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return run_cli_wizard(info)
        return run_gui_wizard(info)
    except Exception as e:
        print(f"[INFO] GUI unavailable ({e}); using CLI Setup Wizard.\n")
        return run_cli_wizard(info)


if __name__ == "__main__":
    raise SystemExit(main())
