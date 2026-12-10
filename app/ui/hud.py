"""Starts and stops the Electron HUD (ui/) on Windows, where there is no systemd kaz-ui.service.

The HUD runs as a child of KAZ: started with `kaz-ai start` (unless in standby), stopped on
standby and when KAZ exits. A HUD that is already running (started by hand) is left alone.
"""
from __future__ import annotations
import atexit
import subprocess
from pathlib import Path

from app.core.config import DATA_DIR, get_config
from app.core.ipc import ipc_exists
from app.core.logging import get_logger
from app.ui.bridge import SOCK_PATH

UI_DIR = Path(__file__).resolve().parents[2] / "ui"
ELECTRON = UI_DIR / "node_modules" / "electron" / "dist" / "electron.exe"

_proc: subprocess.Popen | None = None

def start() -> bool:
    """Launch the HUD if it isn't running. Returns False when it can't be launched."""
    global _proc
    if (_proc and _proc.poll() is None) or ipc_exists(SOCK_PATH):
        return True
    log = get_logger("kaz-ai.hud")
    if not ELECTRON.exists():
        log.warning("HUD not started: %s is missing. Run `npm install` in ui/.", ELECTRON)
        return False
    log_path = Path((get_config().get("logging.file") or str(DATA_DIR / "logs" / "kaz-ai.log"))).expanduser().with_name("hud.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as out:  # the child keeps its own handle
        _proc = subprocess.Popen([str(ELECTRON), "."], cwd=str(UI_DIR), stdout=out, stderr=subprocess.STDOUT)
    log.info("HUD started (pid %s), output in %s", _proc.pid, log_path)
    return True

def stop() -> None:
    """Close the HUD this process started, including Electron's helper processes."""
    global _proc
    if _proc and _proc.poll() is None:
        subprocess.run(["taskkill", "/PID", str(_proc.pid), "/T", "/F"], capture_output=True)
    _proc = None

atexit.register(stop)
