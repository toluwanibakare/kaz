"""Windows hold-to-ask, selection grab, clipboard delegation and `kaz-ai stop`, with Win32 calls faked
(a real Ctrl+C inside the test console would interrupt pytest)."""
from __future__ import annotations

import asyncio
import ctypes
import sys
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows code paths")

RCTRL, LBUTTON = 0xA3, 0x01


async def _run_hold(states):
    """Feed one (rctrl, lbutton) pair per poll and count hold-to-ask triggers."""
    from app.desktop import key_hold

    fired = []
    feed = iter(states)
    current = {}

    def key_down(vk):
        return current.get(vk, False)

    async def on_release():
        fired.append(True)

    task = asyncio.create_task(key_hold._watch_windows(on_release, key_down=key_down, poll_s=0.001))
    for rctrl, lbutton in feed:
        current.update({RCTRL: rctrl, LBUTTON: lbutton})
        await asyncio.sleep(0.004)
    await asyncio.sleep(0.01)
    task.cancel()
    return len(fired)


async def test_hold_with_drag_fires_once(monkeypatch):
    from app.desktop import key_hold

    monkeypatch.setattr(key_hold, "MIN_HOLD_MS", 0.0)
    monkeypatch.setattr(key_hold, "held_long_enough", lambda a, b, min_ms=0.0: True)
    assert await _run_hold([(True, False), (True, True), (True, False), (False, False)]) == 1


async def test_hold_without_mouse_drag_never_fires(monkeypatch):
    from app.desktop import key_hold

    monkeypatch.setattr(key_hold, "held_long_enough", lambda a, b, min_ms=0.0: True)
    assert await _run_hold([(True, False), (True, False), (False, False)]) == 0


async def test_short_tap_never_fires(monkeypatch):
    from app.desktop import key_hold

    monkeypatch.setattr(key_hold, "held_long_enough", lambda a, b, min_ms=0.0: False)
    assert await _run_hold([(True, True), (False, False)]) == 0


class FakeUser32:
    def __init__(self, copies: str | None):
        self.seq, self.keys, self.copies = 1, [], copies
        self.clipboard = None

    def GetClipboardSequenceNumber(self):
        return self.seq

    def keybd_event(self, vk, scan, flags, extra):
        self.keys.append((vk, flags))
        if vk == 0x43 and flags == 2 and self.copies is not None:  # C released: the app copies its selection
            self.clipboard.text = self.copies
            self.seq += 1


@pytest.fixture
def fake_win(monkeypatch):
    from app.desktop import clipboard

    clip = SimpleNamespace(text="my old clipboard")
    monkeypatch.setattr(clipboard, "get_clipboard", lambda: clip.text)
    monkeypatch.setattr(clipboard, "set_clipboard", lambda t: setattr(clip, "text", t) or True)

    def install(copies):
        user32 = FakeUser32(copies)
        user32.clipboard = clip
        monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32))
        return user32

    return clipboard, clip, install


async def test_copy_selection_returns_copy_and_restores_clipboard(fake_win):
    clipboard, clip, install = fake_win
    user32 = install("highlighted text")
    assert await clipboard.copy_selection_windows() == "highlighted text"
    assert clip.text == "my old clipboard"
    assert user32.keys == [(0x11, 0), (0x43, 0), (0x43, 2), (0x11, 2)]  # Ctrl down, C down, C up, Ctrl up


async def test_copy_selection_with_nothing_selected_returns_empty_not_stale(fake_win):
    clipboard, clip, install = fake_win
    install(None)  # app copies nothing: sequence number never changes
    assert await clipboard.copy_selection_windows() == ""
    assert clip.text == "my old clipboard"


def test_clipboard_delegates_to_windows_adapter(monkeypatch):
    from app.desktop import clipboard

    store = {}
    adapter = SimpleNamespace(get_clipboard=lambda: store.get("t", ""), set_clipboard=lambda t: store.update(t=t) or True)
    monkeypatch.setattr(clipboard, "_windows", lambda: adapter)
    assert clipboard.set_clipboard("hello") is True
    assert clipboard.get_clipboard() == "hello"


@pytest.mark.parametrize("reply,expected", [("bye", "Stopped the KAZ daemon."), (None, "No KAZ daemon is running.")])
def test_stop_quits_daemon_over_pipe(monkeypatch, capsys, reply, expected):
    import app.main as main
    from app.core import control

    sent = []
    monkeypatch.setattr(control, "send_command", lambda cmd, timeout=2.0: sent.append(cmd) or reply)
    monkeypatch.setattr(sys, "argv", ["kaz-ai", "stop"])
    main._main_impl()
    assert sent == ["quit"]
    assert expected in capsys.readouterr().out
