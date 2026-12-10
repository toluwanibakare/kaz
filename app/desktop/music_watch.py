"""Watches MPRIS players and tells the HUD whether music is playing (island colour-cycle + hover pause button).
On Windows there is no MPRIS: Spotify's state and volume come from app/desktop/spotify_windows.py."""
from __future__ import annotations
import asyncio
import re
import sys

IS_WINDOWS = sys.platform == "win32"

def _meta_value(out: str, key: str) -> str:
    m = re.search(r"'%s':\s*<(?:\[)?'((?:[^'\\]|\\.)*)'" % re.escape(key), out)
    return m.group(1).replace("\\'", "'") if m else ""

LAST_DEST: str | None = None   # the player that was last seen playing: the one a paused play button resumes

async def get_volume(dest: str) -> int | None:
    """Player volume as 0-100 (MPRIS Volume property), or None if the player doesn't expose it."""
    from app.tools.spotify import _gdbus, MPRIS_PATH, PLAYER_IFACE
    rc, out = await _gdbus("call", "--session", "--dest", dest, "--object-path", MPRIS_PATH,
                           "--method", "org.freedesktop.DBus.Properties.Get", PLAYER_IFACE, "Volume")
    m = re.search(r"<([\d.]+)>", out) if rc == 0 else None
    return round(float(m.group(1)) * 100) if m else None

_vol_lock = asyncio.Lock()

async def set_volume(percent: float) -> int | None:
    """Set Spotify's own volume (or the player last seen playing). Returns the new 0-100 value, None on failure."""
    if IS_WINDOWS:
        from app.desktop import spotify_windows
        async with _vol_lock:
            return await asyncio.to_thread(spotify_windows.set_volume, percent)
    from app.tools.media import _mpris_players
    from app.tools.spotify import _gdbus, MPRIS_NAME, MPRIS_PATH, PLAYER_IFACE
    players = await _mpris_players()
    dest = MPRIS_NAME if MPRIS_NAME in players else (LAST_DEST if LAST_DEST in players else None)
    if not dest:
        return None
    v = max(0.0, min(1.0, float(percent) / 100.0))
    async with _vol_lock:   # one change at a time, so the last request always wins
        rc, _ = await _gdbus("call", "--session", "--dest", dest, "--object-path", MPRIS_PATH, "--method",
                             "org.freedesktop.DBus.Properties.Set", PLAYER_IFACE, "Volume", f"<double {v:.3f}>")
        if rc != 0:
            return None
        return await get_volume(dest)   # report what the player actually has

async def _info(dest: str) -> dict:
    from app.tools.spotify import _gdbus, MPRIS_PATH, PLAYER_IFACE
    rc, out = await _gdbus("call", "--session", "--dest", dest, "--object-path", MPRIS_PATH,
                           "--method", "org.freedesktop.DBus.Properties.Get", PLAYER_IFACE, "Metadata")
    return {"title": _meta_value(out, "xesam:title") if rc == 0 else "",
            "artist": _meta_value(out, "xesam:artist") if rc == 0 else "",
            "volume": await get_volume(dest)}

async def now_playing() -> dict:
    """Playing: the first playing player. Paused: only the player we last saw playing (so the island offers to resume
    the thing you just paused, not some idle browser tab)."""
    global LAST_DEST
    if IS_WINDOWS:
        from app.desktop import spotify_windows
        return await asyncio.to_thread(spotify_windows.now_playing)
    from app.tools.media import _mpris_players, _status
    players = await _mpris_players()
    for dest in players:
        if "Playing" in await _status(dest):
            LAST_DEST = dest
            return {"playing": True, "paused": False, **await _info(dest)}
    if LAST_DEST and LAST_DEST in players and "Paused" in await _status(LAST_DEST):
        return {"playing": False, "paused": True, **await _info(LAST_DEST)}
    if LAST_DEST and LAST_DEST not in players:
        LAST_DEST = None
    return {"playing": False, "paused": False, "title": "", "artist": ""}

async def resume_last() -> bool:
    """Resume the player behind the paused indicator; False if there isn't one."""
    from app.tools.spotify import _gdbus, MPRIS_PATH, PLAYER_IFACE
    if IS_WINDOWS or not LAST_DEST:   # Windows: the caller falls back to the play/pause media key
        return False
    rc, _ = await _gdbus("call", "--session", "--dest", LAST_DEST, "--object-path", MPRIS_PATH, "--method", f"{PLAYER_IFACE}.Play")
    return rc == 0

async def watch(is_quiet, interval: float = 2.0):
    """Send a 'music' event to the HUD whenever the playing state or track changes (and every ~10 s as a heartbeat)."""
    from app.ui.bridge import send
    last, beat = None, 0
    while True:
        await asyncio.sleep(interval)
        if is_quiet():
            last = None
            continue
        try:
            cur = await now_playing()
        except Exception:
            continue
        beat += 1
        if cur != last or beat >= 5:
            send({"type": "music", **cur})
            last, beat = cur, 0
