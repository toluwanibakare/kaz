"""Windows computer-audio capture (WASAPI loopback) and the meeting recorder process, via PyAudioWPatch.

The Windows counterpart of the PulseAudio monitor + ffmpeg paths in app/copilot/capture.py and
app/tools/meeting.py. ffmpeg is not assumed on Windows, so audio is downmixed to 16 kHz mono with numpy
and written as plain WAV. WASAPI loopback delivers no frames while nothing is playing, so silence is
padded with zeros; the microphone is the clock when both are recorded.

Meeting recorder: `python -m app.audio.loopback_windows record <folder>` runs detached, so a daemon
restart does not cut the recording. It writes meeting-000.wav, meeting-001.wav, ... (10 minutes each,
under Groq's upload limit) and stops when a file named "stop" appears in the folder.
"""
from __future__ import annotations
import ctypes
import sys
import time
import wave
from collections import deque
from pathlib import Path

import numpy as np

RATE = 16000
PART_SECONDS = 600      # 16 kHz 16-bit mono: about 19 MB per part
MIC_BOOST = 2.5         # same lift as the Linux recorder, so your voice is as loud as the call
_pa_instance = None


def _pa():
    global _pa_instance
    if _pa_instance is None:
        import pyaudiowpatch
        _pa_instance = pyaudiowpatch.PyAudio()
    return _pa_instance


def loopback_device() -> dict | None:
    """Loopback of the default output device (what the speakers play), or None."""
    try:
        return _pa().get_default_wasapi_loopback()
    except Exception:
        return None


def mic_device() -> dict | None:
    try:
        return _pa().get_default_input_device_info()
    except Exception:
        return None


def to_16k_mono(raw: bytes, rate: int, channels: int) -> np.ndarray:
    """int16 interleaved bytes to float32 mono at 16 kHz. Integer ratios average blocks (a cheap low-pass)."""
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    x = x[: len(x) - len(x) % channels].reshape(-1, channels).mean(axis=1)
    if rate == RATE or not len(x):
        return x
    if rate % RATE == 0:
        f = rate // RATE
        return x[: len(x) - len(x) % f].reshape(-1, f).mean(axis=1)
    n = int(len(x) * RATE / rate)
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def to_pcm(x: np.ndarray) -> bytes:
    return (np.clip(x, -0.95, 0.95) * 32767).astype("<i2").tobytes()


def open_wav(path: Path) -> wave.Wave_write:
    w = wave.open(str(path), "wb")
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(RATE)
    return w   # writeframes patches the header each call, so a killed recorder still leaves a valid file


class _Input:
    """A callback stream that buffers raw frames until drained."""

    def __init__(self, dev: dict, channels: int):
        import pyaudiowpatch
        self.rate, self.channels, self._buf = int(dev["defaultSampleRate"]), channels, deque()
        self.stream = _pa().open(format=pyaudiowpatch.paInt16, channels=channels, rate=self.rate, input=True,
                                 input_device_index=dev["index"], frames_per_buffer=self.rate // 10,
                                 stream_callback=lambda data, *_: (self._buf.append(data), (None, pyaudiowpatch.paContinue))[1])

    def drain(self) -> np.ndarray:
        chunks = [self._buf.popleft() for _ in range(len(self._buf))]   # the callback thread keeps appending
        return to_16k_mono(b"".join(chunks), self.rate, self.channels)

    def close(self) -> None:
        self.stream.stop_stream()
        self.stream.close()


def _loopback_input() -> _Input | None:
    dev = loopback_device()
    return _Input(dev, max(1, int(dev["maxInputChannels"]))) if dev else None


def record_loopback(seconds: float, path: Path) -> Path | None:
    """Record N seconds of computer audio to a 16 kHz mono WAV (silence when nothing plays)."""
    try:
        src = _loopback_input()
    except Exception:
        return None
    if not src:
        return None
    time.sleep(seconds)
    audio = src.drain()
    src.close()
    want = int(seconds * RATE)
    audio = np.pad(audio[:want], (0, max(0, want - len(audio))))
    with open_wav(path) as w:
        w.writeframes(to_pcm(audio))
    return path


def mix(mic: np.ndarray, loop: np.ndarray, carry: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Mic is the clock: loopback is padded with silence or held back to its length. Returns (mixed, carry),
    where carry is loopback left over for the next block, capped at one second so drift cannot grow."""
    loop = np.concatenate([carry, loop])
    n = len(mic)
    head = np.pad(loop[:n], (0, max(0, n - len(loop))))
    return mic * MIC_BOOST + head, loop[n:][-RATE:]


def record_meeting(folder: Path, tick: float = 0.5) -> None:
    """The detached recorder loop. Mic plus loopback when both exist, else whichever one does."""
    try:
        mic_dev = mic_device()
        mic = _Input(mic_dev, 1) if mic_dev else None
    except Exception as e:
        print(f"mic unavailable: {e}", flush=True)
        mic = None
    try:
        loop = _loopback_input()
    except Exception as e:
        print(f"loopback unavailable: {e}", flush=True)
        loop = None
    if not mic and not loop:
        print("no audio input found", flush=True)
        return
    part, written, carry = 0, 0, np.zeros(0, np.float32)
    out = open_wav(folder / f"meeting-{part:03d}.wav")
    try:
        while not (folder / "stop").exists():
            time.sleep(tick)
            if mic:
                block, carry = mix(mic.drain(), loop.drain() if loop else np.zeros(0, np.float32), carry)
            else:
                block = loop.drain()
                block = np.pad(block, (0, max(0, int(tick * RATE) - len(block))))  # keep time during silence
            out.writeframes(to_pcm(block))
            written += len(block)
            if written >= PART_SECONDS * RATE:
                out.close()
                part, written = part + 1, 0
                out = open_wav(folder / f"meeting-{part:03d}.wav")
    finally:
        out.close()
        for src in (mic, loop):
            if src:
                src.close()
        (folder / "done").touch()


def pid_alive(pid: int) -> bool:
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
    k32.CloseHandle(h)
    return bool(ok) and code.value == 259          # STILL_ACTIVE


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "record":
    record_meeting(Path(sys.argv[2]))
