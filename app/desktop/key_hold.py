"""Hold-to-ask: hold Right Ctrl, drag-select text with the mouse as normal, release Right Ctrl — KAZ grabs the
selection and opens the Ask panel immediately, folding the existing two-step "select, then press Super+Shift+E"
into one gesture.

GNOME's own custom-shortcut system only fires once on key PRESS; there is no hold/release signal available through
it. The only way to genuinely detect a hold-and-release is to read the keyboard's raw input events directly — this
module does exactly that, and ONLY that: it watches for the Right Ctrl key's down/up events on real keyboard
devices, and nothing else. No other key is inspected, logged, or stored; events are matched by code and discarded
immediately. This needs read access to /dev/input/event*, which the `input` group already grants (the same group
needed for `ydotool`'s key-sending, already relied on elsewhere in this project).
"""
from __future__ import annotations
import asyncio
import logging
import sys
import time
from typing import Awaitable, Callable

log = logging.getLogger("kaz-ai.key_hold")

HOLD_KEY_NAME = "KEY_RIGHTCTRL"
_EXCLUDE_SUBSTR = "ydotoold"   # KAZ's own synthetic output device: never react to keys KAZ itself sent
MIN_HOLD_MS = 150.0            # ignore an accidental tap

def _real_keyboards():
    """Real hardware keyboards exposing the hold key, never KAZ's own synthetic ydotool device."""
    import evdev
    hold_code = evdev.ecodes.ecodes[HOLD_KEY_NAME]
    out = []
    for path in evdev.list_devices():
        try:
            dev = evdev.InputDevice(path)
            if _EXCLUDE_SUBSTR.lower() in dev.name.lower():
                continue
            if hold_code in dev.capabilities().get(evdev.ecodes.EV_KEY, []):
                out.append(dev)
        except Exception:
            continue
    return out

def held_long_enough(down_at: float, up_at: float, min_ms: float = MIN_HOLD_MS) -> bool:
    return (up_at - down_at) * 1000.0 >= min_ms

async def _watch_device(dev, on_release: Callable[[], Awaitable[None]]):
    import evdev
    hold_code = evdev.ecodes.ecodes[HOLD_KEY_NAME]
    down_at: float | None = None
    try:
        async for event in dev.async_read_loop():
            if event.type != evdev.ecodes.EV_KEY or event.code != hold_code:
                continue
            if event.value == 1:       # down (ignore 2 = autorepeat)
                down_at = time.monotonic()
            elif event.value == 0:     # up
                if down_at is not None and held_long_enough(down_at, time.monotonic()):
                    try:
                        await on_release()
                    except Exception:
                        log.exception("hold-to-ask handler failed")
                down_at = None
    except (OSError, PermissionError) as e:
        log.warning("Can't read %s for hold-to-ask: %s", dev.path, e)
    except Exception:
        log.exception("Hold-to-ask listener on %s stopped unexpectedly", dev.path)

_VK_RCONTROL, _VK_LBUTTON = 0xA3, 0x01

async def _watch_windows(on_release: Callable[[], Awaitable[None]], key_down=None, poll_s: float = 0.02):
    """Windows has no evdev: poll GetAsyncKeyState for Right Ctrl and the left mouse button, nothing else.
    Fires only if the mouse button went down during the hold (the drag-select gesture), so ordinary Right Ctrl
    shortcuts never trigger the simulated Ctrl+C that grabs the selection."""
    if key_down is None:
        import ctypes
        state = ctypes.windll.user32.GetAsyncKeyState
        key_down = lambda vk: bool(state(vk) & 0x8000)
    down_at: float | None = None
    dragged = False
    while True:
        await asyncio.sleep(poll_s)
        if key_down(_VK_RCONTROL):
            if down_at is None:
                down_at, dragged = time.monotonic(), False
            dragged = dragged or key_down(_VK_LBUTTON)
        elif down_at is not None:
            if dragged and held_long_enough(down_at, time.monotonic()):
                try:
                    await on_release()
                except Exception:
                    log.exception("hold-to-ask handler failed")
            down_at = None

async def watch_hold_key(on_release: Callable[[], Awaitable[None]]):
    """Runs forever (one task per real keyboard device found). Best-effort: a missing `evdev` install, or no
    readable keyboard device, just means this feature is silently unavailable — never crashes the daemon."""
    if sys.platform == "win32":
        log.info("Hold-to-ask listening: hold Right Ctrl, drag-select, release")
        await _watch_windows(on_release)
        return
    try:
        import evdev  # noqa: F401
    except ImportError:
        log.warning("`evdev` isn't installed: hold-to-ask (Right Ctrl) is unavailable.")
        return
    devices = _real_keyboards()
    if not devices:
        log.warning("No readable keyboard device found for hold-to-ask (check the `input` group).")
        return
    log.info("Hold-to-ask listening on: %s", ", ".join(d.name for d in devices))
    await asyncio.gather(*(_watch_device(d, on_release) for d in devices))
