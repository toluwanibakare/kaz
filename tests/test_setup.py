"""Setup window: keys in Credential Manager (faked), the local server's guards, key checks, idempotent saves."""
import asyncio

import aiohttp
import pytest

from app.setup import credentials
from app.setup import server as setup_server
from app.setup.server import SetupServer

PORT = 8796


class FakeStore:
    def __init__(self, **saved):
        self.saved = dict(saved)
    def read(self, name): return self.saved.get(name)
    def write(self, name, value): self.saved[name] = value
    def delete(self, name): return self.saved.pop(name, None) is not None


def test_load_into_env_fills_only_missing_names(monkeypatch):
    stored = {"GROQ_API_KEY": "gsk_from_store", "GEMINI_API_KEY": "gem_from_store"}
    monkeypatch.setattr(credentials, "IS_WINDOWS", True)
    monkeypatch.setattr(credentials, "read", stored.get)
    monkeypatch.delenv("KAZ_NO_CREDENTIALS")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_from_dotenv")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    credentials.load_into_env()
    import os
    assert os.environ["GROQ_API_KEY"] == "gsk_from_dotenv" and os.environ["GEMINI_API_KEY"] == "gem_from_store"
    assert credentials.hint("gsk_1234567890abcd") == "gsk_...abcd" and credentials.hint("short") == "set"


def test_needs_setup(monkeypatch, tmp_path):
    monkeypatch.setattr(setup_server, "DONE_FLAG", tmp_path / "setup_done")
    for n in credentials.NAMES:
        monkeypatch.delenv(n, raising=False)
    assert setup_server.needs_setup()
    monkeypatch.setenv("GROQ_API_KEY", "x")
    assert not setup_server.needs_setup()
    monkeypatch.delenv("GROQ_API_KEY")
    (tmp_path / "setup_done").touch()
    assert not setup_server.needs_setup()


@pytest.fixture
def harness(tmp_path, monkeypatch):
    for n in credentials.NAMES:
        monkeypatch.delenv(n, raising=False)
    calls = []
    verdicts = {"gsk_good_key_123456": "ok", "gsk_bad_key_1234567": "rejected", "gem_offline_123456": "unreachable",
                "sp_id_1234567890": "ok"}

    async def checker(name, value, extra=""):
        calls.append((name, value, extra))
        return verdicts.get(value, "ok")
    store = FakeStore(SPOTIFY_CLIENT_ID="sp_id_1234567890", OPENROUTER_API_KEY="sk-or-old-1234567")
    config = tmp_path / "config.yaml"
    config.write_text("# mine\nspeech:\n  tts:\n    voice: x\n", encoding="utf-8")
    return {"store": store, "calls": calls, "checker": checker, "config": config, "done": tmp_path / "setup_done"}


def run(h, steps):
    async def main():
        s = SetupServer(store=h["store"], checker=h["checker"], config_path=h["config"], done_flag=h["done"], port=PORT)
        await s.start()
        base = f"http://127.0.0.1:{PORT}"
        out = []
        try:
            async with aiohttp.ClientSession() as c:
                for method, path, body, headers in steps:
                    hdr = {"X-Setup-Token": s.token, **(headers or {})}
                    r = await c.request(method, base + path, json=body, headers={k: v for k, v in hdr.items() if v is not None})
                    out.append((r.status, await r.json(content_type=None) if r.content_type == "application/json" else await r.text()))
            out.append(s.finished.is_set())
        finally:
            await s.stop()
        return out
    return asyncio.run(main())


def test_guards_and_state_never_return_keys(harness):
    no_token, wrong_host, state = run(harness, [
        ("GET", "/api/state", None, {"X-Setup-Token": None}),
        ("GET", "/api/state", None, {"Host": "evil.example:8796"}),
        ("GET", "/api/state", None, None),
    ])[:3]
    assert no_token[0] == 403 and wrong_host[0] == 403 and state[0] == 200
    fields = {f["env"]: f for f in state[1]["fields"]}
    assert fields["OPENROUTER_API_KEY"]["saved"] and fields["OPENROUTER_API_KEY"]["hint"] == "sk-o...4567"
    assert "sk-or-old-1234567" not in str(state[1]) and not fields["GROQ_API_KEY"]["saved"]


def test_save_checks_keys_saves_name_and_is_idempotent(harness):
    body = {"name": "Olamide", "keys": {"GROQ_API_KEY": "gsk_good_key_123456", "GEMINI_API_KEY": "gem_offline_123456",
                                        "OPENROUTER_API_KEY": None, "SPOTIFY_CLIENT_SECRET": "sp_secret_123456"}}
    key = {"Idempotency-Key": "8f14e45f-ceea-467a-9b36-0123456789ab"}
    first, again, changed, missing, *_ = run(harness, [
        ("POST", "/api/save", body, key),
        ("POST", "/api/save", body, key),
        ("POST", "/api/save", {**body, "name": "Someone else"}, key),
        ("POST", "/api/save", body, None),
    ])
    assert first[0] == 200 and again == first and changed[0] == 422 and missing[0] == 400
    r = first[1]["results"]
    assert r["GROQ_API_KEY"] == {"status": "ok", "saved": True}
    assert r["GEMINI_API_KEY"] == {"status": "unreachable", "saved": True}       # couldn't check: saved, flagged
    assert r["OPENROUTER_API_KEY"] == {"status": "removed", "saved": False}
    assert r["SPOTIFY_CLIENT_SECRET"]["saved"] and "SPOTIFY_CLIENT_ID" not in r   # the saved id was only used to check
    s = harness["store"].saved
    assert s["GROQ_API_KEY"] == "gsk_good_key_123456" and "OPENROUTER_API_KEY" not in s
    assert ("SPOTIFY_CLIENT_ID", "sp_id_1234567890", "sp_secret_123456") in harness["calls"]
    assert len([c for c in harness["calls"] if c[0] == "GROQ_API_KEY"]) == 1      # the replay never re-ran anything
    text = harness["config"].read_text(encoding="utf-8")
    assert text.startswith("# mine\nspeech:\n  tts:\n    voice: x\n") and 'user_name: "Olamide"' in text
    assert first[1]["name_saved"] and harness["done"].exists()


def test_rejected_keys_are_not_saved_and_bad_input_is_refused(harness):
    rejected, spaces, unknown, done, finished = run(harness, [
        ("POST", "/api/save", {"keys": {"GROQ_API_KEY": "gsk_bad_key_1234567"}}, {"Idempotency-Key": "a" * 32}),
        ("POST", "/api/save", {"keys": {"GROQ_API_KEY": "gsk key with spaces"}}, {"Idempotency-Key": "b" * 32}),
        ("POST", "/api/save", {"keys": {"PATH": "x"}}, {"Idempotency-Key": "c" * 32}),
        ("POST", "/api/done", {}, None),
    ])
    assert rejected[1]["results"]["GROQ_API_KEY"] == {"status": "rejected", "saved": False}
    assert "GROQ_API_KEY" not in harness["store"].saved
    assert spaces[0] == 400 and "spaces" in spaces[1]["error"] and unknown[0] == 400
    assert done[0] == 200 and finished and harness["done"].exists()


@pytest.mark.parametrize("code, expected", [(200, "ok"), (401, "rejected"), (400, "rejected"), (500, "unreachable")])
def test_key_check_verdicts(monkeypatch, code, expected):
    from app.setup import checks
    seen = {}

    async def fake_status(method, url, **kw):
        seen.update(method=method, url=url, **kw)
        return code
    monkeypatch.setattr(checks, "_status", fake_status)
    assert asyncio.run(checks.check("GROQ_API_KEY", "gsk_x")) == expected
    assert seen["url"].startswith("https://api.groq.com/") and seen["headers"]["Authorization"] == "Bearer gsk_x"


def test_start_opens_setup_on_first_run(monkeypatch):
    """handle_start's first-run check runs before anything else; a local `import sys` later in the function once
    made `sys` unbound there and crashed every start."""
    import sys
    import app.main as main_mod
    launched = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(setup_server, "needs_setup", lambda: True)
    monkeypatch.setattr(main_mod.subprocess, "Popen", lambda cmd, **kw: launched.append(cmd))
    monkeypatch.setattr(main_mod, "setup_logging", lambda *a, **k: None)

    class Stop(Exception):
        pass

    def stop(*a, **k):
        raise Stop
    monkeypatch.setattr("app.tools.registry.get_registry", stop)   # the next step after the first-run check
    import argparse
    with pytest.raises(Stop):
        asyncio.run(main_mod.handle_start(argparse.Namespace(daemon=True)))
    assert launched and launched[0][-1] == "setup"
