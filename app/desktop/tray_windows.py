"""KAZ's icon in the Windows notification area (system tray), for the daemon.

It lives in the daemon, not the Electron HUD, because standby stops the HUD and the tray must stay to wake
KAZ up. Built on pywin32's Shell_NotifyIcon in its own thread with its own message loop; menu clicks are handed
to the daemon's event loop as the same commands the hotkeys and control pipe use. The menu is rebuilt on every
open, so its labels follow the current state (asleep or awake, HUD shown or hidden).
"""
from __future__ import annotations
import asyncio
import os
import subprocess
import threading
from pathlib import Path
from typing import Awaitable, Callable

from app.core.launch import kaz_command
from app.core.logging import get_logger

log = get_logger("kaz-ai.tray")
ICON = Path(__file__).parent / "assets" / "kaz.ico"
_CALLBACK = 0x0400 + 20   # WM_USER + 20: tray icon events


def menu_items(asleep: bool, hud_hidden: bool) -> list[tuple[str, str | None]]:
    """(label, action) top to bottom; action None is a greyed status line, ("", None) a separator."""
    if asleep:
        return [("KAZ is asleep", None), ("", None), ("Wake KAZ", "wake"), ("", None), ("Pair a phone...", "pair"),
                ("Settings...", "settings"), ("Open logs folder", "logs"), ("", None), ("Quit KAZ", "quit")]
    return [("KAZ is ready", None), ("", None), ("Talk to KAZ", "toggle"), ("Type to KAZ", "type"),
            ("Show the HUD" if hud_hidden else "Hide the HUD", "hide-toggle"), ("Put KAZ to sleep", "shutdown"),
            ("", None), ("Pair a phone...", "pair"), ("Settings...", "settings"), ("Open logs folder", "logs"),
            ("", None), ("Quit KAZ", "quit")]


class Tray:
    def __init__(self, loop: asyncio.AbstractEventLoop, run_command: Callable[[str], Awaitable[str]],
                 is_asleep: Callable[[], bool], is_hud_hidden: Callable[[], bool], logs_dir: Path):
        self.loop, self.run_command = loop, run_command
        self.is_asleep, self.is_hud_hidden, self.logs_dir = is_asleep, is_hud_hidden, logs_dir
        self.hwnd = None
        self._actions: dict[int, str] = {}
        self._thread = threading.Thread(target=self._run, name="kaz-tray", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        import win32con
        import win32gui
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
        self._thread.join(timeout=3)

    # ---- actions ----
    def do(self, action: str) -> None:
        if action in ("settings", "pair"):
            subprocess.Popen(kaz_command("setup" if action == "settings" else "pair"),
                             cwd=str(Path(__file__).resolve().parents[2]), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif action == "logs":
            self.logs_dir.mkdir(parents=True, exist_ok=True)
            os.startfile(self.logs_dir)
        else:
            fut = asyncio.run_coroutine_threadsafe(self.run_command(action), self.loop)
            fut.add_done_callback(lambda f: f.exception() and log.warning("tray %s: %s", action, f.exception()))

    # ---- win32 ----
    def _run(self) -> None:
        import win32api
        import win32con
        import win32gui
        try:
            taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")
            wc = win32gui.WNDCLASS()
            wc.hInstance = win32api.GetModuleHandle(None)
            wc.lpszClassName = "KAZTray"
            wc.lpfnWndProc = {win32con.WM_DESTROY: self._on_destroy, win32con.WM_COMMAND: self._on_command,
                              _CALLBACK: self._on_tray, taskbar_created: self._on_taskbar_created}
            try:
                win32gui.RegisterClass(wc)
            except win32gui.error:
                pass   # already registered by an earlier tray in this process
            self.hwnd = win32gui.CreateWindow("KAZTray", "KAZ", 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None)
            self._icon = win32gui.LoadImage(0, str(ICON), win32con.IMAGE_ICON, 0, 0,
                                            win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE)
            self._add()
            win32gui.PumpMessages()
        except Exception as e:
            log.warning("tray icon unavailable: %s", e)

    def _add(self) -> None:
        import win32gui
        flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
        win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, (self.hwnd, 0, flags, _CALLBACK, self._icon, "KAZ"))

    def _on_taskbar_created(self, hwnd, msg, wparam, lparam):
        self._add()   # Explorer restarted and lost every tray icon
        return 0

    def _on_destroy(self, hwnd, msg, wparam, lparam):
        import win32gui
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self.hwnd, 0))
        except Exception:
            pass
        win32gui.PostQuitMessage(0)
        return 0

    def _on_tray(self, hwnd, msg, wparam, lparam):
        import win32con
        if lparam == win32con.WM_LBUTTONDBLCLK:
            self.do("wake" if self.is_asleep() else "toggle")
        elif lparam in (win32con.WM_RBUTTONUP, win32con.WM_LBUTTONUP):
            self._show_menu()
        return 0

    def _show_menu(self) -> None:
        import win32con
        import win32gui
        menu = win32gui.CreatePopupMenu()
        self._actions = {}
        for i, (label, action) in enumerate(menu_items(self.is_asleep(), self.is_hud_hidden()), 1):
            if not label:
                win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            elif action is None:
                win32gui.AppendMenu(menu, win32con.MF_STRING | win32con.MF_GRAYED, i, label)
            else:
                win32gui.AppendMenu(menu, win32con.MF_STRING, i, label)
                self._actions[i] = action
        x, y = win32gui.GetCursorPos()
        win32gui.SetForegroundWindow(self.hwnd)   # without this the menu doesn't close when clicking elsewhere
        win32gui.TrackPopupMenu(menu, win32con.TPM_LEFTALIGN | win32con.TPM_BOTTOMALIGN | win32con.TPM_RIGHTBUTTON,
                                x, y, 0, self.hwnd, None)
        win32gui.PostMessage(self.hwnd, win32con.WM_NULL, 0, 0)
        win32gui.DestroyMenu(menu)

    def _on_command(self, hwnd, msg, wparam, lparam):
        import win32api
        action = self._actions.get(win32api.LOWORD(wparam))
        if action:
            try:
                self.do(action)
            except Exception as e:
                log.warning("tray %s: %s", action, e)
        return 0
