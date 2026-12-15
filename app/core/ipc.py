"""Where KAZ's local IPC endpoints live: unix sockets on Linux/macOS, named pipes on Windows.

Names must match ui/main.js. Windows has no AF_UNIX in Python's socket module, and named pipes
are the native equivalent. Their default security descriptor gives write access only to the
creating user, SYSTEM and administrators (everyone else is read-only), so other accounts cannot
send commands.
"""
from __future__ import annotations
import os
import sys
import time

IS_WINDOWS = sys.platform == "win32"

def ipc_path(name: str) -> str:
    if IS_WINDOWS:
        return "\\\\.\\pipe\\" + name
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), name + ".sock")

def ipc_exists(path: str) -> bool:
    """Whether a server is listening. os.path.exists() is always False for a named pipe, and opening
    one would take a server instance, so on Windows look the name up in the pipe namespace."""
    if IS_WINDOWS:
        prefix = "\\\\.\\pipe\\"
        return path.startswith(prefix) and path[len(prefix):] in os.listdir(prefix)
    return os.path.exists(path)

def open_pipe(path: str, mode: str, timeout: float):
    """Open a named pipe client end. Unlike a unix socket there is no connect backlog: the server
    keeps only a few instances waiting, so a burst of clients finds it busy (open() raises a plain
    OSError). Retry briefly; a missing server (FileNotFoundError) fails at once."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return open(path, mode, buffering=0)
        except FileNotFoundError:
            raise
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.002)
