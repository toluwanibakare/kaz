"""Windows computer-audio capture (app/audio/loopback_windows.py) and its use by the Interview Copilot
capture and the meeting recorder. Audio devices are faked; the live checks are in docs/WINDOWS_PORT.md."""
import asyncio
import json
import sys
import wave

import numpy as np
import pytest

from app.audio import loopback_windows as lw

# Device-dependent tests below exercise the Windows WASAPI/PyAudioWPatch paths and assume a Windows host.
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows WASAPI loopback host only")


def _pcm(x: np.ndarray) -> bytes:
    return (x * 32767).astype("<i2").tobytes()


def test_downmix_and_resample_integer_ratio():
    stereo = np.stack([np.full(4800, 0.5), np.full(4800, -0.1)], axis=1).ravel()
    out = lw.to_16k_mono(_pcm(stereo), 48000, 2)
    assert len(out) == 1600 and out.dtype == np.float32
    assert abs(out.mean() - 0.2) < 0.001


def test_resample_non_integer_ratio():
    assert len(lw.to_16k_mono(_pcm(np.zeros(44100)), 44100, 1)) == 16000


def test_mix_pads_silent_loopback_and_caps_drift():
    mic = np.full(800, 0.1, np.float32)
    mixed, carry = lw.mix(mic, np.zeros(0, np.float32), np.zeros(0, np.float32))
    assert len(mixed) == 800 and np.allclose(mixed, 0.1 * lw.MIC_BOOST) and len(carry) == 0
    _, carry = lw.mix(mic, np.ones(800 + 3 * lw.RATE, np.float32), np.zeros(0, np.float32))
    assert len(carry) == lw.RATE   # loopback running ahead is held to one second


class _FakeInput:
    def __init__(self, value):
        self.value, self.closed = value, False

    def drain(self):
        return np.full(800, self.value, np.float32)

    def close(self):
        self.closed = True


def test_recorder_writes_parts_and_stops_on_stop_file(tmp_path, monkeypatch):
    mic, loop = _FakeInput(0.1), _FakeInput(0.2)
    monkeypatch.setattr(lw, "mic_device", lambda: {"index": 0})
    monkeypatch.setattr(lw, "_Input", lambda dev, ch: mic)
    monkeypatch.setattr(lw, "_loopback_input", lambda: loop)
    monkeypatch.setattr(lw, "PART_SECONDS", 0.1)   # 1600 samples, so every two blocks start a new part
    ticks = []
    monkeypatch.setattr(lw.time, "sleep", lambda s: ticks.append(s) or (len(ticks) == 5 and (tmp_path / "stop").touch()))
    lw.record_meeting(tmp_path)
    parts = sorted(tmp_path.glob("meeting-*.wav"))
    assert [p.name for p in parts] == ["meeting-000.wav", "meeting-001.wav", "meeting-002.wav"]
    with wave.open(str(parts[0])) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (16000, 1, 1600)
        x = np.frombuffer(w.readframes(1600), np.int16) / 32767
    assert abs(x[0] - (0.1 * lw.MIC_BOOST + 0.2)) < 0.001
    assert (tmp_path / "done").exists() and mic.closed and loop.closed


def test_recorder_with_no_inputs_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(lw, "mic_device", lambda: None)
    monkeypatch.setattr(lw, "_loopback_input", lambda: None)
    lw.record_meeting(tmp_path)
    assert list(tmp_path.iterdir()) == []


@windows_only
def test_copilot_capture_uses_loopback_on_windows(tmp_path, monkeypatch):
    from app.copilot import capture
    monkeypatch.setattr(capture, "IS_WINDOWS", True)
    monkeypatch.setattr(lw, "loopback_device", lambda: {"name": "Speakers [Loopback]"})
    calls = []

    def fake_record(seconds, path):
        calls.append(seconds)
        path.write_bytes(b"RIFF")
        return path
    monkeypatch.setattr(lw, "record_loopback", fake_record)
    assert capture.default_monitor() == "Speakers [Loopback]"
    assert capture.list_monitors()[0].is_default
    ok, msg = capture.check_capture_available()
    assert ok and "Speakers [Loopback]" in msg
    c = capture.MonitorCapture(chunk_seconds=3, workdir=str(tmp_path), max_kept=1)
    first, second = c.capture_chunk(), c.capture_chunk()
    assert calls == [3, 3] and second.exists() and not first.exists()   # pruned to max_kept
    monkeypatch.setattr(lw, "loopback_device", lambda: None)
    assert capture.check_capture_available()[0] is False


@pytest.fixture
def meeting_win(tmp_path, monkeypatch):
    from app.tools import meeting
    monkeypatch.setattr(meeting, "IS_WINDOWS", True)
    monkeypatch.setattr(meeting, "STATE_FILE", tmp_path / "meeting.json")
    monkeypatch.setattr(meeting, "MEETINGS_ROOT", tmp_path / "meetings")
    return meeting


def test_meeting_active_follows_pid_and_done_marker(tmp_path, meeting_win, monkeypatch):
    folder = tmp_path / "m"
    folder.mkdir()
    meeting_win.STATE_FILE.write_text(json.dumps({"pid": 42, "folder": str(folder), "started": 0}))
    monkeypatch.setattr(lw, "pid_alive", lambda pid: pid == 42)
    assert meeting_win._active()["pid"] == 42
    (folder / "done").touch()
    assert meeting_win._active() is None


def test_meeting_stop_signals_recorder_and_needs_audio(tmp_path, meeting_win, monkeypatch):
    folder = tmp_path / "m"
    folder.mkdir()
    meeting_win.STATE_FILE.write_text(json.dumps({"pid": 42, "folder": str(folder), "started": 0}))
    monkeypatch.setattr(lw, "pid_alive", lambda pid: not (folder / "stop").exists())
    ok, msg = asyncio.run(meeting_win._stop())
    assert (folder / "stop").exists() and not meeting_win.STATE_FILE.exists()
    assert not ok and "empty" in msg


@windows_only
def test_meeting_start_refuses_without_devices(meeting_win, monkeypatch):
    monkeypatch.setattr(lw, "mic_device", lambda: None)
    monkeypatch.setattr(lw, "loopback_device", lambda: None)
    ok, msg = asyncio.run(meeting_win._start())
    assert not ok and "microphone or speakers" in msg and not meeting_win.STATE_FILE.exists()
