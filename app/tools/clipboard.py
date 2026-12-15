"""Clipboard tools: the current clipboard, and the history of copied text (app/memory/clipboard_history.py)."""
from __future__ import annotations
import asyncio
import re
from typing import Literal, Optional
from pydantic import BaseModel
from app.desktop.clipboard import get_clipboard, set_clipboard, get_selected_text, paste_keystroke

class SetClipboardArgs(BaseModel):
    text: str

class EmptyArgs(BaseModel):
    pass

async def get_clipboard_tool(args: EmptyArgs):
    text = get_clipboard()
    return True, text[:5000] if text else "(clipboard empty)"

async def set_clipboard_tool(args: SetClipboardArgs):
    ok = set_clipboard(args.text)
    return ok, "Clipboard updated." if ok else "Failed to set clipboard"

async def get_selected_text_tool(args: EmptyArgs):
    text = await get_selected_text()
    return True, text[:5000]


# ---- clipboard history ----
# Replies put a short summary on the first line that never contains copied text: callers speak it and keep it
# in the conversation (which can reach a cloud model), and show the rest on screen only.

class ClipboardHistoryArgs(BaseModel):
    action: Literal["list", "search", "copy", "paste", "clear", "pause", "resume"] = "list"
    query: str = ""    # text to find; "link" or "email" picks the newest copy of that kind
    number: int = 0    # item number, 1 = the latest copy

_KINDS = {"link": re.compile(r"https?://|www\.", re.I), "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")}
_LIST_SHOWN = 10

def history_store():
    from app.core.config import get_config
    from app.memory.clipboard_history import ClipboardHistory
    cfg = get_config()
    return ClipboardHistory(max_items=int(cfg.get("clipboard_history.max_items", 200)),
                            max_days=int(cfg.get("clipboard_history.max_days", 7)))

def _preview(text: str, width: int = 80) -> str:
    one = " ".join(text.split())
    return one if len(one) <= width else one[:width - 3] + "..."

def _lines(items: list[dict]) -> str:
    return "\n".join(f"{i['n']}. {_preview(i['text'])}" for i in items)

def _pick(store, number: int, query: str) -> Optional[dict]:
    if number:
        return store.get(number)
    kind = _KINDS.get(query.lower().strip().rstrip("s"))
    if kind:
        return next((i for i in store.recent() if kind.search(i["text"])), None)
    hits = store.search(query)
    return hits[0] if hits else None

async def clipboard_history_tool(args: ClipboardHistoryArgs, store=None):
    from app.desktop import clipboard_watch
    store = store or history_store()
    if args.action == "pause":
        clipboard_watch.paused = True
        return True, "Clipboard history is paused until you resume it or KAZ restarts."
    if args.action == "resume":
        clipboard_watch.paused = False
        return True, "Clipboard history is on again."
    if args.action == "clear":
        n = await asyncio.to_thread(store.clear)
        return True, f"Cleared your clipboard history ({n} item{'s' * (n != 1)})."
    if args.action == "list":
        items = await asyncio.to_thread(store.recent)
        if not items:
            return True, "Your clipboard history is empty."
        more = f" The latest {_LIST_SHOWN} are on screen." if len(items) > _LIST_SHOWN else ""
        return True, f"You have {len(items)} recent cop{'ies' if len(items) != 1 else 'y'}.{more}\n" + _lines(items[:_LIST_SHOWN])
    if args.action == "search":
        hits = await asyncio.to_thread(store.search, args.query)
        if not hits:
            return True, "Nothing in your clipboard history matches that."
        return True, f"Found {len(hits)} match{'es' * (len(hits) != 1)}.\n" + _lines(hits[:_LIST_SHOWN])
    item = await asyncio.to_thread(_pick, store, args.number, args.query)
    if not item:
        return False, "I couldn't find that in your clipboard history."
    if not set_clipboard(item["text"]):
        return False, "I couldn't write to the clipboard."
    if args.action == "paste":
        await asyncio.sleep(0.3)   # let the HUD hand keyboard focus back to the app being typed in
        if paste_keystroke():
            return True, f"Pasted item {item['n']}.\n{_preview(item['text'])}"
        return True, f"Copied item {item['n']}; press Ctrl+V to paste it.\n{_preview(item['text'])}"
    return True, f"Copied item {item['n']} back to your clipboard.\n{_preview(item['text'])}"


_ORDINALS = {w: i for i, w in enumerate(("first", "second", "third", "fourth", "fifth", "sixth", "seventh",
                                          "eighth", "ninth", "tenth"), 1)}
_HISTORY = re.compile(r"\bclipboard (?:history|items?)\b|\b(?:what|which|everything) (?:did|have|had) i (?:just )?cop(?:y|ied)\b"
                      r"|\bi (?:had |just )?copied\b|\bcop(?:y|ied) (?:earlier|before|previously|this morning|yesterday|today)\b"
                      r"|\b(?:search|find|look for)\b.*\bclipboard\b|\bclipboard\b.*\b(?:search|find|earlier|before|previous)\b")

def parse_history_command(low: str) -> Optional[dict]:
    """ClipboardHistoryArgs fields for a spoken/typed clipboard-history request, None for anything else
    (including plain "what's on my clipboard", which the get_clipboard tool answers)."""
    if not _HISTORY.search(low):
        return None
    if re.search(r"\b(clear|delete|wipe|erase|forget)\b", low):
        return {"action": "clear"}
    if re.search(r"\b(pause|stop (?:recording|saving|keeping)|turn off|disable)\b", low):
        return {"action": "pause"}
    if re.search(r"\b(resume|unpause|start (?:recording|saving|keeping)|turn (?:it )?(?:back )?on|enable)\b", low):
        return {"action": "resume"}
    m = re.search(r"\b(?:search|find|look for)\b(?: (?:my |the )?clipboard(?: history)?)?(?: for)? (.+?)(?: in (?:my |the )?clipboard(?: history)?)?$", low)
    if m and not re.search(r"\b(copy|paste)\b", low):
        return {"action": "search", "query": m.group(1).strip(" .?!")}
    action = "paste" if re.search(r"\bpaste\b", low) else ("copy" if re.search(r"\b(copy|get|give me|bring back|put back)\b", low)
                                                           and not re.match(r"(what|which|show|list)\b", low) else "list")
    if action == "list":
        return {"action": "list"}
    m = re.search(r"\b(?:number|item|no\.?|#)\s*(\d+)\b", low) or re.search(r"\b(\d+)(?:st|nd|rd|th)\b", low)
    if m:
        return {"action": action, "number": int(m.group(1))}
    for word, n in _ORDINALS.items():
        if re.search(rf"\b{word}\b", low):
            return {"action": action, "number": n}
    for kind in ("link", "url", "email"):
        if re.search(rf"\b{kind}s?\b", low):
            return {"action": action, "query": "link" if kind == "url" else kind}
    m = re.search(r"\b(?:with|containing|about|that says|mentioning)\s+(.+?)(?: i (?:had |just )?copied.*)?$", low)
    if m:
        return {"action": action, "query": m.group(1).strip(" .?!")}
    # "the one before" / "what I copied before" = the copy before the current one
    return {"action": action, "number": 2 if re.search(r"\b(before|earlier|previous|previously)\b", low) else 1}
