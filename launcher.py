#!/usr/bin/env python3
"""TripoSG Studio — Seamless Windowless App Launcher.

Starts the local TripoSG Studio server silently (no persistent black console window),
opens it in a dedicated app-style browser window (Chrome / Edge / Brave --app mode,
or default browser fallback), and provides a tiny dark control bar to reopen the UI,
open the assets folder, inspect logs, or cleanly stop the server.

Usage:
  pythonw launcher.py           # Windows windowless app launch
  python  launcher.py           # macOS / Linux app launch
  python  launcher.py --stop    # Stop a running TripoSG Studio server
  python  launcher.py --no-ui   # Console mode (no tiny control bar window)
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / ".triposg_studio_config.json"
LOG_PATH = HERE / ".triposg_studio.log"
DEFAULT_PORT = 8765


def load_config() -> Dict[str, Any]:
    if CONFIG_PATH.is_file():
        try:
            d = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {}


def resolve_python() -> Path:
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


def build_env() -> Dict[str, str]:
    env = os.environ.copy()
    cfg = load_config()
    if cfg.get("weights_dir") and not env.get("TRIPOSG_WEIGHTS_DIR"):
        env["TRIPOSG_WEIGHTS_DIR"] = str(cfg["weights_dir"])
    if cfg.get("output_dir") and not env.get("TRIPOSG_OUTPUT_DIR"):
        env["TRIPOSG_OUTPUT_DIR"] = str(cfg["output_dir"])
    if cfg.get("device") and not env.get("TRIPOSG_DEVICE"):
        env["TRIPOSG_DEVICE"] = str(cfg["device"])
    if cfg.get("blender_bin") and not env.get("BLENDER_BIN"):
        env["BLENDER_BIN"] = str(cfg["blender_bin"])
    env.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    return env


def server_alive(url: str, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/models", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def stop_server(url: str) -> bool:
    try:
        req = urllib.request.Request(f"{url}/api/shutdown", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=2.0):
            return True
    except Exception:
        return False


def open_app_window(
    url: str,
    width: int = 1440,
    height: int = 900,
    owned: bool = False,
) -> Optional[subprocess.Popen[bytes]]:
    """Open URL in Chrome / Edge / Brave --app mode if installed; else default browser.

    When owned=True, uses a dedicated lightweight profile dir so the browser stays
    bound to the returned Popen handle (single-window app lifecycle: closing the
    Studio window stops the server automatically).
    """
    candidates: List[str] = []
    if os.name == "nt":
        for env_k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(env_k, "")
            if not base:
                continue
            candidates.extend([
                os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(base, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
            ])
    elif sys.platform == "darwin":
        candidates.extend([
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        ])
    else:
        for b in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
            w = shutil.which(b)
            if w:
                candidates.append(w)

    for exe in candidates:
        if Path(exe).is_file():
            try:
                args = [exe, f"--app={url}", f"--window-size={int(width)},{int(height)}"]
                kwargs: Dict[str, Any] = {}
                if owned:
                    profile_dir = HERE / ".tmp" / "app_profile"
                    profile_dir.mkdir(parents=True, exist_ok=True)
                    args.extend([
                        f"--user-data-dir={profile_dir}",
                        "--no-first-run",
                        "--no-default-browser-check",
                    ])
                elif os.name == "nt":
                    kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0)
                return subprocess.Popen(args, **kwargs)
            except Exception:
                pass
    webbrowser.open(url)
    return None


def _terminate_proc_tree(proc: Optional[subprocess.Popen[bytes]]) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
            )
        else:
            proc.terminate()
            proc.wait(timeout=3.0)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def open_path(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


def spawn_server(port: int) -> subprocess.Popen[bytes]:
    py_exe = resolve_python()
    env = build_env()
    log_f = open(LOG_PATH, "a", encoding="utf-8", errors="replace")
    log_f.write(f"\n--- TripoSG Studio launch at {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
    log_f.flush()
    kwargs: Dict[str, Any] = {
        "cwd": str(HERE),
        "env": env,
        "stdout": log_f,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(
        [str(py_exe), "-u", str(HERE / "server.py"), "--port", str(port), "--replace", "--no-browser"],
        **kwargs,
    )


def wait_until_ready(url: str, timeout_s: float = 25.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if server_alive(url, timeout=0.8):
            return True
        time.sleep(0.35)
    return False


def run_control_window(url: str, proc: Optional[subprocess.Popen[bytes]], port: int) -> int:
    import tkinter as tk

    BG = "#0d111a"
    CARD = "#141a27"
    TEXT = "#e8edf7"
    MUTED = "#90a0bd"
    ACCENT = "#f59e0b"
    OK = "#34d399"
    ERR = "#f87171"

    root = tk.Tk()
    root.title("TripoSG Studio")
    root.geometry("390x155")
    root.resizable(False, False)
    root.configure(bg=BG)

    top = tk.Frame(root, bg=BG, padx=16, pady=12)
    top.pack(fill="x")
    dot_lbl = tk.Label(top, text="●", font=("Segoe UI", 12), fg=ACCENT, bg=BG)
    dot_lbl.pack(side="left")
    status_var = tk.StringVar(value=f"Starting server on port {port}…")
    tk.Label(top, textvariable=status_var, font=("Segoe UI", 10, "bold"), fg=TEXT, bg=BG).pack(side="left", padx=8)
    tk.Label(root, text=f"{url}   •   Close this window to stop the server", font=("Segoe UI", 8), fg=MUTED, bg=BG).pack(anchor="w", padx=18)

    btns = tk.Frame(root, bg=CARD, padx=12, pady=12)
    btns.pack(fill="x", side="bottom")

    def _assets_dir() -> Path:
        cfg = load_config()
        return Path(os.environ.get("TRIPOSG_OUTPUT_DIR") or cfg.get("output_dir") or (HERE / "output")).expanduser().resolve()

    def _view_log() -> None:
        if not LOG_PATH.is_file():
            LOG_PATH.write_text("", encoding="utf-8")
        if os.name == "nt":
            os.startfile(str(LOG_PATH))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(LOG_PATH)])
        else:
            subprocess.Popen(["xdg-open", str(LOG_PATH)])

    browser_holder: List[Optional[subprocess.Popen[bytes]]] = [None]

    def _open_studio() -> None:
        bp = open_app_window(url, width=1440, height=900, owned=True)
        browser_holder[0] = bp

    def _stop_and_quit() -> None:
        status_var.set("Stopping server…")
        _terminate_proc_tree(browser_holder[0])
        stop_server(url)
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                _terminate_proc_tree(proc)
        root.destroy()

    tk.Button(btns, text="Open Studio", command=_open_studio, bg=ACCENT, fg="#141414", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=5).pack(side="left", padx=(0, 6))
    tk.Button(btns, text="Assets", command=lambda: open_path(_assets_dir()), bg="#1d2638", fg=TEXT, font=("Segoe UI", 9), relief="flat", padx=9, pady=5).pack(side="left", padx=3)
    tk.Button(btns, text="Log", command=_view_log, bg="#1d2638", fg=TEXT, font=("Segoe UI", 9), relief="flat", padx=9, pady=5).pack(side="left", padx=3)
    tk.Button(btns, text="Stop & Quit", command=_stop_and_quit, bg="#3a1e24", fg=ERR, font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=5).pack(side="right")

    root.protocol("WM_DELETE_WINDOW", _stop_and_quit)

    def _boot_wait() -> None:
        ready = wait_until_ready(url, timeout_s=25.0)
        def _done() -> None:
            if ready:
                dot_lbl.config(fg=OK)
                status_var.set("TripoSG Studio is Running")
                _open_studio()
            else:
                dot_lbl.config(fg=ERR)
                status_var.set("Failed to start — click Log")
        root.after(0, _done)

    threading.Thread(target=_boot_wait, daemon=True).start()
    root.mainloop()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="TripoSG Studio Launcher")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--stop", action="store_true", help="Stop running TripoSG Studio server")
    parser.add_argument("--no-ui", action="store_true", help="Run without control bar window")
    parser.add_argument("--control-bar", action="store_true", help="Show optional tiny control bar window alongside the app")
    args = parser.parse_args()

    url = f"http://127.0.0.1:{args.port}"
    if args.stop:
        ok = stop_server(url)
        print("Stopped." if ok else "No running server found.")
        return 0

    # If setup hasn't run yet and no venv override is set, launch Setup Wizard
    has_venv = (HERE / ".venv").is_dir() or (HERE / ".venv_xpu").is_dir() or bool(os.environ.get("TRIPOSG_VENV_PYTHON", "").strip())
    if not has_venv and (HERE / "setup_wizard.py").is_file():
        return subprocess.call([sys.executable, str(HERE / "setup_wizard.py")])

    # If already running, just open the Studio app window and exit cleanly
    if server_alive(url, timeout=0.9):
        open_app_window(url, width=1440, height=900, owned=False)
        return 0

    proc = spawn_server(args.port)
    if args.control_bar:
        try:
            import tkinter  # noqa: F401
            if not (sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))):
                return run_control_window(url, proc, args.port)
        except Exception:
            pass

    # Default seamless single-window mode: closing the Studio window cleanly shuts down the server.
    if not wait_until_ready(url, timeout_s=30.0):
        _terminate_proc_tree(proc)
        return 1

    browser_proc = open_app_window(url, width=1440, height=900, owned=True)
    if browser_proc is not None:
        try:
            t0 = time.time()
            browser_proc.wait()
            # If the browser immediately handed off (<2s), keep waiting on the server instead
            if (time.time() - t0) < 2.0 and proc.poll() is None:
                proc.wait()
        except KeyboardInterrupt:
            _terminate_proc_tree(browser_proc)
        finally:
            stop_server(url)
            if proc.poll() is None:
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    _terminate_proc_tree(proc)
        return 0

    try:
        return proc.wait()
    except KeyboardInterrupt:
        stop_server(url)
        _terminate_proc_tree(proc)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
