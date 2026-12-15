"""How KAZ starts another copy of itself: the daemon, the setup and pairing windows, and helper modules.

From source that is `python -m app.main ...` or `python -m <module>`. In the Windows build (PyInstaller, where
`sys.frozen` is set) there is no `-m`: everything goes through KAZ.exe, the windowed program, so no console window
flashes up; helper modules run as `KAZ.exe --module <module> ...` (dispatched in app.main.main).
"""
from __future__ import annotations
import ntpath
import sys

FROZEN = bool(getattr(sys, "frozen", False))


def _exe() -> str:
    # The frozen build is Windows-only and its paths use backslashes, so use ntpath even when this module is
    # imported on a Linux host (cross-platform test runs). Path() would treat "C:\\..." as one filename there.
    return ntpath.join(ntpath.dirname(sys.executable), "KAZ.exe") if FROZEN else sys.executable


def kaz_command(*args: str) -> list[str]:
    """A command that runs `kaz-ai <args>`."""
    return [_exe(), *args] if FROZEN else [sys.executable, "-m", "app.main", *args]


def module_command(module: str, *args: str) -> list[str]:
    """A command that runs `python -m <module> <args>`."""
    return [_exe(), "--module", module, *args] if FROZEN else [sys.executable, "-m", module, *args]
