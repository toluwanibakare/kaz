"""Windows tray: the menu follows KAZ's state and its clicks run the daemon's own commands. No real tray icon."""
import asyncio
import threading
from pathlib import Path

from app.desktop import tray_windows
from app.desktop.tray_windows import ICON, Tray, menu_items


def actions(items):
    return [a for _, a in items if a]


def test_menu_follows_state():
    awake = menu_items(asleep=False, hud_hidden=False)
    assert awake[0] == ("KAZ is ready", None)
    assert actions(awake) == ["toggle", "type", "hide-toggle", "shutdown", "pair", "settings", "logs", "quit"]
    assert ("Hide the HUD", "hide-toggle") in awake and ("Show the HUD", "hide-toggle") in menu_items(False, True)
    asleep = menu_items(asleep=True, hud_hidden=False)
    assert asleep[0] == ("KAZ is asleep", None) and actions(asleep) == ["wake", "pair", "settings", "logs", "quit"]
    assert ICON.exists() and ICON.stat().st_size > 1000


def test_clicks_run_daemon_commands_on_its_loop(monkeypatch, tmp_path):
    ran, popen, opened = [], [], []
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()

    async def run_command(cmd):
        ran.append((cmd, threading.current_thread() is t))
        return "ok"
    monkeypatch.setattr(tray_windows.subprocess, "Popen", lambda cmd, **kw: popen.append(cmd))
    monkeypatch.setattr(tray_windows.os, "startfile", lambda p: opened.append(Path(p)), raising=False)
    tray = Tray(loop, run_command, lambda: False, lambda: False, tmp_path / "logs")
    try:
        for action in ("toggle", "wake", "quit"):
            tray.do(action)
        tray.do("settings")
        tray.do("pair")
        tray.do("logs")
        asyncio.run_coroutine_threadsafe(asyncio.sleep(0.05), loop).result(2)
    finally:
        loop.call_soon_threadsafe(loop.stop)
        t.join(2)
    assert ran == [("toggle", True), ("wake", True), ("quit", True)]
    assert [c[-1] for c in popen] == ["setup", "pair"]
    assert opened == [tmp_path / "logs"] and (tmp_path / "logs").is_dir()
