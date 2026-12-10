"""Pair a phone: the QR encoder, the Tailscale checks (faked, never the real CLI), and the pairing page's endpoints."""
import asyncio
import hashlib
import itertools

import aiohttp
import pytest

from app.remote import qr, tailscale
from app.setup import server as setup_server
from app.setup.server import SetupServer

PORT = 8797


# ---- QR ----
def test_qr_matches_a_decoder_checked_code():
    """The fingerprint is of a code that a real decoder (zxing-cpp, outside this repo) read back as the same text;
    versions 1 to 10 were all checked that way when the encoder was written."""
    g = qr.matrix("https://kaz.example.ts.net/#t=abc123")
    bits = "".join("1" if c else "0" for row in g for c in row)
    assert len(g) == 29 and hashlib.sha256(bits.encode()).hexdigest() == \
        "9d4fd357bdbbf9e6ee7a34e0f78187022d520a2c5c34f988c913413a280e1dd1"
    finder = [[True] * 7, [True] + [False] * 5 + [True]] + [[True, False, True, True, True, False, True]] * 3
    assert [row[:7] for row in g[:5]] == finder and [row[-7:] for row in g[:5]] == finder


def test_qr_sizes_and_limits():
    link = "https://olamzyweb-2.tail38ca5e.ts.net/#t=" + "x" * 43
    assert len(qr.matrix(link)) == 37                    # version 5
    assert len(qr.matrix("y" * 213)) == 57               # version 10, the largest supported
    with pytest.raises(ValueError):
        qr.matrix("y" * 214)
    svg = qr.svg("hi")
    assert svg.startswith("<svg") and 'viewBox="0 0 29 29"' in svg and svg.isascii()


# ---- Tailscale (faked CLI) ----
def test_status_and_serving(monkeypatch):
    monkeypatch.setattr(tailscale, "exe", lambda: "tailscale.exe")
    replies = {}
    monkeypatch.setattr(tailscale, "_json", lambda *a: replies.get(a[:2], {}))
    replies[("status", "--json")] = {"BackendState": "Running", "Self": {"DNSName": "pc.tail1.ts.net."}}
    assert tailscale.status() == {"state": "running", "host": "pc.tail1.ts.net"}
    replies[("status", "--json")] = {"BackendState": "NeedsLogin", "Self": {"DNSName": ""}}
    assert tailscale.status()["state"] == "signin"
    replies[("status", "--json")] = {}
    assert tailscale.status()["state"] == "stopped"
    monkeypatch.setattr(tailscale, "exe", lambda: None)
    assert tailscale.status() == {"state": "missing", "host": None}

    monkeypatch.setattr(tailscale, "exe", lambda: "tailscale.exe")
    replies[("serve", "status")] = {"Web": {"pc.tail1.ts.net:443": {"Handlers": {"/": {"Proxy": "http://localhost:8765"}}}}}
    assert tailscale.serving(8765) and not tailscale.serving(9999)
    replies[("serve", "status")] = {"Web": {"pc.tail1.ts.net:8443": {"Handlers": {"/": {"Proxy": "http://localhost:8765"}}}}}
    assert not tailscale.serving(8765)                   # not on 443, so https://pc/ wouldn't reach it


class FakeProc:
    def __init__(self, lines, code=None):
        self.stdout, self.code, self.killed = iter(lines), code, False
    def poll(self): return self.code
    def kill(self): self.killed = True


@pytest.mark.parametrize("lines, serving_after, expected", [
    (["Serve started and running in the background.\n"], True, {"status": "ok"}),
    (["Serve is not enabled on your tailnet.\n", "To enable, visit:\n", "  https://login.tailscale.com/f/serve?node=n1\n"],
     False, {"status": "approve", "url": "https://login.tailscale.com/f/serve?node=n1"}),
    (["Access is denied.\n"], False, {"status": "elevated"}),
    (["something odd\n"], False, {"status": "failed", "detail": "something odd"}),
])
def test_enable_serve(monkeypatch, lines, serving_after, expected):
    monkeypatch.setattr(tailscale, "exe", lambda: "tailscale.exe")
    monkeypatch.setattr(tailscale.sys, "platform", "win32")
    proc = FakeProc(lines)
    monkeypatch.setattr(tailscale.subprocess, "Popen", lambda cmd, **kw: proc)
    checks = itertools.chain([False], itertools.repeat(serving_after))
    monkeypatch.setattr(tailscale, "serving", lambda port: next(checks))
    monkeypatch.setattr(tailscale, "_elevated", lambda args, port, wait: {"status": "elevated"})
    assert tailscale.enable_serve(8765, wait=1) == expected
    assert proc.killed                                   # the CLI can linger after applying; it is never left running


# ---- the pairing page ----
class FakeTailscale:
    def __init__(self, state="running", serve=True):
        self.state, self.serve, self.enabled = state, serve, 0
    def status(self): return {"state": self.state, "host": "pc.tail1.ts.net" if self.state == "running" else None}
    def serving(self, port): return self.serve
    def enable_serve(self, port):
        self.enabled += 1
        self.serve = True
        return {"status": "ok"}
    def open_app(self): return True


def run(tmp_path, ts, steps):
    async def main():
        s = SetupServer(store=None, checker=None, config_path=tmp_path / "c.yaml", done_flag=tmp_path / "done",
                        port=PORT, tailscale=ts)
        await s.start()
        out = []
        try:
            async with aiohttp.ClientSession() as c:
                for method, path, headers in steps:
                    hdr = {k: v for k, v in {"X-Setup-Token": s.token, **(headers or {})}.items() if v is not None}
                    r = await c.request(method, f"http://127.0.0.1:{PORT}{path}", json={} if method == "POST" else None, headers=hdr)
                    out.append((r.status, await r.json() if r.content_type == "application/json" else await r.text()))
        finally:
            await s.stop()
        return out
    return asyncio.run(main())


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(setup_server.remote_server, "get_token", lambda: "TOKEN123")
    monkeypatch.setattr(setup_server, "_daemon_running", lambda: True)


def test_phone_state_gives_the_link_only_once_serving(tmp_path, quiet):
    page, denied, ready = run(tmp_path, FakeTailscale(), [
        ("GET", "/pair", {"X-Setup-Token": None}), ("GET", "/api/phone", {"X-Setup-Token": None}), ("GET", "/api/phone", None)])
    assert page[0] == 200 and "Pair a phone" in page[1] and denied[0] == 403
    assert ready[1]["link"] == "https://pc.tail1.ts.net/#t=TOKEN123" and ready[1]["qr"].startswith("<svg")
    (off,) = run(tmp_path, FakeTailscale(serve=False), [("GET", "/api/phone", None)])
    (signin,) = run(tmp_path, FakeTailscale(state="signin", serve=True), [("GET", "/api/phone", None)])
    assert off[1]["link"] is None and "TOKEN123" not in str(off[1]) and not off[1]["serving"]
    assert signin[1]["tailscale"] == "signin" and signin[1]["link"] is None


def test_phone_actions_are_idempotent(tmp_path, quiet, monkeypatch):
    import app.core.control as control
    replies = iter(["123456", None])
    monkeypatch.setattr(control, "send_command", lambda cmd, **kw: next(replies) if cmd == "pair" else None)
    ts = FakeTailscale(serve=False)
    k1, k2, k3 = ({"Idempotency-Key": c * 32} for c in "abc")
    first, again, other_action, no_key, code, not_running, opened = run(tmp_path, ts, [
        ("POST", "/api/phone/serve", k1), ("POST", "/api/phone/serve", k1), ("POST", "/api/phone/code", k1),
        ("POST", "/api/phone/serve", None), ("POST", "/api/phone/code", k2), ("POST", "/api/phone/code", k3),
        ("POST", "/api/phone/tailscale", {"Idempotency-Key": "d" * 32})])
    assert first == again == (200, {"status": "ok"}) and ts.enabled == 1     # the replay never re-ran it
    assert other_action[0] == 422 and no_key[0] == 400
    assert code == (200, {"code": "123456", "expires_in": 300})
    assert not_running[0] == 409 and opened == (200, {"ok": True})
