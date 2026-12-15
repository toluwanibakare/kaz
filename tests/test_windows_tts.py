"""KAZ's voice on Windows: in-process Piper rendering with subprocess fallback, and sounddevice playback that
interrupt() can stop. sounddevice and Piper are faked; the live check is in docs/WINDOWS_PORT.md."""
import asyncio
import sys
import types
import wave

import numpy as np
import pytest

from app.audio import tts as T


def _wav(path, seconds=0.5, rate=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.zeros(int(seconds * rate), "<i2").tobytes())


class FakeStream:
    """Pulls blocks through the callback on a thread, like PortAudio, until CallbackStop or abort()."""

    def __init__(self, samplerate, channels, dtype, callback, finished_callback):
        import threading
        self.cb, self.done, self.aborted, self.closed = callback, finished_callback, False, False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        import time
        while not self.aborted:
            out = np.zeros((1600, 1), "int16")
            try:
                self.cb(out, 1600, None, None)
            except FakeSD.CallbackStop:
                break
            time.sleep(0.01)
        self.done()

    def start(self):
        self.thread.start()

    def abort(self):
        self.aborted = True

    def close(self):
        self.closed = True


class FakeSD:
    class CallbackStop(Exception):
        pass
    OutputStream = FakeStream


@pytest.fixture
def fake_sd(monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", FakeSD)


def test_playback_runs_to_the_end(tmp_path, fake_sd):
    from app.audio.playback_windows import WavPlayback
    _wav(tmp_path / "a.wav", seconds=0.5)

    async def main():
        p = WavPlayback(str(tmp_path / "a.wav"))
        assert p.returncode is None
        return await asyncio.wait_for(p.wait(), 5), p
    code, p = asyncio.run(main())
    assert code == 0 and p._stream.closed and not p._stream.aborted


def test_terminate_stops_playback_early(tmp_path, fake_sd):
    from app.audio.playback_windows import WavPlayback
    _wav(tmp_path / "long.wav", seconds=30)

    async def main():
        p = WavPlayback(str(tmp_path / "long.wav"))
        await asyncio.sleep(0.05)
        p.terminate()
        await asyncio.wait_for(p.wait(), 2)
        return p
    p = asyncio.run(main())
    assert p._stream.aborted and p.returncode == 0 and p._pos < 30 * 16000


def test_render_keeps_the_voice_loaded_on_windows(tmp_path, monkeypatch):
    loads = []

    class Voice:
        @staticmethod
        def load(path):
            loads.append(path)
            return Voice()

        def synthesize_wav(self, text, w):
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(22050)
            w.writeframes(b"\x01\x00" * 100)
    monkeypatch.setitem(sys.modules, "piper_tts", types.SimpleNamespace(PiperVoice=Voice))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(T, "_voices", {})

    async def no_subprocess(*a, **k):
        raise AssertionError("the piper command must not run when in-process rendering works")
    monkeypatch.setattr(T.asyncio, "create_subprocess_exec", no_subprocess)
    for n in range(2):
        assert asyncio.run(T._render(["piper"], tmp_path / "v.onnx", "hi", str(tmp_path / f"{n}.wav")))
    assert loads == [str(tmp_path / "v.onnx")]   # loaded once, reused


def test_render_falls_back_to_the_piper_command(tmp_path, monkeypatch):
    class Broken:
        @staticmethod
        def load(path):
            raise RuntimeError("bad model")
    monkeypatch.setitem(sys.modules, "piper_tts", types.SimpleNamespace(PiperVoice=Broken))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(T, "_voices", {})
    out = tmp_path / "o.wav"
    ran = []

    class Proc:
        returncode = 0

        async def communicate(self, input):
            out.write_bytes(b"RIFF")

    async def fake_exec(*cmd, **k):
        ran.append(cmd)
        return Proc()
    monkeypatch.setattr(T.asyncio, "create_subprocess_exec", fake_exec)
    assert asyncio.run(T._render(["piper"], tmp_path / "v.onnx", "hi", str(out)))
    assert ran and ran[0][0] == "piper"
