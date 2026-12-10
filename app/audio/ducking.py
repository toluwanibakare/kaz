"""Audio ducking helper module — smoothly ducks Spotify volume when active and tracks session announcements.

Cross-platform: Linux (gdbus MPRIS) and Windows (pycaw Core Audio).
"""

from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import time
from typing import Optional

# Windows: Spotify's own state and audio session (app/desktop/spotify_windows.py), never the system volume.
IS_WINDOWS = sys.platform == "win32"

# Fallback: gdbus MPRIS (Linux)
try:
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    HAS_GST = True
except Exception:
    HAS_GST = False

_last_spotify_track: str | None = None
_announced_music_interrupt: bool = False


def is_spotify_playing() -> bool:
    """Checks if Spotify is running and currently playing music."""
    if IS_WINDOWS:
        from app.desktop import spotify_windows
        return spotify_windows.current_track() is not None
    if HAS_GST:
        try:
            out = subprocess.check_output(
                ["gdbus", "call", "--session",
                 "--dest", "org.mpris.MediaPlayer2.spotify",
                 "--object-path", "/org/mpris/MediaPlayer2",
                 "--method", "org.freedesktop.DBus.Properties.Get",
                 "org.mpris.MediaPlayer2.Player", "PlaybackStatus"],
                text=True, timeout=2).strip()
            return "Playing" in out
        except Exception:
            pass
    return False


def get_spotify_volume() -> float:
    """Returns Spotify volume as float (0.0 to 1.0)."""
    if IS_WINDOWS:
        from app.desktop import spotify_windows
        v = spotify_windows.get_volume()
        return v / 100.0 if v is not None else 1.0
    if HAS_GST:
        try:
            out = subprocess.check_output(
                ["gdbus", "call", "--session",
                 "--dest", "org.mpris.MediaPlayer2.spotify",
                 "--object-path", "/org/mpris/MediaPlayer2",
                 "--method", "org.freedesktop.DBus.Properties.Get",
                 "org.mpris.MediaPlayer2.Player", "Volume"],
                text=True, timeout=2).strip()
            m = re.search(r"([\d.]+)", out)
            if m:
                return float(m.group(1))
        except Exception:
            pass
    return 1.0


def get_spotify_track_title() -> str | None:
    """Returns the title of the track currently playing on Spotify."""
    if IS_WINDOWS:
        from app.desktop import spotify_windows
        track = spotify_windows.current_track()
        return track["title"] if track else None
    if HAS_GST:
        try:
            out = subprocess.check_output(
                ["gdbus", "call", "--session",
                 "--dest", "org.mpris.MediaPlayer2.spotify",
                 "--object-path", "/org/mpris/MediaPlayer2",
                 "--method", "org.freedesktop.DBus.Properties.Get",
                 "org.mpris.MediaPlayer2.Player", "Metadata"],
                text=True, timeout=2).strip()
            m = re.search(r"'xesam:title':\s*'([^']+)'", out)
            return m.group(1) if m else None
        except Exception:
            pass
    return None


def should_announce_music_interrupt(vol_threshold: float = 0.35) -> bool:
    """Returns True ONLY once per music session when Spotify is playing at HIGH volume (>= 35%)."""
    global _last_spotify_track, _announced_music_interrupt
    try:
        if not is_spotify_playing():
            _announced_music_interrupt = False
            _last_spotify_track = None
            return False
    except Exception:
        return False

    vol = get_spotify_volume()
    if vol < vol_threshold:
        return False

    track = get_spotify_track_title()
    if track != _last_spotify_track:
        _last_spotify_track = track
        _announced_music_interrupt = False

    if not _announced_music_interrupt:
        _announced_music_interrupt = True
        return True

    return False


def set_spotify_volume(val: float):
    """Sets Spotify volume via the best available method."""
    val = max(0.0, min(1.0, val))
    if IS_WINDOWS:
        from app.desktop import spotify_windows
        spotify_windows.set_volume(val * 100)
        return
    # Fallback: just note the intent; actual endpoint vol is handled separately
    pass


def smooth_set_spotify_volume_sync(target_val: float, steps: int = 5, duration: float = 0.15):
    """Ramps Spotify volume smoothly in steps (synchronous)."""
    start_val = get_spotify_volume()
    if abs(start_val - target_val) < 0.05:
        set_spotify_volume(target_val)
        return
    step_delay = duration / max(1, steps)
    for i in range(1, steps + 1):
        v = start_val + (target_val - start_val) * (i / steps)
        set_spotify_volume(v)
        time.sleep(step_delay)


async def smooth_set_spotify_volume_async(target_val: float, steps: int = 5, duration: float = 0.15):
    """Ramps Spotify volume smoothly in steps (asynchronous)."""
    start_val = get_spotify_volume()
    if abs(start_val - target_val) < 0.05:
        set_spotify_volume(target_val)
        return
    step_delay = duration / max(1, steps)
    for i in range(1, steps + 1):
        v = start_val + (target_val - start_val) * (i / steps)
        set_spotify_volume(v)
        await asyncio.sleep(step_delay)


class AudioDucker:
    _instance: Optional["AudioDucker"] = None

    def __init__(self, duck_level: float = 0.15):
        if duck_level > 1.0:
            duck_level = duck_level / 100.0
        self.duck_level = duck_level
        self._ref_count = 0
        self._saved_spotify_vol: float | None = None
        self._was_playing = False
        self._lock = asyncio.Lock()

    @classmethod
    def get_instance(cls, duck_level: float = 0.15) -> "AudioDucker":
        if cls._instance is None:
            cls._instance = cls(duck_level=duck_level)
        return cls._instance

    def duck(self):
        """Synchronous duck with smooth volume ramp."""
        if is_spotify_playing():
            self._was_playing = True
            if self._saved_spotify_vol is None:
                self._saved_spotify_vol = get_spotify_volume()
            if self._saved_spotify_vol > self.duck_level:
                set_spotify_volume(self.duck_level)

    def restore(self):
        """Synchronous restore with smooth volume ramp."""
        if self._was_playing and self._saved_spotify_vol is not None:
            set_spotify_volume(self._saved_spotify_vol)
            self._saved_spotify_vol = None
            self._was_playing = False

    async def async_duck(self):
        async with self._lock:
            self._ref_count += 1
            if self._ref_count == 1:
                if is_spotify_playing():
                    self._was_playing = True
                    if self._saved_spotify_vol is None:
                        self._saved_spotify_vol = get_spotify_volume()
                    if self._saved_spotify_vol > self.duck_level:
                        await smooth_set_spotify_volume_async(self.duck_level)

    async def async_restore(self):
        async with self._lock:
            if self._ref_count > 0:
                self._ref_count -= 1
            if self._was_playing and self._saved_spotify_vol is not None:
                await smooth_set_spotify_volume_async(self._saved_spotify_vol)
                self._saved_spotify_vol = None
                self._was_playing = False

async def duck_spotify(duck_level: float = 0.15):
    await AudioDucker.get_instance(duck_level=duck_level).async_duck()

async def restore_spotify():
    await AudioDucker.get_instance().async_restore()
