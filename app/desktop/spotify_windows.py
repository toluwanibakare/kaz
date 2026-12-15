"""Spotify state and volume on Windows, the counterpart of the MPRIS calls in app/desktop/music_watch.py.

Windows has no MPRIS. The Spotify desktop app titles its window "Artist - Song" while playing and "Spotify ..."
otherwise, so paused and idle look the same: like Linux, "paused" is only reported for the track last seen playing.
Volume is Spotify's own audio session (pycaw), which exists once Spotify has played something. These calls block
briefly, so music_watch runs them in a thread.
"""
from __future__ import annotations
import ctypes
from ctypes import wintypes

_last: dict | None = None   # {"title", "artist"} of the track last seen playing


def _pids() -> set[int]:
    import psutil
    return {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "spotify.exe"}


def _titles(pids: set[int]) -> list[str]:
    """Window titles of Spotify's windows, hidden ones included (Spotify closed to the tray keeps its title)."""
    user32, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        n = user32.GetWindowTextLengthW(hwnd) if pid.value in pids else 0
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            found.append(buf.value)
        return True
    user32.EnumWindows(each, 0)
    return found


def parse(titles: list[str]) -> dict | None:
    """{"title", "artist"} from a playing title ("Artist - Song"), None when nothing is playing."""
    for t in titles:
        if " - " in t and not t.startswith("Spotify"):
            artist, title = t.split(" - ", 1)
            return {"title": title.strip(), "artist": artist.strip()}
    return None


def _session_volume():
    import comtypes
    from pycaw.pycaw import AudioUtilities
    comtypes.CoInitialize()   # this runs on a worker thread
    for s in AudioUtilities.GetAllSessions():
        if s.Process and s.Process.name().lower() == "spotify.exe":
            return s.SimpleAudioVolume
    return None


def get_volume() -> int | None:
    try:
        vol = _session_volume()
        return round(vol.GetMasterVolume() * 100) if vol else None
    except Exception:
        return None


def set_volume(percent: float) -> int | None:
    try:
        vol = _session_volume()
        if not vol:
            return None
        vol.SetMasterVolume(max(0.0, min(1.0, float(percent) / 100.0)), None)
        return round(vol.GetMasterVolume() * 100)
    except Exception:
        return None


def current_track() -> dict | None:
    """The playing track, None when Spotify is closed, paused or idle (also used by app/audio/ducking.py)."""
    pids = _pids()
    return parse(_titles(pids)) if pids else None


def now_playing() -> dict:
    global _last
    pids = _pids()
    if not pids:
        _last = None
        return {"playing": False, "paused": False, "title": "", "artist": ""}
    track = parse(_titles(pids))
    if track:
        _last = track
        return {"playing": True, "paused": False, **track, "volume": get_volume()}
    if _last:
        return {"playing": False, "paused": True, **_last, "volume": get_volume()}
    return {"playing": False, "paused": False, "title": "", "artist": ""}
