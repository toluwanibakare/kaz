"""Tests for the Win32 global hotkey: key parsing, the bare-key guard, and the loop hand-off in main."""
from __future__ import annotations

import asyncio
import sys
import threading

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Win32 hotkey listener")


@pytest.mark.parametrize("key", ["Super+Space", "Win+Space", "meta+space"])
def test_parse_key_maps_super_and_win_to_win_modifier(key):
    from app.desktop.windows_hotkey import MOD_WIN, VK_SPACE, WindowsHotkeyManager

    assert WindowsHotkeyManager(key=key)._parse_key(key) == (MOD_WIN, VK_SPACE)


def test_config_maps_reserved_win_space_to_win_alt_space(monkeypatch):
    from app.core.config import Config

    monkeypatch.delenv("KAZ_AI_HOTKEY", raising=False)
    monkeypatch.delenv("TMB_AI_HOTKEY", raising=False)
    assert Config({"hotkey": {"key": "Super+Space"}}).hotkey == "Win+Alt+Space"
    assert Config({"hotkey": {"key": "Ctrl+Alt+Space"}}).hotkey == "Ctrl+Alt+Space"


def test_bare_key_is_refused_and_never_registered():
    from app.desktop.windows_hotkey import WindowsHotkeyManager

    hm = WindowsHotkeyManager(key="Space")
    hm.start()
    hm._thread.join(timeout=2.0)
    assert not hm._thread.is_alive()
    assert hm._hwnd is None


async def test_trigger_from_hotkey_thread_runs_toggle_on_main_loop(monkeypatch):
    import app.main as main

    called = asyncio.Event()
    seen = {}

    async def fake_toggle(ctx):
        seen["ctx"] = ctx
        called.set()
        return "started"

    class FakeHotkey:
        def on_trigger(self, cb):
            self.cb = cb

        def start(self):
            self.started = True

    monkeypatch.setattr(main, "_toggle_session", fake_toggle)
    hm = FakeHotkey()
    main._start_windows_hotkey(hm, "ctx")
    assert hm.started

    t = threading.Thread(target=hm.cb)  # Win32 callbacks arrive on the listener thread
    t.start()
    t.join()
    await asyncio.wait_for(called.wait(), timeout=2.0)
    assert seen["ctx"] == "ctx"
