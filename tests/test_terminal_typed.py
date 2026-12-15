"""Typed text at the kaz-ai> prompt reaches process_user_command and the reply is printed exactly once."""
from __future__ import annotations

import app.main as main


async def _run(monkeypatch, capsys, handler):
    monkeypatch.setattr(main, "process_user_command", handler)
    await main._run_typed_in_terminal("what time is it", None, None, None, None)
    return capsys.readouterr().out


async def test_reply_printed_when_handler_only_speaks(monkeypatch, capsys):
    seen = {}

    async def handler(cmd, overlay, tts, reg, router):
        seen["cmd"] = cmd
        return "It is noon."

    out = await _run(monkeypatch, capsys, handler)
    assert seen["cmd"] == "what time is it"
    assert out.count("KAZ: It is noon.") == 1


async def test_reply_not_duplicated_when_handler_prints(monkeypatch, capsys):
    async def handler(cmd, overlay, tts, reg, router):
        print("KAZ: It is noon.")
        return "It is noon."

    out = await _run(monkeypatch, capsys, handler)
    assert out.count("KAZ: It is noon.") == 1


async def test_handler_error_is_reported_not_raised(monkeypatch, capsys):
    async def handler(cmd, overlay, tts, reg, router):
        raise RuntimeError("boom")

    out = await _run(monkeypatch, capsys, handler)
    assert "KAZ: Sorry, something went wrong: boom" in out
