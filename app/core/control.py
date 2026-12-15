"""Control socket between the hotkey command (`kaz-ai toggle`) and the long-lived daemon.

Protocol: one line in ("toggle" | "status" | "quit"), one line out. Unix socket (owner-only) on
Linux, named pipe on Windows (see app/core/ipc.py).
"""
from __future__ import annotations
import asyncio
import os
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Awaitable, Callable

from app.core.ipc import IS_WINDOWS, ipc_path, open_pipe
from app.core.launch import kaz_command

SOCK_PATH = ipc_path("kaz-ai")
PROJECT_ROOT = Path(__file__).resolve().parents[2]

def _pipe_request(cmd: str, timeout: float) -> str | None:
    """Named-pipe client. Pipe reads have no timeout, so the exchange runs in a thread that is
    abandoned after `timeout`."""
    reply: list[str] = []

    def run():
        try:
            with open_pipe(SOCK_PATH, "r+b", timeout) as f:
                f.write((cmd + "\n").encode())
                reply.append(f.read(256).decode().strip())
        except OSError:
            pass  # no daemon listening

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    return reply[0] if reply else None

def send_command(cmd: str, timeout: float = 2.0) -> str | None:
    """Send a command to the daemon. Returns its reply, or None if no daemon is listening."""
    if IS_WINDOWS:
        return _pipe_request(cmd, timeout)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(SOCK_PATH)
            s.sendall((cmd + "\n").encode())
            return s.recv(256).decode().strip()
    except OSError:
        return None

def daemon_running() -> bool:
    return send_command("status", timeout=0.5) is not None

def spawn_daemon() -> None:
    subprocess.Popen(
        kaz_command("start", "--daemon"),
        cwd=str(PROJECT_ROOT), start_new_session=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

async def wait_for_daemon(timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if daemon_running():
            return True
        await asyncio.sleep(0.3)
    return False

async def serve(handler: Callable[[str], Awaitable[str]]):
    """Start the control server. `handler(cmd)` returns the reply line."""
    async def on_conn(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            line = (await asyncio.wait_for(reader.readline(), 2.0)).decode().strip()
            reply = await handler(line)
            writer.write((reply + "\n").encode())
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    if IS_WINDOWS:
        # The default Windows loop (Proactor) serves named pipes; same stream handler as the unix socket.
        loop = asyncio.get_running_loop()
        [server] = await loop.start_serving_pipe(
            lambda: asyncio.StreamReaderProtocol(asyncio.StreamReader(), on_conn), SOCK_PATH)
        return server

    try:
        os.unlink(SOCK_PATH)
    except FileNotFoundError:
        pass
    server = await asyncio.start_unix_server(on_conn, path=SOCK_PATH)
    os.chmod(SOCK_PATH, 0o600)
    return server
