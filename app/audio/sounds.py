"""Sci-Fi Sound Effects Engine for KAZ AI."""
from __future__ import annotations
import asyncio
import wave
import struct
import math
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from app.core.config import DATA_DIR

SOUNDS_DIR = DATA_DIR / "sounds"

def _ensure_sounds_exist():
    SOUNDS_DIR.mkdir(parents=True, exist_ok=True)
    
    def _gen_tone(filename: str, freqs, duration: float = 0.15, volume: int = 12000):
        path = SOUNDS_DIR / filename
        if path.exists():
            return
        sample_rate = 44100
        with wave.open(str(path), "w") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(sample_rate)
            n_samples = int(sample_rate * duration)
            data = bytearray()
            for i in range(n_samples):
                t = i / sample_rate
                if isinstance(freqs, tuple):
                    f_start, f_end = freqs
                    freq = f_start + (f_end - f_start) * (t / duration)
                else:
                    freq = freqs
                val = math.sin(2 * math.pi * freq * t)
                # Envelope fade in/out
                env = math.sin(math.pi * (t / duration))
                val *= env
                sample = int(val * volume)
                data.extend(struct.pack("<h", max(-32767, min(32767, sample))))
            f.writeframes(data)

    # 1. Startup: rising dual tone (440Hz -> 880Hz)
    _gen_tone("startup.wav", (440, 880), duration=0.25, volume=14000)
    # 2. Listen: crisp high dual chime (1200Hz -> 1600Hz)
    _gen_tone("listen.wav", (1200, 1600), duration=0.10, volume=12000)
    # 3. Transcribing: subtle pulse (900Hz -> 1100Hz)
    _gen_tone("transcribing.wav", (900, 1100), duration=0.12, volume=10000)
    # 4. Complete: smooth confirmation glide (800Hz -> 1300Hz)
    _gen_tone("complete.wav", (800, 1300), duration=0.14, volume=12000)
    # 5. Alert: soft descending tone (500Hz -> 300Hz)
    _gen_tone("alert.wav", (500, 300), duration=0.18, volume=12000)

_ensure_sounds_exist()

def play_wav_windows(name: str) -> bool:
    """Play one of the generated effects with the stdlib winsound, without blocking (Windows has no paplay)."""
    import winsound
    path = SOUNDS_DIR / (name if name.endswith(".wav") else f"{name}.wav")
    if not path.exists():
        return False
    try:
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        return True
    except RuntimeError:
        return False

async def play_sound(name: str):
    """Play a sound effect non-blockingly."""
    # The Electron HUD plays its own synthesised effects when it's running.
    from app.ui.bridge import send_sound
    if send_sound(name.removesuffix(".wav")):
        return

    filename = f"{name}.wav" if not name.endswith(".wav") else name
    path = SOUNDS_DIR / filename
    if not path.exists():
        _ensure_sounds_exist()
    if not path.exists():
        return
    if sys.platform == "win32":
        play_wav_windows(filename)
        return

    player = shutil.which("paplay") or shutil.which("pw-play") or shutil.which("aplay")
    if not player:
        return

    try:
        proc = await asyncio.create_subprocess_exec(
            player, str(path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL
        )
        # Non-blocking wait for short audio effect
        await proc.wait()
    except Exception:
        pass
