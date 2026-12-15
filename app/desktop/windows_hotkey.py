"""Windows global hotkey via Win32 RegisterHotKey.

Registers a system-wide hotkey (default: Win+Space) and invokes a callback
when pressed. Runs a dedicated message loop in a background thread so it
doesn't block the asyncio event loop.

Mirrors the Linux HotkeyManager pattern: on Windows the hotkey fires
`kaz-ai toggle` through a callback rather than through GNOME settings.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import threading
from typing import Callable, Optional

logger = logging.getLogger("kaz-ai.hotkey")

# Windows message and modifier constants
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HWND_MESSAGE = ctypes.c_void_p(-3)

MOD_WIN = 0x0008
MOD_SHIFT = 0x0004
MOD_CONTROL = 0x0002
MOD_ALT = 0x0001

VK_SPACE = 0x20

# Window procedure type: HWND, UINT, WPARAM, LPARAM -> LRESULT.
# WINFUNCTYPE exists only on Windows; fall back to CFUNCTYPE so importing this module on Linux (cross-platform
# tooling/test discovery) does not raise. All real use is still gated to sys.platform == "win32".
_WINFUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
_WNDPROC = _WINFUNCTYPE(
    ctypes.c_ssize_t,
    ctypes.wintypes.HWND,
    ctypes.wintypes.UINT,
    ctypes.wintypes.WPARAM,
    ctypes.wintypes.LPARAM,
)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.UINT),
        ("style", ctypes.wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.wintypes.HINSTANCE),
        ("hIcon", ctypes.wintypes.HICON),
        ("hCursor", ctypes.wintypes.HANDLE),
        ("hbrBackground", ctypes.wintypes.HBRUSH),
        ("lpszMenuName", ctypes.wintypes.LPCWSTR),
        ("lpszClassName", ctypes.wintypes.LPCWSTR),
        ("hIconSm", ctypes.wintypes.HICON),
    ]


def _configure_win32_types() -> None:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GetModuleHandleW.argtypes = [ctypes.wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = ctypes.wintypes.HMODULE
    user32.DefWindowProcW.argtypes = [
        ctypes.wintypes.HWND,
        ctypes.wintypes.UINT,
        ctypes.wintypes.WPARAM,
        ctypes.wintypes.LPARAM,
    ]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.CreateWindowExW.argtypes = [
        ctypes.wintypes.DWORD,
        ctypes.wintypes.LPCWSTR,
        ctypes.wintypes.LPCWSTR,
        ctypes.wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.wintypes.HWND,
        ctypes.wintypes.HMENU,
        ctypes.wintypes.HINSTANCE,
        ctypes.wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = ctypes.wintypes.HWND
    user32.PostMessageW.argtypes = [
        ctypes.wintypes.HWND,
        ctypes.wintypes.UINT,
        ctypes.wintypes.WPARAM,
        ctypes.wintypes.LPARAM,
    ]
    user32.PostMessageW.restype = ctypes.wintypes.BOOL
    user32.PostThreadMessageW.argtypes = [
        ctypes.wintypes.DWORD,
        ctypes.wintypes.UINT,
        ctypes.wintypes.WPARAM,
        ctypes.wintypes.LPARAM,
    ]
    user32.PostThreadMessageW.restype = ctypes.wintypes.BOOL


class WindowsHotkeyManager:
    """Global hotkey manager for Windows using Win32 RegisterHotKey."""

    def __init__(self, key: str = "Win+Space", hotkey_id: int = 0xBEEF):
        _configure_win32_types()
        self.key = key
        self.hotkey_id = hotkey_id
        self._callback: Optional[Callable[[], None]] = None
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._hwnd: Optional[ctypes.wintypes.HWND] = None
        self._wnd_proc_ref = None
        self._hinst = ctypes.windll.kernel32.GetModuleHandleW(None)

    # ------------------------------------------------------------------
    # Public API (mirrors app.desktop.hotkey.HotkeyManager)
    # ------------------------------------------------------------------

    def on_trigger(self, callback: Callable[[], None]) -> None:
        """Register the callback invoked when the hotkey is pressed."""
        self._callback = callback

    def start(self) -> bool:
        """Start the hotkey message loop in a background daemon thread."""
        if self._thread is not None and self._thread.is_alive():
            logger.warning("Hotkey listener already running")
            return True
        self._stop_event.clear()
        self._ready_event.clear()
        self._thread = threading.Thread(target=self._message_loop, daemon=True, name="kaz-hotkey")
        self._thread.start()
        return True

    def stop(self) -> None:
        """Stop the hotkey listener and clean up the window."""
        self._stop_event.set()
        if self._thread is not None:
            self._ready_event.wait(timeout=1.0)
        if self._hwnd is not None:
            ctypes.windll.user32.PostMessageW(self._hwnd, WM_QUIT, 0, 0)
        elif self._thread_id is not None:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _parse_key(self, key: str) -> tuple[int, int]:
        """Parse a string like 'Win+Space' into (modifiers, virtual_key)."""
        mods = 0
        vk = 0
        for part in key.lower().split("+"):
            part = part.strip()
            if part in ("win", "windows", "lwin", "rwin", "super", "meta"):
                mods |= MOD_WIN
            elif part == "shift":
                mods |= MOD_SHIFT
            elif part in ("ctrl", "control"):
                mods |= MOD_CONTROL
            elif part == "alt":
                mods |= MOD_ALT
            elif part == "space":
                vk = VK_SPACE
        return mods, vk

    def _make_wnd_proc(self):
        def _proc(hwnd, msg, wparam, lparam):
            if msg == WM_HOTKEY and wparam == self.hotkey_id:
                if self._callback is not None:
                    try:
                        self._callback()
                    except Exception:
                        logger.exception("Hotkey callback raised")
            return ctypes.windll.user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        return _WNDPROC(_proc)

    def _message_loop(self) -> None:
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        mods, vk = self._parse_key(self.key)
        registered_hotkey = False

        try:
            if self._stop_event.is_set():
                return
            # A bare key (no modifier) would hijack that key system-wide, e.g. every Space press.
            if not mods or not vk:
                logger.error("Refusing hotkey %r: needs a modifier and a supported key", self.key)
                return

            # Register a window class for our message-only window
            class_name = "KAZHotkeyWindow"
            self._wnd_proc_ref = self._make_wnd_proc()
            wc = _WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
            wc.lpfnWndProc = self._wnd_proc_ref
            wc.hInstance = self._hinst
            wc.lpszClassName = class_name

            if not ctypes.windll.user32.RegisterClassExW(ctypes.byref(wc)):
                err = ctypes.windll.kernel32.GetLastError()
                if err != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                    logger.error("Failed to register hotkey window class (err=%s)", err)
                    return

            # Create a message-only window (no UI, no taskbar entry)
            self._hwnd = ctypes.windll.user32.CreateWindowExW(
                0,
                class_name,
                "KAZ Hotkey",
                0,  # style
                0, 0, 0, 0,  # x, y, width, height
                HWND_MESSAGE,  # parent: message-only window
                None,  # menu
                self._hinst,
                None,  # lpParam
            )

            if not self._hwnd:
                logger.error("Failed to create hotkey message window")
                return

            # Register the global hotkey
            if not ctypes.windll.user32.RegisterHotKey(self._hwnd, self.hotkey_id, mods, vk):
                err = ctypes.windll.kernel32.GetLastError()
                hint = " (already taken by Windows or another app; set KAZ_AI_HOTKEY)" if err == 1409 else ""
                logger.error(
                    "Failed to register hotkey %s (mods=0x%x, vk=0x%x, err=%s)%s", self.key, mods, vk, err, hint
                )
                return

            registered_hotkey = True
            logger.info("Hotkey %s registered via Win32 RegisterHotKey", self.key)
        finally:
            self._ready_event.set()

        # Message loop - blocks until WM_QUIT is received
        msg = ctypes.wintypes.MSG()
        while not self._stop_event.is_set():
            result = ctypes.windll.user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if result == 0:  # WM_QUIT
                break
            if result == -1:  # error
                continue
            ctypes.windll.user32.TranslateMessage(ctypes.byref(msg))
            ctypes.windll.user32.DispatchMessageW(ctypes.byref(msg))

        # Cleanup
        if self._hwnd:
            if registered_hotkey:
                ctypes.windll.user32.UnregisterHotKey(self._hwnd, self.hotkey_id)
            ctypes.windll.user32.DestroyWindow(self._hwnd)
            self._hwnd = None

        logger.info("Hotkey listener stopped")