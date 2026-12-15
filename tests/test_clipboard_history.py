"""Clipboard history: storage, the phrase parser, the tool and the watcher. Never touches the real clipboard."""
import asyncio
import sys
import types

import pytest

from app.desktop import clipboard_watch
from app.memory.clipboard_history import MAX_CHARS, ClipboardHistory
from app.tools import clipboard as tools
from app.tools.clipboard import ClipboardHistoryArgs, clipboard_history_tool, parse_history_command


@pytest.fixture
def store(tmp_path):
    return ClipboardHistory(db_path=tmp_path / "kaz.db", max_items=5, max_days=7)


@pytest.fixture
def clip(monkeypatch):
    """Fake clipboard and paste key for the tool."""
    state = {"text": None, "pasted": 0}
    monkeypatch.setattr(tools, "set_clipboard", lambda t: state.update(text=t) or True)
    monkeypatch.setattr(tools, "paste_keystroke", lambda: state.update(pasted=state["pasted"] + 1) or True)
    monkeypatch.setattr(clipboard_watch, "paused", False)
    return state


# ---- storage ----
def test_newest_first_skips_blank_and_repeats(store):
    assert store.add("first")
    assert not store.add("   ")
    assert store.add("second")
    assert not store.add("second")        # repeat of the latest
    assert store.add("first")             # not the latest, so it is a new copy
    assert [i["text"] for i in store.recent()] == ["first", "second", "first"]
    assert [i["n"] for i in store.recent()] == [1, 2, 3]


def test_trimmed_to_max_items_and_max_days(store):
    for i in range(8):
        store.add(f"item {i}")
    assert [i["text"] for i in store.recent()] == [f"item {i}" for i in (7, 6, 5, 4, 3)]
    conn = store._conn()
    with conn:
        conn.execute("UPDATE clipboard_history SET created_at = datetime('now', '-8 days') WHERE text = 'item 3'")
    conn.close()
    assert "item 3" not in [i["text"] for i in store.recent()]   # too old to show
    store.add("item 8")                                            # and pruned on the next copy
    conn = store._conn()
    assert conn.execute("SELECT COUNT(*) FROM clipboard_history WHERE text = 'item 3'").fetchone()[0] == 0
    conn.close()


def test_search_get_clear_and_size_cap(store):
    store.add("Invoice 2041 from Acme")
    store.add("https://example.com/report")
    store.add("x" * (MAX_CHARS + 50))
    assert [(i["n"], i["text"][:7]) for i in store.search("INVOICE")] == [(3, "Invoice")]
    assert store.get(2)["text"] == "https://example.com/report"
    assert store.get(9) is None and store.get(0) is None
    assert len(store.get(1)["text"]) == MAX_CHARS
    assert store.clear() == 3 and store.recent() == []


# ---- phrase parser ----
@pytest.mark.parametrize("said, expected", [
    ("what did i copy earlier", {"action": "list"}),
    ("show my clipboard history", {"action": "list"}),
    ("copy the third one from my clipboard history", {"action": "copy", "number": 3}),
    ("copy number 4 from my clipboard history", {"action": "copy", "number": 4}),
    ("copy the link i copied before", {"action": "copy", "query": "link"}),
    ("paste the email i copied", {"action": "paste", "query": "email"}),
    ("copy what i copied before", {"action": "copy", "number": 2}),
    ("search my clipboard for invoice", {"action": "search", "query": "invoice"}),
    ("find acme in my clipboard history", {"action": "search", "query": "acme"}),
    ("clear my clipboard history", {"action": "clear"}),
    ("pause clipboard history", {"action": "pause"}),
    ("resume clipboard history", {"action": "resume"}),
])
def test_parses_history_requests(said, expected):
    assert parse_history_command(said) == expected


@pytest.mark.parametrize("said", [
    "what's on my clipboard", "copy this to my clipboard", "pause the music", "play the previous song",
    "open notepad",
])
def test_leaves_other_requests_alone(said):
    assert parse_history_command(said) is None


# ---- tool ----
def run(args, store):
    return asyncio.run(clipboard_history_tool(ClipboardHistoryArgs(**args), store=store))


def test_list_and_search_put_copied_text_after_the_first_line(store, clip):
    store.add("secret-ish note")
    ok, msg = run({"action": "list"}, store)
    first, rest = msg.split("\n", 1)
    assert ok and first == "You have 1 recent copy." and "secret-ish" not in first and rest == "1. secret-ish note"
    ok, msg = run({"action": "search", "query": "nothing"}, store)
    assert msg == "Nothing in your clipboard history matches that."


def test_copy_paste_and_missing_items(store, clip):
    store.add("mail me at ada@example.com")
    store.add("https://kaz.example/docs")
    store.add("plain words")
    ok, msg = run({"action": "copy", "query": "link"}, store)
    assert ok and clip["text"] == "https://kaz.example/docs" and msg.startswith("Copied item 2 back")
    ok, msg = run({"action": "paste", "query": "email"}, store)
    assert ok and clip["text"] == "mail me at ada@example.com" and clip["pasted"] == 1 and msg.startswith("Pasted item 3.")
    ok, msg = run({"action": "copy", "number": 7}, store)
    assert not ok and msg == "I couldn't find that in your clipboard history."


def test_pause_resume_clear(store, clip):
    assert run({"action": "pause"}, store)[0] and clipboard_watch.paused is True
    assert run({"action": "resume"}, store)[0] and clipboard_watch.paused is False
    store.add("a")
    assert run({"action": "clear"}, store)[1] == "Cleared your clipboard history (1 item)."


# ---- watcher ----
def test_watcher_records_new_text_and_skips_kaz_private_and_paused(store, monkeypatch):
    from app.desktop import clipboard
    seqs = iter([1, 2, 3, 3, 4, 5, 6])
    reads = iter([(True, "copied by you"), (False, None), (True, None), (True, "while paused")])
    events = {4: lambda: setattr(clipboard_watch, "paused", True)}
    tick = {"n": 0}

    def seq():
        tick["n"] += 1
        if tick["n"] in events:
            events[tick["n"]]()
        if tick["n"] == 6:
            clipboard.own_change_until = float("inf")   # KAZ's own change: not recorded
        return next(seqs)

    monkeypatch.setattr(clipboard_watch, "IS_WINDOWS", True)
    monkeypatch.setattr(clipboard_watch, "paused", False)
    monkeypatch.setattr(clipboard, "own_change_until", 0.0)
    monkeypatch.setattr(clipboard_watch, "sequence_number", seq)
    monkeypatch.setattr(clipboard_watch, "read_copied_text", lambda: next(reads))

    async def go():
        task = asyncio.create_task(clipboard_watch.watch_clipboard(store, interval=0))
        while tick["n"] < 7:
            await asyncio.sleep(0.01)
        task.cancel()
    asyncio.run(go())
    assert [i["text"] for i in store.recent()] == ["copied by you"]


def test_private_copies_are_not_read(monkeypatch):
    """Password managers mark secrets; the text format must not even be read then."""
    formats = {"ExcludeClipboardContentFromMonitorProcessing": 101, "Clipboard Viewer Ignore": 102,
               "CanIncludeInClipboardHistory": 103}

    def fake_wc(available, history_flag=None):
        wc = types.SimpleNamespace(
            OpenClipboard=lambda: None, CloseClipboard=lambda: None,
            RegisterClipboardFormat=lambda name: formats[name],
            IsClipboardFormatAvailable=lambda f: f in available,
            GetClipboardData=lambda f: history_flag if f == 103 else "the password")
        monkeypatch.setitem(sys.modules, "win32clipboard", wc)
        monkeypatch.setitem(sys.modules, "win32con", types.SimpleNamespace(CF_UNICODETEXT=13))

    fake_wc({101, 13})
    assert clipboard_watch.read_copied_text() == (True, None)
    fake_wc({103, 13}, history_flag=(0).to_bytes(4, "little"))
    assert clipboard_watch.read_copied_text() == (True, None)
    fake_wc({103, 13}, history_flag=(1).to_bytes(4, "little"))
    assert clipboard_watch.read_copied_text() == (True, "the password")
    fake_wc(set())                                        # an image or file copy: no text
    assert clipboard_watch.read_copied_text() == (True, None)


# ---- voice/typed routing ----
def test_commands_reach_history_before_media_and_keep_copied_text_out_of_the_conversation(store, clip, monkeypatch):
    """"pause"/"previous" also trigger the media shortcut; clipboard phrases must be routed here first, and only
    the text-free first line may enter the conversation history (which a cloud model can see)."""
    import app.main as main_mod
    from app.core.permissions import PermissionLevel
    from app.tools.registry import ToolDefinition, ToolRegistry

    async def tool(args):
        return await clipboard_history_tool(args, store=store)

    reg = ToolRegistry()
    reg.register(ToolDefinition("clipboard_history", "history", ClipboardHistoryArgs, tool, PermissionLevel.SAFE))

    async def no_media(args):
        raise AssertionError("media shortcut ran")
    reg.register(ToolDefinition("media_control", "media", tools.EmptyArgs, no_media, PermissionLevel.SAFE))

    class Overlay:
        def update(self, *a, **k): pass
        def show(self, *a, **k): pass
        def hide(self, *a, **k): pass

    class TTS:
        def __init__(self): self.spoken = []
        async def speak(self, text, **k): self.spoken.append(text)
        async def speak_sentences(self, text): self.spoken.append(text)

    shown = []
    monkeypatch.setattr("app.ui.bridge.send_reply", lambda text: shown.append(text) or True)
    monkeypatch.setattr(main_mod, "_conversation_history", [])
    store.add("my bank sort code 12-34-56")
    store.add("https://example.com")
    tts = TTS()

    asyncio.run(main_mod.process_user_command("pause clipboard history", Overlay(), tts, reg, None))
    assert clipboard_watch.paused is True
    asyncio.run(main_mod.process_user_command("what did I copy earlier", Overlay(), tts, reg, None))
    assert shown and "sort code" in shown[-1]                          # on screen
    assert tts.spoken[-1] == "You have 2 recent copies."               # spoken: summary only
    asyncio.run(main_mod.process_user_command("copy the previous one from my clipboard history", Overlay(), tts, reg, None))
    assert clip["text"] == "my bank sort code 12-34-56"
    assert not any("sort code" in m["content"] for m in main_mod._conversation_history)
