"""Best-effort bridge to the Electron HUD (ui/) over a unix socket (named pipe on Windows).

Protocol: newline-delimited JSON, see ui/main.js. Every call is non-fatal: if the HUD
isn't running, send() returns False and callers fall back to the old behaviour.
"""
from __future__ import annotations
import json
import socket

from app.core.ipc import IS_WINDOWS, ipc_path, open_pipe

SOCK_PATH = ipc_path("kaz-ui")

def send(event: dict) -> bool:
    data = (json.dumps(event) + "\n").encode()
    if IS_WINDOWS:
        try:
            with open_pipe(SOCK_PATH, "wb", 0.2) as f:
                f.write(data)
                # Closing right after the write could drop the message on a busy CPU (the HUD never read it,
                # measured 4 losses in 20 bursts of 50); FlushFileBuffers returns once the HUD has read it.
                import ctypes, msvcrt
                ctypes.windll.kernel32.FlushFileBuffers(msvcrt.get_osfhandle(f.fileno()))
            return True
        except OSError:
            return False
    if not hasattr(socket, "AF_UNIX"):
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(0.2)
            s.connect(SOCK_PATH)
            s.sendall(data)
        return True
    except OSError:
        return False

HUD_STATES = {"idle", "listening", "transcribing", "thinking", "executing", "speaking", "dictating", "approval", "notice", "error"}
STATE_ALIASES = {"reasoning": "thinking", "reminder set": "executing", "timer set": "executing", "alarm set": "executing",
                 "timer error": "error", "alarm error": "error", "network disconnected": "error", "battery low": "error"}

def normalize_state(state: str) -> str:
    low = state.strip().lower()
    low = STATE_ALIASES.get(low, low)
    return low if low in HUD_STATES else "notice"

def send_state(state: str, text: str = "") -> bool:
    return send({"type": "state", "state": normalize_state(state), "text": text})

def send_sound(name: str) -> bool:
    return send({"type": "sound", "name": name})

_level_sock: socket.socket | None = None
_level_pipe = None

def _send_level_pipe(msg: bytes) -> bool:
    global _level_pipe
    for _ in (0, 1):
        try:
            if _level_pipe is None:
                _level_pipe = open_pipe(SOCK_PATH, "wb", 0.05)
            _level_pipe.write(msg)
            return True
        except OSError:
            try:
                if _level_pipe:
                    _level_pipe.close()
            except OSError:
                pass
            _level_pipe = None  # stale pipe (HUD restarted) or no HUD: reconnect once
    return False

def send_level(level: float) -> bool:
    """High-rate (~30/s) loudness updates: keep one connection open instead of reconnecting for every message."""
    msg = (json.dumps({"type": "level", "v": round(max(0.0, min(1.0, level)), 3)}) + "\n").encode()
    if IS_WINDOWS:
        return _send_level_pipe(msg)
    if not hasattr(socket, "AF_UNIX"):
        return False
    global _level_sock
    for _ in (0, 1):
        try:
            if _level_sock is None:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(0.05)
                s.connect(SOCK_PATH)
                _level_sock = s
            _level_sock.sendall(msg)
            return True
        except (socket.timeout, BlockingIOError):
            return False  # HUD is busy: drop this sample rather than stall the audio loop
        except OSError:
            try:
                if _level_sock:
                    _level_sock.close()
            except OSError:
                pass
            _level_sock = None  # stale connection (HUD restarted): reconnect once
    return False

def send_timer_add(timer_id: int, label: str, duration_s: float, ends_at_epoch_s: float, alarm: bool = False) -> bool:
    return send({"type": "timer", "action": "add", "id": timer_id, "label": label,
                 "duration": int(duration_s * 1000), "ends_at": int(ends_at_epoch_s * 1000), "alarm": alarm})

def send_timer_remove(timer_id: int) -> bool:
    return send({"type": "timer", "action": "remove", "id": timer_id})

def send_timer_clear() -> bool:
    """Tell the HUD to drop every countdown (e.g. after a daemon restart, which forgets in-memory timers)."""
    return send({"type": "timer", "action": "clear"})

def send_reply(text: str) -> bool:
    """Show a (possibly long) reply in the HUD's card under the island."""
    return send({"type": "reply", "text": text})

def send_input_open() -> bool:
    """Ask the HUD to open its typing box."""
    return send({"type": "input", "action": "open"})

def send_visibility(show: bool) -> bool:
    """Hide/show the whole HUD window itself (not just its contents) — the Super+Shift+H privacy hotkey."""
    return send({"type": "visibility", "show": show})
