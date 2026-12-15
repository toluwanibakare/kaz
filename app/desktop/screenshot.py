"""Screenshots on GNOME Wayland.

Capture goes through the XDG portal (the only reliable route; `mss` returns a black frame on Wayland).
The result can be copied to the clipboard as an image, like pressing Print Screen.
"""
from __future__ import annotations
import asyncio
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from app.core.launch import module_command

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCREENSHOT_DIR = Path.home() / "Pictures" / "Screenshots"

async def capture_screen() -> tuple[bool, str]:
    """Capture the whole screen. Returns (ok, path_or_error). The file is a fresh PNG in a temp dir."""
    if sys.platform == "win32":   # the portal helper needs PyGObject (Linux only); Windows grabs with mss
        from app.platform.windows import grab_screen_png
        try:
            return True, await asyncio.to_thread(grab_screen_png)
        except Exception as e:
            return False, f"Screen capture failed: {e}"
    proc = await asyncio.create_subprocess_exec(
        *module_command("app.desktop.portal_screenshot"), cwd=str(PROJECT_ROOT),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill()
        return False, "The screenshot timed out."
    try:
        res = json.loads(out.decode().strip().splitlines()[-1])
    except Exception:
        return False, "The screenshot helper returned nothing."
    if not res.get("ok"):
        return False, res.get("error", "Screenshot failed.")

    src = Path(res["path"])
    if not src.exists() or src.stat().st_size == 0:
        return False, "The screenshot file is empty."
    tmp = Path(tempfile.mkdtemp(prefix="kaz-shot-")) / "screen.png"
    shutil.move(str(src), tmp)  # the portal drops files in ~/Pictures; keep that folder clean
    return True, str(tmp)

def latest_screenshot() -> Path | None:
    """The most recently saved screenshot (GNOME's own Shift+Print save, or the portal-capture fallback), if any."""
    if not SCREENSHOT_DIR.exists():
        return None
    shots = [p for p in SCREENSHOT_DIR.glob("*.png") if p.stat().st_size > 0]
    return max(shots, key=lambda p: p.stat().st_mtime) if shots else None

def copy_image_to_clipboard(path: str | Path) -> bool:
    if shutil.which("wl-copy"):
        try:
            with open(path, "rb") as f:
                subprocess.run(["wl-copy", "--type", "image/png"], stdin=f, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=True)
            return True
        except Exception:
            pass
    if shutil.which("xclip"):
        try:
            subprocess.run(["xclip", "-selection", "clipboard", "-t", "image/png", "-i", str(path)], timeout=5, check=True)
            return True
        except Exception:
            pass
    return False

def save_to_pictures(path: str | Path) -> Path:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    name = datetime.datetime.now().strftime("Screenshot from %Y-%m-%d %H-%M-%S.png")
    dest = SCREENSHOT_DIR / name
    shutil.copy(str(path), dest)
    return dest

def _ydotool(*keys: str) -> tuple[bool, str]:
    if not shutil.which("ydotool"):
        return False, "ydotool isn't installed."
    env = dict(os.environ, YDOTOOL_SOCKET=os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), ".ydotool_socket"))
    try:
        subprocess.run(["ydotool", "key", *keys], env=env, timeout=5, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, ""
    except Exception as e:
        return False, f"keyboard helper failed: {e}"

async def shell_screenshot(timeout_s: float = 6.0) -> tuple[bool, str]:
    """Take the screenshot exactly like the real Shift+Print: GNOME flashes, saves to Pictures/Screenshots AND
    copies the image to the clipboard itself (reliable; no clipboard focus tricks needed)."""
    import time
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    started = time.time()
    ok, err = _ydotool("42:1", "99:1", "99:0", "42:0")  # Shift down, Print down/up, Shift up
    if not ok:
        return False, err
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        await asyncio.sleep(0.2)
        fresh = [p for p in SCREENSHOT_DIR.glob("*.png") if p.stat().st_mtime >= started - 0.5 and p.stat().st_size > 0]
        if fresh:
            await asyncio.sleep(0.3)  # let GNOME finish setting the clipboard
            return True, str(max(fresh, key=lambda p: p.stat().st_mtime))
    return False, "GNOME didn't produce a screenshot."

def press_print_screen() -> tuple[bool, str]:
    """Open GNOME's own screenshot UI (area/window picker) by pressing the Print key."""
    ok, err = _ydotool("99:1", "99:0")
    return (True, "Opened the screenshot tool.") if ok else (False, f"I couldn't press Print Screen: {err}")

# Kept for older callers (diagnostics, tests): synchronous capture that returns a path.
def take_screenshot(output: str | Path | None = None) -> tuple[bool, str]:
    ok, res = asyncio.run(capture_screen())
    if ok and output:
        shutil.move(res, output)
        res = str(output)
    return ok, res
