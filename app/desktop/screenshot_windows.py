"""Screenshots on Windows: the counterpart of the GNOME Shift+Print path in app/desktop/screenshot.py.

Whole screen: capture with mss, save to Pictures/Screenshots (Windows' own screenshot folder, and where the phone
remote looks for a thumbnail), and put the image on the clipboard. Area: open the Windows snipping overlay
(Win+Shift+S), which copies the chosen region itself.
"""
from __future__ import annotations
import ctypes
import io
import os
import time
from pathlib import Path


def copy_image(path: str | Path) -> bool:
    """Image to the clipboard as a DIB (BMP without its 14-byte file header), which every Windows app pastes."""
    try:
        import win32clipboard
        from PIL import Image
        buf = io.BytesIO()
        with Image.open(path) as im:
            im.convert("RGB").save(buf, "BMP")
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32clipboard.CF_DIB, buf.getvalue()[14:])
        finally:
            win32clipboard.CloseClipboard()
        return True
    except Exception:
        return False


def open_snip() -> tuple[bool, str]:
    keys = (0x5B, 0x10, 0x53)   # Left Win, Shift, S
    kbd = ctypes.windll.user32.keybd_event
    for k in keys:
        kbd(k, 0, 0, 0)
    time.sleep(0.05)
    for k in reversed(keys):
        kbd(k, 0, 2, 0)         # KEYEVENTF_KEYUP
    return True, "Select the area you want and it will be copied to your clipboard."


def take(mode: str) -> tuple[bool, str]:
    if any(k in mode for k in ("area", "region", "select", "window", "part", "crop")):
        return open_snip()
    from app.desktop.screenshot import save_to_pictures
    from app.platform.windows import grab_screen_png
    try:
        tmp = grab_screen_png()
    except Exception as e:
        return False, f"I couldn't take a screenshot: {e}"
    try:
        saved = save_to_pictures(tmp)
    finally:
        os.unlink(tmp)
    if copy_image(saved):
        return True, "Screenshot taken and copied to your clipboard."
    return True, f"Screenshot saved to {saved.name}, but I couldn't copy it to the clipboard."
