"""A voice session runs as a background task: a failure must reach the HUD and the log, not vanish."""
import asyncio
import types
from unittest import mock

import app.main as m


def test_voice_session_failure_is_shown_and_cleaned_up():
    calls = []
    overlay = types.SimpleNamespace(show=lambda *a: calls.append(("show",) + a),
                                    update=lambda *a: calls.append(("update",) + a),
                                    hide=lambda: calls.append(("hide",)))

    async def noop(*a, **k):
        return None

    async def boom(*a, **k):
        raise RuntimeError("sounddevice not found")
    tts = types.SimpleNamespace(interrupt=lambda: None, speak=noop)
    ctx = types.SimpleNamespace(reg=None, overlay=overlay, tts=tts, router=None, stt=types.SimpleNamespace(warm=noop))
    with mock.patch("app.audio.microphone.Microphone.record_with_vad", boom), \
         mock.patch("app.audio.ducking.duck_spotify", noop), mock.patch("app.audio.ducking.restore_spotify", noop), \
         mock.patch("app.audio.sounds.play_sound", noop), mock.patch("asyncio.sleep", noop):
        asyncio.run(m.run_voice_session(ctx))   # must not raise
    assert ("update", "Error", "Something went wrong with listening: sounddevice not found") in calls
    assert calls[-1] == ("hide",)
