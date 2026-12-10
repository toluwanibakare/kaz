"""WAV playback for KAZ's voice on Windows, where the Linux players (paplay, pw-play, aplay) do not exist.

Plays on its own sounddevice output stream, so the winsound chimes (app/audio/sounds.py) cannot cut a reply off.
Exposes the parts of asyncio.subprocess.Process that SpeechSynthesizer uses (returncode, terminate, wait), so
barge-in and interrupt() work unchanged.
"""
from __future__ import annotations
import asyncio
import wave

import numpy as np


class WavPlayback:
    def __init__(self, path: str):
        import sounddevice as sd
        with wave.open(path, "rb") as w:
            channels, rate = w.getnchannels(), w.getframerate()
            self._data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, channels)
        self.returncode: int | None = None
        self._pos = 0
        self._done = asyncio.Event()
        loop = asyncio.get_running_loop()
        self._stream = sd.OutputStream(samplerate=rate, channels=channels, dtype="int16", callback=self._fill,
                                       finished_callback=lambda: (loop.call_soon_threadsafe(self._done.set), None)[1])
        self._stream.start()

    def _fill(self, outdata, frames, _time, _status):
        import sounddevice as sd
        chunk = self._data[self._pos:self._pos + frames]
        outdata[:len(chunk)] = chunk
        outdata[len(chunk):] = 0
        self._pos += frames
        if len(chunk) < frames:
            raise sd.CallbackStop

    def terminate(self) -> None:
        if self.returncode is None:
            self._stream.abort()   # stops now; finished_callback still fires, so wait() returns

    async def wait(self) -> int:
        await self._done.wait()
        if self.returncode is None:
            self._stream.close()
            self.returncode = 0
        return self.returncode
