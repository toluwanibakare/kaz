"""Records copied text into the clipboard history (Windows).

Polls the clipboard sequence number, which Windows bumps on every change, so the clipboard itself is only
opened when something was copied. Skipped: anything the copying app marks as private (password managers set
these formats so clipboard tools and Windows' own Win+V history leave secrets out), non-text copies, and KAZ's
own clipboard changes (app/desktop/clipboard.py marks them).
"""
from __future__ import annotations
import asyncio
import sys
import time

from app.core.logging import get_logger

IS_WINDOWS = sys.platform == "win32"
PRIVATE_FORMATS = ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")
HISTORY_FORMAT = "CanIncludeInClipboardHistory"   # a DWORD 0 means "keep out of history"

paused = False   # "pause clipboard history"; back on at the next start


def sequence_number() -> int:
    import ctypes
    return ctypes.windll.user32.GetClipboardSequenceNumber()


def read_copied_text() -> tuple[bool, str | None]:
    """(read, text). read is False when another app holds the clipboard (try again); text is None when the
    copy is private or not text."""
    import win32clipboard as wc
    import win32con
    try:
        wc.OpenClipboard()
    except Exception:
        return False, None
    try:
        if any(wc.IsClipboardFormatAvailable(wc.RegisterClipboardFormat(f)) for f in PRIVATE_FORMATS):
            return True, None
        hist = wc.RegisterClipboardFormat(HISTORY_FORMAT)
        if wc.IsClipboardFormatAvailable(hist):
            data = wc.GetClipboardData(hist)
            if isinstance(data, bytes) and int.from_bytes(data[:4], "little") == 0:
                return True, None
        if not wc.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return True, None
        return True, str(wc.GetClipboardData(win32con.CF_UNICODETEXT))
    except Exception:
        return False, None
    finally:
        try:
            wc.CloseClipboard()
        except Exception:
            pass


async def watch_clipboard(store, interval: float = 0.5) -> None:
    if not IS_WINDOWS:
        return
    from app.desktop import clipboard
    log = get_logger("kaz-ai.clipboard")
    last = sequence_number()   # what was on the clipboard before KAZ started is not recorded
    while True:
        await asyncio.sleep(interval)
        try:
            seq = sequence_number()
            if seq == last:
                continue
            if paused or time.monotonic() < clipboard.own_change_until:
                last = seq
                continue
            read, text = await asyncio.to_thread(read_copied_text)
            if not read:
                continue   # clipboard busy: retry on the next tick
            last = seq
            if text:
                await asyncio.to_thread(store.add, text)
        except Exception as e:
            log.warning("clipboard history: %s", e)
