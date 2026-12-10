"""Computer-audio capture for the Interview Copilot.

Captures what the machine plays (the interviewer's voice in a call), never the
microphone. On PipeWire/PulseAudio the monitor of the default sink is the
source; the same shape as app.audio.microphone (pactl plus ffmpeg). On Windows
the WASAPI loopback of the default output is the source (app.audio.loopback_windows).
"""
from __future__ import annotations
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

CHUNK_SECONDS_DEFAULT = 4
IS_WINDOWS = sys.platform == "win32"


@dataclass
class MonitorInfo:
    name: str
    description: str = ""
    is_default: bool = False

    @property
    def is_monitor(self) -> bool:
        return self.name.endswith(".monitor")


def _pactl(args: list[str]) -> str:
    return subprocess.check_output(["pactl"] + args, text=True, timeout=10)


def list_monitors() -> list[MonitorInfo]:
    """All monitor sources, from pactl. Empty list when PipeWire/Pulse is absent."""
    if IS_WINDOWS:
        name = default_monitor()
        return [MonitorInfo(name=name, is_default=True)] if name else []
    if not shutil.which("pactl"):
        return []
    try:
        out = _pactl(["list", "sources", "short"])
    except Exception:
        return []
    monitors = []
    for line in out.strip().splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1].endswith(".monitor"):
            monitors.append(MonitorInfo(name=parts[1]))
    if not monitors:
        try:
            sinks = _pactl(["list", "sinks", "short"])
            for line in sinks.strip().splitlines():
                parts = line.split()
                if len(parts) >= 2:
                    monitors.append(MonitorInfo(name=parts[1] + ".monitor"))
        except Exception:
            pass
    return monitors


def default_monitor() -> Optional[str]:
    """Monitor of the default sink, or None when it cannot be found."""
    if IS_WINDOWS:
        from app.audio.loopback_windows import loopback_device
        dev = loopback_device()
        return dev["name"] if dev else None
    if not shutil.which("pactl"):
        return None
    try:
        sink = _pactl(["get-default-sink"]).strip()
        if sink:
            return sink + ".monitor"
    except Exception:
        pass
    try:
        info = _pactl(["info"])
        for line in info.splitlines():
            if "Default Sink" in line:
                sink = line.split(":", 1)[1].strip()
                return sink + ".monitor" if sink else None
    except Exception:
        pass
    monitors = list_monitors()
    return monitors[0].name if monitors else None


def check_capture_available() -> tuple[bool, str]:
    """(ok, message) for the live capture path. Honest about what is missing."""
    if IS_WINDOWS:
        try:
            import pyaudiowpatch  # noqa: F401
        except ImportError:
            return False, "PyAudioWPatch not installed, live capture on Windows needs it (pip install PyAudioWPatch)"
        monitor = default_monitor()
        return (True, f"Ready, capturing {monitor}") if monitor else (False, "No speakers or headphones found to capture from")
    if not shutil.which("ffmpeg"):
        return False, "ffmpeg not found, live capture needs it"
    if not shutil.which("pactl") and not shutil.which("pw-record"):
        return False, "No PipeWire/PulseAudio tools found (pactl or pw-record)"
    monitor = default_monitor()
    if not monitor:
        return False, "No monitor source found. Check PipeWire/WirePlumber."
    return True, f"Ready, capturing monitor {monitor}"


class MonitorCapture:
    """Rolling ~4s WAV chunks from a monitor source, one ffmpeg run per chunk.

    Sequential short runs keep the design simple and each chunk is a plain WAV
    file the transcriber can read. Old chunks are deleted, only the newest
    max_kept are kept on disk.
    """

    def __init__(self, monitor: Optional[str] = None, chunk_seconds: int = CHUNK_SECONDS_DEFAULT,
                 workdir: Optional[str] = None, max_kept: int = 30):
        self.monitor = monitor or default_monitor()
        self.chunk_seconds = max(1, int(chunk_seconds))
        self.workdir = Path(workdir or Path(tempfile.gettempdir()) / "kaz-ai-copilot")
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.max_kept = max(1, int(max_kept))
        self._seq = 0
        self._stopped = False

    def stop(self) -> None:
        self._stopped = True

    def _prune(self) -> None:
        chunks = sorted(self.workdir.glob("chunk-*.wav"))
        for old in chunks[: -self.max_kept]:
            try:
                old.unlink()
            except OSError:
                pass

    def capture_chunk(self) -> Optional[Path]:
        """Record one chunk. None when stopped, or when ffmpeg/pactl is missing."""
        if self._stopped or not self.monitor:
            return None
        if IS_WINDOWS:
            from app.audio.loopback_windows import record_loopback
            self._seq += 1
            path = record_loopback(self.chunk_seconds, self.workdir / f"chunk-{self._seq:05d}.wav")
            if path:
                self._prune()
            return path
        if not shutil.which("ffmpeg"):
            return None
        self._seq += 1
        path = self.workdir / f"chunk-{self._seq:05d}.wav"
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "pulse", "-i", self.monitor,
               "-ac", "1", "-ar", "16000", "-t", str(self.chunk_seconds), str(path)]
        try:
            subprocess.run(cmd, check=False, capture_output=True, timeout=self.chunk_seconds + 10)
        except Exception:
            return None
        if not path.exists() or path.stat().st_size == 0:
            return None
        self._prune()
        return path

    async def capture_chunk_async(self) -> Optional[Path]:
        return await asyncio.to_thread(self.capture_chunk)

    def record_for(self, seconds: float) -> list[Path]:
        """Blocking helper for tests and the self-test: record N seconds of chunks."""
        out: list[Path] = []
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self._stopped:
            chunk = self.capture_chunk()
            if chunk is not None:
                out.append(chunk)
        return out
