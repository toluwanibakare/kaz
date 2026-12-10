"""WhatsApp Web automation — a dedicated, separate browser window just for KAZ (never TMB's everyday browser).

Architecture, and why:
- The browser runs OUTSIDE the daemon, in its own transient systemd unit (like the meeting recorder) with its own
  remote-debugging port, launched with Chrome's actual binary (not Playwright's bundled one, which isn't installed
  here). `systemctl --user restart kaz-ai` must not kill a logged-in WhatsApp session or an in-progress call.
- Playwright drives it over CDP (`connect_over_cdp`) from inside the daemon: a thin client, not the browser itself,
  so the daemon's own memory stays small.
- A dedicated Chrome profile dir means this is a SEPARATE login from TMB's own WhatsApp Web tab (if he has one open
  elsewhere) — scanning the QR code once, for this profile, never touches his everyday browsing.
- WhatsApp Web's DOM is unversioned React output and changes over time; every selector below has fallbacks, and
  every action fails with an honest, specific message rather than guessing it worked.
"""
from __future__ import annotations
import asyncio
import json
import logging
import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional

import httpx
from pydantic import BaseModel, Field

from app.core.config import DATA_DIR

log = logging.getLogger("kaz-ai.whatsapp")

PROFILE_DIR = DATA_DIR / "whatsapp-profile"
STATE_FILE = DATA_DIR / "whatsapp_browser.json"
CDP_PORT = 9222
IDLE_CLOSE_SECONDS = 20 * 60   # disconnect our Playwright handle after 20 min idle (the browser + session stay up)

def _chrome_binary() -> Optional[str]:
    for b in ("google-chrome", "google-chrome-stable", "chromium", "brave-browser"):
        if shutil.which(b):
            return shutil.which(b)
    return None

async def _cdp_alive(port: int) -> bool:
    try:
        async with httpx.AsyncClient(timeout=1.5) as c:
            r = await c.get(f"http://127.0.0.1:{port}/json/version")
            return r.status_code == 200
    except Exception:
        return False

async def _launch_browser() -> tuple[bool, str]:
    binary = _chrome_binary()
    if not binary:
        return False, "I can't find Chrome or Brave installed to run WhatsApp in."
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    unit = f"kaz-whatsapp-{int(time.time())}"
    cmd = ["systemd-run", "--user", "--collect", f"--unit={unit}", "--quiet",
           binary, f"--remote-debugging-port={CDP_PORT}", f"--user-data-dir={PROFILE_DIR}",
           "--no-first-run", "--no-default-browser-check", "--password-store=basic",
           "--window-size=900,780", "--app=https://web.whatsapp.com/"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return False, f"Couldn't start the browser: {r.stderr.strip()[:200]}"
    for _ in range(40):   # up to ~20s for Chrome to open the debug port
        if await _cdp_alive(CDP_PORT):
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATE_FILE.write_text(json.dumps({"unit": unit, "port": CDP_PORT}))
            return True, "started"
        await asyncio.sleep(0.5)
    return False, "Chrome didn't open its debug port in time."

_lock = asyncio.Lock()
_cache: dict = {"playwright": None, "browser": None, "page": None, "last_used": 0.0}

async def _disconnect_idle_if_any():
    if _cache["browser"] and time.monotonic() - _cache["last_used"] > IDLE_CLOSE_SECONDS:
        try:
            await _cache["browser"].close()   # closes OUR cdp connection only; the real browser process stays up
        except Exception:
            pass
        if _cache["playwright"]:
            try:
                await _cache["playwright"].stop()
            except Exception:
                pass
        _cache.update(playwright=None, browser=None, page=None)

async def _get_page():
    """The one persistent WhatsApp Web tab, launching or reconnecting to the dedicated Chrome as needed."""
    async with _lock:
        await _disconnect_idle_if_any()
        _cache["last_used"] = time.monotonic()
        if _cache["page"] and not _cache["page"].is_closed():
            return _cache["page"]

        if not await _cdp_alive(CDP_PORT):
            ok, msg = await _launch_browser()
            if not ok:
                raise RuntimeError(msg)

        from playwright.async_api import async_playwright
        pw = await async_playwright().start()
        try:
            browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}")
        except Exception as e:
            await pw.stop()
            raise RuntimeError(f"Couldn't connect to the WhatsApp browser: {e}")
        context = browser.contexts[0] if browser.contexts else await browser.new_context()
        try:
            await context.grant_permissions(["microphone", "camera"], origin="https://web.whatsapp.com")
        except Exception:
            pass
        pages = [p for p in context.pages if "web.whatsapp.com" in p.url]
        page = pages[0] if pages else await context.new_page()
        if "web.whatsapp.com" not in page.url:
            await page.goto("https://web.whatsapp.com/", wait_until="domcontentloaded")
        _cache.update(playwright=pw, browser=browser, page=page)
        return page

async def _is_logged_in(page) -> bool:
    try:
        await page.wait_for_selector(_SEARCH_BOX, timeout=4000)
        return True
    except Exception:
        return False

async def _needs_qr(page) -> bool:
    try:
        return await page.locator("canvas, div[data-testid='qrcode']").count() > 0
    except Exception:
        return False

async def ensure_ready() -> tuple[bool, str]:
    """Open the dedicated WhatsApp window and report whether it's logged in yet. Never sends anything."""
    try:
        page = await _get_page()
    except RuntimeError as e:
        return False, str(e)
    if await _is_logged_in(page):
        return True, "WhatsApp is already open and logged in."
    if await _needs_qr(page):
        return False, "I've opened a WhatsApp window. Scan the QR code shown there with your phone (WhatsApp > Linked Devices), then tell me when it's done."
    return False, "I opened the WhatsApp window, but it hasn't loaded yet. Give it a few seconds and try again."

# ---- finding and opening a chat ----
# WhatsApp Web's DOM, checked live on 2026-10-13: the search box is now a plain <input>, and both the filtered
# chat list and the "Contacts" suggestions below it use role="row" (no more role="listitem" / "Search results.").

_SEARCH_BOX = 'input[aria-label="Search or start a new chat"], input[data-tab="3"]'
_COMPOSER = 'div[contenteditable="true"][aria-label="Type a message"], div[contenteditable="true"][data-tab="10"]'
_RESULT_ROWS = 'div#pane-side div[role="row"]'

import re as _re

def _norm(s: str) -> str:
    return _re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()

async def _result_names(page) -> list[tuple]:
    """Every (row, name) currently shown under the search filter, skipping section headers ("Chats", "Contacts")
    which have no real name and no [role=row] content worth offering as a candidate."""
    rows = page.locator(_RESULT_ROWS)
    n = min(await rows.count(), 15)
    out = []
    for i in range(n):
        row = rows.nth(i)
        # The row's own innerText starts with the avatar's fallback initials (e.g. "DB") when there's no photo, not
        # the name — WhatsApp puts the real name (with a tooltip `title` for truncation) on a `span[title]` instead.
        title_span = row.locator("span[title]").first
        if await title_span.count():
            name = (await title_span.get_attribute("title")) or (await title_span.inner_text())
        else:
            text = (await row.inner_text()).strip()
            if not text:
                continue
            name = text.splitlines()[0]
        if _norm(name):
            out.append((row, name, i))
    return out

async def _best_match(page, query: str):
    """The typed-filtered list mixes real chats first, then bare contacts, in whatever order WhatsApp ranks them —
    not necessarily the best match for what was actually typed (seen live: "lil" ranked an unrelated "Lil Ricch 4kt"
    above the real contact "Lil Sis"). Require every word of the query to appear in the row's name; among those,
    prefer an existing chat over a new contact, then the shortest (tightest) name match."""
    results = await _result_names(page)
    q_words = _norm(query).split()
    best, best_score, best_name = None, -1, None
    n = len(results)
    for row, name, i in results:
        norm_name = _norm(name)
        if not all(w in norm_name for w in q_words):
            continue
        row_text = (await row.inner_text()).lower()
        score = 1000 - len(norm_name)                      # tighter name match wins
        if "archived" not in row_text:                      # non-archived chats outrank archived ones
            score += (n - i)
        if score > best_score:
            best, best_score, best_name = row, score, name
    return (best, best_name) if best is not None else (None, None)

async def _open_chat(query: str, page=None) -> tuple:
    """(ok, name_or_message, candidates). candidates is a non-empty list of names actually visible in WhatsApp's own
    filtered results when nothing matched well enough — so KAZ can offer "did you mean one of these" instead of just
    giving up, for whenever TMB can't type the name himself to fix it."""
    if page is None:
        try:
            page = await _get_page()
        except RuntimeError as e:
            return False, str(e), None
    if not await _is_logged_in(page):
        if await _needs_qr(page):
            return False, "WhatsApp isn't linked yet. Scan the QR code in the KAZ WhatsApp window with your phone first.", None
        return False, "WhatsApp Web isn't ready yet. Try again in a moment.", None
    try:
        box = page.locator(_SEARCH_BOX).first
        await box.click()
        await box.fill("")
        await box.type(query, delay=15)
        await page.wait_for_timeout(900)
        row, name = await _best_match(page, query)
        if row is None:
            candidates = [n for _, n, _ in (await _result_names(page))[:5]]
            msg = (f"I didn't see '{query}' in WhatsApp. Type the exact name instead if you can — "
                   + (f"or tell me which of these you mean: {', '.join(candidates)}." if candidates
                      else "I don't see anyone close to that either."))
            return False, msg, (candidates or None)
        await row.click()
        await page.wait_for_timeout(400)
        await box.press("Escape")   # closes the search filter if it's still overlaying the chat
        return True, name, None
    except Exception as e:
        log.warning("WhatsApp: couldn't open a chat for %r: %s", query, e)
        return False, f"Something went wrong searching WhatsApp for '{query}': {e}", None

async def _open_chat_exact(name: str, page=None) -> tuple:
    """Opens a chat by the EXACT name KAZ already offered as a candidate — no re-matching, so picking "the second
    one" can't itself land on the wrong row a second time."""
    if page is None:
        try:
            page = await _get_page()
        except RuntimeError as e:
            return False, str(e), None
    try:
        box = page.locator(_SEARCH_BOX).first
        await box.click()
        await box.fill("")
        await box.type(name, delay=15)
        await page.wait_for_timeout(900)
        for row, row_name, _ in await _result_names(page):
            if row_name == name:
                await row.click()
                await page.wait_for_timeout(400)
                await box.press("Escape")
                return True, name, None
        return False, f"'{name}' isn't showing anymore — try again.", None
    except Exception as e:
        return False, f"Something went wrong opening '{name}': {e}", None

# ---- tools ----

class WhatsappSetupArgs(BaseModel):
    pass

async def whatsapp_setup(args: WhatsappSetupArgs):
    return await ensure_ready()

class SendWhatsappArgs(BaseModel):
    recipient: str = Field(description="Contact name as saved in WhatsApp (or a phone number)")
    message: str = Field(description="Exact message to send")

async def send_whatsapp_message(args: SendWhatsappArgs):
    try:
        page = await _get_page()
    except RuntimeError as e:
        return False, str(e)
    ok, matched, candidates = await _open_chat(args.recipient, page)
    if not ok:
        if candidates:
            return {"ok": False, "result": matched, "candidates": candidates,
                    "pending_tool": "send_whatsapp_message", "pending_args": {"message": args.message}}
        return False, matched
    try:
        box = page.locator(_COMPOSER).first
        await box.click()
        # WhatsApp syncs drafts from the phone into this same composer per-chat: TMB may already have unsent text
        # sitting here (seen live, in an unrelated chat). Clear it first, or this message would merge into his draft.
        await page.keyboard.press("Control+A")
        await page.keyboard.press("Backspace")
        if (await box.inner_text()).strip():
            return False, f"I opened the chat with {matched}, but there's already unsent text in the message box that I couldn't clear. Check it before I send anything there."
        await box.type(args.message, delay=8)
        await box.press("Enter")
        return True, f"Sent to {matched}: \"{args.message}\""
    except Exception as e:
        return False, f"I opened the chat with {matched} but couldn't send the message: {e}"

class WhatsappCallArgs(BaseModel):
    recipient: str = Field(description="Contact name as saved in WhatsApp (or a phone number)")
    video: bool = Field(default=False, description="True for a video call, false for an audio call")

async def whatsapp_call(args: WhatsappCallArgs):
    try:
        page = await _get_page()
    except RuntimeError as e:
        return False, str(e)
    ok, matched, candidates = await _open_chat(args.recipient, page)
    if not ok:
        if candidates:
            return {"ok": False, "result": matched, "candidates": candidates,
                    "pending_tool": "whatsapp_call", "pending_args": {"video": args.video}}
        return False, matched
    label = "Video call" if args.video else "Voice call"
    try:
        btn = page.locator(f'header button[aria-label="{label}"], header [aria-label="{label}"]').first
        await btn.wait_for(timeout=4000)
        await btn.click()
        return True, f"Starting a {'video' if args.video else 'voice'} call with {matched}."
    except Exception as e:
        return False, f"I opened the chat with {matched} but couldn't find the {label.lower()} button: {e}"

class WhatsappReadArgs(BaseModel):
    recipient: str = Field(description="Contact name as saved in WhatsApp (or a phone number)")

async def whatsapp_read_last_message(args: WhatsappReadArgs):
    """Finds the last bubble whose WhatsApp-stamped sender name matches the contact we actually opened — there is no
    stable "incoming vs outgoing" class in the current WhatsApp Web build, but every real message carries a hidden
    `[time, date] Sender Name:` stamp (`data-pre-plain-text`), and the sender name is either the matched contact's
    name or TMB's own — comparing against the name we already matched tells them apart reliably."""
    try:
        page = await _get_page()
    except RuntimeError as e:
        return False, str(e)
    ok, matched, candidates = await _open_chat(args.recipient, page)
    if not ok:
        if candidates:
            return {"ok": False, "result": matched, "candidates": candidates,
                    "pending_tool": "whatsapp_read_last_message", "pending_args": {}}
        return False, matched
    try:
        stamped = page.locator("[data-pre-plain-text]")
        n = await stamped.count()
        if n == 0:
            return True, f"I don't see any messages with {matched} yet."
        target_norm = _norm(matched)
        for i in range(n - 1, -1, -1):
            el = stamped.nth(i)
            stamp = await el.get_attribute("data-pre-plain-text") or ""
            m = _re.match(r"^\[[^\]]*\]\s*(.+?):\s*$", stamp)
            if not m or _norm(m.group(1)) != target_norm:
                continue
            # The stamped element's OWN text is exactly this one message — checked live: walking up to the nearest
            # [data-id] ancestor climbed past 5 levels without finding one, into a container wide enough to pull in
            # neighbouring messages too (this is why a reply could come back looking like "your message + theirs").
            # Separately: when this message is itself a quote-reply to an earlier one, WhatsApp embeds that earlier
            # message's text inline (behind a `data-testid="quoted-message"` block) — checked live, a reply to "ose
            # boss" came back as "You\nose boss\nNah you be boss bro" instead of just "Nah you be boss bro". Strip it.
            text = (await el.evaluate(
                """(node) => { const c = node.cloneNode(true);
                               c.querySelectorAll('[data-testid="quoted-message"]').forEach(q => q.remove());
                               return c.innerText; }"""
            )).strip()
            # A detached clone (used above, to strip the quote) has no layout, so innerText can't tell where the
            # timestamp's own line used to break — it comes back stuck directly onto the message ("...bro13:31").
            # Match it as a trailing run of digits/colon regardless of whether a line break preceded it.
            text = _re.sub(r"\s*\d{1,2}:\d{2}(?:\s?[AP]M)?\s*$", "", text).strip()
            return True, f"{matched} said: {text}" if text else f"The last message from {matched} isn't plain text (could be a photo, voice note, or document)."
        return True, f"The last message in this chat with {matched} was from TMB, not from {matched}."
    except Exception as e:
        return False, f"I opened the chat with {matched} but couldn't read the last message: {e}"
