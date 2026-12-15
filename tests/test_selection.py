import pytest
from types import SimpleNamespace
from app import main as kmain

class FakeRouter:
    def __init__(self): self.calls = []
    async def generate_fast(self, prompt, system=None, max_tokens=0, **k):
        self.calls.append((prompt, system))
        return SimpleNamespace(text="It means the file was not found.", tool_calls=[])

def make_ctx(router=None):
    return SimpleNamespace(router=router or FakeRouter(), overlay=SimpleNamespace(update=lambda *a, **k: None), tts=None)

@pytest.fixture
def replies(monkeypatch):
    out = []
    monkeypatch.setattr("app.ui.bridge.send", lambda e: out.append(e) or True)
    monkeypatch.setattr(kmain, "_selection_task", None)
    return out

@pytest.mark.asyncio
@pytest.mark.parametrize("mode,expect", [("explain", "Explain this text"), ("summarize", "Summarize"), ("ask", "why did this fail")])
async def test_modes_build_the_right_prompt(replies, mode, expect):
    ctx = make_ctx()
    assert await kmain._handle_selection(ctx, {"mode": mode, "text": "FileNotFoundError: x.txt", "question": "why did this fail"}) == "ok"
    await kmain._selection_task
    prompt, system = ctx.router.calls[0]
    assert expect in prompt and "FileNotFoundError" in prompt and "plain text" in system
    assert {"type": "reply", "text": "It means the file was not found."} in replies

@pytest.mark.asyncio
async def test_empty_selection_is_rejected(replies):
    assert await kmain._handle_selection(make_ctx(), {"mode": "explain", "text": "   "}) == "empty"

@pytest.mark.asyncio
async def test_search_mode_uses_the_web(replies, monkeypatch):
    seen = {}
    async def fake_search(args):
        seen["q"] = args.query; seen["open"] = args.open_browser
        return {"ok": True, "result": "Here is what I found."}
    monkeypatch.setattr("app.tools.browser.search_web", fake_search)
    await kmain._handle_selection(make_ctx(), {"mode": "search", "text": "  quantum   entanglement \n basics "})
    await kmain._selection_task
    assert seen == {"q": "quantum entanglement basics", "open": True}
    assert {"type": "reply", "text": "Here is what I found."} in replies

@pytest.mark.asyncio
async def test_grab_selection_prefers_primary(monkeypatch):
    import subprocess
    monkeypatch.setattr(kmain.sys, "platform", "linux")  # this exercises the wl-paste path, not the Windows branch
    monkeypatch.setattr(kmain.shutil, "which", lambda b: "/usr/bin/" + b)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: SimpleNamespace(stdout="  highlighted words \n" if "-p" in cmd else ""))
    assert await kmain._grab_selection() == "highlighted words"
