"""Tailscale, as the phone remote needs it: installed and signed in, and `tailscale serve` putting the phone server
(localhost only) on the private tailnet over HTTPS.

`tailscale serve --bg` can keep running after it has applied the setting, so enable_serve() watches
`tailscale serve status` (the source of truth) instead of waiting for the command to exit.
"""
from __future__ import annotations
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

from app.core.logging import get_logger

log = get_logger("kaz-ai.tailscale")
APPROVE_URL = re.compile(r"https://login\.tailscale\.com/[\w./?=&%-]+")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def exe() -> str | None:
    found = shutil.which("tailscale")
    if found or sys.platform != "win32":
        return found
    path = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe")
    return path if os.path.exists(path) else None


def _json(*args) -> dict:
    try:
        out = subprocess.run([exe(), *args], capture_output=True, text=True, timeout=6, creationflags=_NO_WINDOW).stdout
        return json.loads(out or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}


def status() -> dict:
    """{"state": missing | stopped | signin | running, "host": this PC's tailnet name when running}."""
    if not exe():
        return {"state": "missing", "host": None}
    st = _json("status", "--json")
    host = ((st.get("Self") or {}).get("DNSName") or "").rstrip(".") or None
    if st.get("BackendState") == "Running" and host:
        return {"state": "running", "host": host}
    return {"state": "signin" if st.get("BackendState") in ("NeedsLogin", "NeedsMachineAuth") else "stopped", "host": None}


def serving(port: int) -> bool:
    """True when https://<this PC>/ on the tailnet proxies to the phone server."""
    web = _json("serve", "status", "--json").get("Web") or {}
    targets = {f"http://localhost:{port}", f"http://127.0.0.1:{port}"}
    return any(site.endswith(":443") and h.get("Proxy") in targets
               for site, conf in web.items() for h in ((conf or {}).get("Handlers") or {}).values())


def enable_serve(port: int, wait: float = 20) -> dict:
    """Turn on `tailscale serve` for the phone server. Tries without admin first (enough on many PCs); asks for admin
    (the Windows UAC prompt) only if access was denied. Returns {"status": ok | approve | cancelled | failed}, with
    "url" for approve: the tailnet's admin page where HTTPS for Serve must be allowed first."""
    args = ["serve", "--bg", "--https=443", f"localhost:{port}"]
    try:
        p = subprocess.Popen([exe(), *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             creationflags=_NO_WINDOW)
    except OSError as e:
        return {"status": "failed", "detail": str(e)}
    out = _watch(p, port, wait)
    if serving(port):
        return {"status": "ok"}
    if m := APPROVE_URL.search(out):
        return {"status": "approve", "url": m.group(0)}
    if sys.platform == "win32" and re.search(r"access is denied|permission|administrator|elevat", out, re.I):
        return _elevated(args, port, wait)
    log.warning("tailscale serve failed: %s", out.strip()[-300:])
    return {"status": "failed", "detail": (out.strip().splitlines() or [""])[-1][:200]}


def _watch(p: subprocess.Popen, port: int, wait: float) -> str:
    """Output of p, read until serve is on, Tailscale asks for approval, p exits, or `wait` seconds pass."""
    lines: list[str] = []

    def read():
        for line in p.stdout:
            lines.append(line)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    end = time.monotonic() + wait
    while time.monotonic() < end and p.poll() is None and not APPROVE_URL.search("".join(lines)) and not serving(port):
        time.sleep(0.5)
    if p.poll() is None:
        p.kill()
    reader.join(2)
    return "".join(lines)


def _elevated(args: list[str], port: int, wait: float) -> dict:
    import pywintypes
    import win32api
    import win32con
    import win32event
    from win32com.shell import shell, shellcon
    try:
        info = shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS, lpVerb="runas", lpFile=exe(),
                                    lpParameters=subprocess.list2cmdline(args), nShow=win32con.SW_HIDE)
    except pywintypes.error as e:
        return {"status": "cancelled"} if e.winerror == 1223 else {"status": "failed", "detail": e.strerror}
    h = info["hProcess"]
    try:
        for _ in range(int(wait * 2)):
            if serving(port) or win32event.WaitForSingleObject(h, 500) == win32event.WAIT_OBJECT_0:
                break
        if win32event.WaitForSingleObject(h, 0) != win32event.WAIT_OBJECT_0:
            try:
                win32api.TerminateProcess(h, 0)
            except pywintypes.error:
                pass
    finally:
        win32api.CloseHandle(h)
    return {"status": "ok"} if serving(port) else {"status": "failed", "detail": "Tailscale didn't turn it on."}


def open_app() -> bool:
    """Open the Tailscale app (its window or tray menu is where you sign in or connect)."""
    ts = exe()
    app = os.path.join(os.path.dirname(ts), "tailscale-ipn.exe") if ts else ""
    if sys.platform != "win32" or not os.path.exists(app):
        return False
    os.startfile(app)
    return True
