"""Clipboard via wl-clipboard (Wayland) with fallback; the Win32 clipboard on Windows."""
from __future__ import annotations
import asyncio
import shutil
import subprocess
import sys
import time

IS_WINDOWS = sys.platform == "win32"
_VK_CONTROL, _VK_C, _VK_V, _KEYUP = 0x11, 0x43, 0x56, 0x0002
own_change_until = 0.0   # clipboard changes before this monotonic time are KAZ's own (app/desktop/clipboard_watch.py skips them)

def _mark_own_change(seconds: float = 1.5) -> None:
    global own_change_until
    own_change_until = time.monotonic() + seconds

def paste_keystroke() -> bool:
    """Press Ctrl+V in the focused app (Windows). False elsewhere: the caller tells the user to paste."""
    if not IS_WINDOWS:
        return False
    import ctypes
    for vk, flags in ((_VK_CONTROL, 0), (_VK_V, 0), (_VK_V, _KEYUP), (_VK_CONTROL, _KEYUP)):
        ctypes.windll.user32.keybd_event(vk, 0, flags, 0)
    return True

def _windows():
    from app.platform import get_platform_adapter
    return get_platform_adapter()

async def copy_selection_windows() -> str:
    """Press Ctrl+C in the focused app and return what it copied, then put the previous clipboard text back.
    The clipboard sequence number shows whether the app copied anything, so selecting the same text twice
    still works and an empty selection never returns stale clipboard content."""
    import ctypes
    user32 = ctypes.windll.user32
    _mark_own_change()   # the Ctrl+C below and the restore are not the user's copies
    before = get_clipboard()
    seq = user32.GetClipboardSequenceNumber()
    for vk, flags in ((_VK_CONTROL, 0), (_VK_C, 0), (_VK_C, _KEYUP), (_VK_CONTROL, _KEYUP)):
        user32.keybd_event(vk, 0, flags, 0)
    for _ in range(25):  # up to ~0.5s for the app to copy
        await asyncio.sleep(0.02)
        if user32.GetClipboardSequenceNumber() != seq:
            break
    else:
        return ""
    await asyncio.sleep(0.03)  # let the app finish writing every format
    copied = get_clipboard()
    if before:
        set_clipboard(before)
    return copied

def get_clipboard() -> str:
    if IS_WINDOWS:
        return _windows().get_clipboard()
    if shutil.which("wl-paste"):
        try:
            return subprocess.check_output(["wl-paste", "-n"], text=True, timeout=3)
        except Exception:
            pass
    if shutil.which("xclip"):
        try:
            return subprocess.check_output(["xclip", "-selection", "clipboard", "-o"], text=True, timeout=3)
        except Exception:
            pass
    return ""

def set_clipboard(text: str) -> bool:
    if IS_WINDOWS:
        _mark_own_change()
        return _windows().set_clipboard(text)
    if shutil.which("wl-copy"):
        try:
            subprocess.run(["wl-copy"], input=text.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
            return True
        except Exception:
            pass
    if shutil.which("xclip"):
        try:
            subprocess.run(["xclip", "-selection", "clipboard"], input=text.encode(), timeout=3)
            return True
        except Exception:
            pass
    return False

async def get_selected_text() -> str:
    if IS_WINDOWS:
        text = await copy_selection_windows()
        return text or "[No selected text. Highlight some text and try again.]"
    # Wayland: selection is clipboard; fallback instruct user to copy
    if shutil.which("wl-paste"):
        try:
            # wl-paste --primary for selection
            return subprocess.check_output(["wl-paste", "-p", "-n"], text=True, timeout=3)
        except Exception:
            pass
    text = get_clipboard()
    if text:
        return text
    return "[No selected text — copy the text and try again.]"
