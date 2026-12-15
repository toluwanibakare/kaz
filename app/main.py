"""CLI entry point for KAZ AI.

Commands:
  kaz-ai start
  kaz-ai stop
  kaz-ai status
  kaz-ai doctor
  kaz-ai config
  kaz-ai test-microphone
  kaz-ai test-model
  kaz-ai test-hotkey
  kaz-ai toggle
"""
from __future__ import annotations
import argparse
import asyncio
import io
import sys
import os
import shutil
import subprocess
import platform
import sqlite3
from pathlib import Path

from app.core.config import DATA_DIR, USER_CONFIG, get_config
from app.core.launch import FROZEN, kaz_command
from app.core.logging import setup_logging, get_logger

def _ensure_doctor_module():
    # lazy import to avoid heavy deps
    from app.core.config import get_config as _gc
    return _gc

# Doctor helpers
def _check(label: str, ok: bool, detail: str = ""):
    mark = "✓" if ok else "✗"
    warn = "⚠" if not ok and "warning" in detail.lower() else mark
    # use ✓/✗/⚠
    symbol = "✓" if ok else ("⚠" if "warning" in detail.lower() else "✗")
    return symbol, label, detail

async def run_doctor():
    cfg = get_config()
    log = get_logger()
    print("KAZ AI Doctor\n")
    results = []

    # 1 Python
    import sys as _sys
    py_ok = _sys.version_info >= (3, 12)
    results.append(("✓" if py_ok else "✗", "Python", f"{platform.python_version()} (needs >=3.12)"))

    # 2 Platform & OS
    from app.platform import get_platform_adapter
    adapter = get_platform_adapter()
    pinfo = adapter.info
    is_fedora = pinfo.distro == "fedora"
    results.append(("✓" if is_fedora else "⚠", "Platform",
                    f"{pinfo.os_name}/{pinfo.distro or 'unknown'} ({pinfo.desktop_env or 'headless'}, {pinfo.display_server}, {pinfo.arch}) -> adapter: {adapter.name}"))

    # 3 GNOME
    try:
        out = subprocess.check_output(["gnome-shell", "--version"], text=True).strip()
        results.append(("✓", "GNOME", out))
    except Exception as e:
        results.append(("✗", "GNOME", f"gnome-shell not found: {e}"))

    # 4 Wayland
    session = os.getenv("XDG_SESSION_TYPE", "")
    try:
        out = subprocess.check_output(["loginctl", "show-session", "auto", "-p", "Type"], text=True)
        way_ok = "wayland" in out.lower() or session == "wayland"
    except Exception:
        way_ok = session == "wayland"
    results.append(("✓" if way_ok else "⚠", "Wayland", f"XDG_SESSION_TYPE={session}"))

    # 5 Ollama
    ollama_bin = shutil.which("ollama") or shutil.which(str(Path.home() / ".local" / "bin" / "ollama"))
    ollama_ok = ollama_bin is not None
    detail = ollama_bin if ollama_ok else "ollama not in PATH — install: sudo dnf install ollama"
    results.append(("✓" if ollama_ok else "✗", "Ollama", detail))
    if ollama_ok:
        try:
            out = subprocess.check_output([ollama_bin, "--version"], text=True).strip()
            results[-1] = ("✓", "Ollama", out)
            # check models
            try:
                models = subprocess.check_output([ollama_bin, "list"], text=True, timeout=5)
                if "NAME" in models:
                    lines = models.splitlines()
                    results.append(("✓", "Ollama models", lines[1][:80] if len(lines)>1 else "no models pulled"))
                else:
                    results.append(("⚠", "Ollama models", "No models pulled — run: ollama pull gemma3:4b"))
            except Exception:
                results.append(("⚠", "Ollama models", "Could not list models — is 'ollama serve' running?"))
        except Exception as e:
            results.append(("⚠", "Ollama models", str(e)))
    else:
        results.append(("✗", "Ollama models", "Ollama missing — models cannot be checked"))

    # 6 Microphone
    try:
        from app.audio.microphone import Microphone
        mic = Microphone()
        ok, msg = await mic.check_available()
        results.append(("✓" if ok else "✗", "Microphone", msg))
    except Exception as e:
        results.append(("✗", "Microphone", str(e)))

    # 7 Audio output
    try:
        out = subprocess.check_output(["pactl", "info"], text=True)
        has_sink = "Default Sink" in out
        results.append(("✓" if has_sink else "⚠", "Audio output", "Pulse/PipeWire OK" if has_sink else "pactl info failed"))
    except Exception as e:
        results.append(("✗", "Speakers", str(e)))

    # 8 Whisper / STT
    stt_ok = False
    stt_detail = ""
    try:
        import whisper
        stt_ok = True
        stt_detail = f"openai-whisper {whisper.__version__ if hasattr(whisper,'__version__') else ''}"
    except ImportError:
        try:
            import faster_whisper
            stt_ok = True
            stt_detail = "faster-whisper installed"
        except ImportError:
            stt_detail = "whisper not installed — pip install openai-whisper or faster-whisper (ffmpeg present)"
    results.append(("✓" if stt_ok else "⚠", "STT (Whisper)", stt_detail))

    # 9 Piper / TTS
    tts_bin = shutil.which("piper")
    tts_ok = tts_bin is not None
    if not tts_ok:
        try:
            import piper  # type: ignore
            tts_ok = True
            tts_detail = "piper-tts installed"
        except ImportError:
            tts_detail = "piper not found — pip install piper-tts + voice model"
    else:
        tts_detail = tts_bin
    results.append(("✓" if tts_ok else "⚠", "TTS (Piper)", tts_detail))

    # 10 Wayland portal
    try:
        out = subprocess.check_output(["gdbus", "introspect", "--session", "--dest", "org.freedesktop.portal.Desktop", "--object-path", "/org/freedesktop/portal/desktop"], text=True, timeout=5)
        has_shortcut = "GlobalShortcuts" in out
        results.append(("✓" if has_shortcut else "⚠", "GlobalShortcuts portal", "Available" if has_shortcut else "Missing — update xdg-desktop-portal-gnome"))
    except Exception as e:
        results.append(("⚠", "GlobalShortcuts portal", str(e)))

    # 11 Hotkey
    try:
        import sys
        if sys.platform in ("win32", "cygwin"):
            from app.desktop.windows_hotkey import WindowsHotkeyManager
            hm = WindowsHotkeyManager(key=cfg.hotkey)
            # Verify we can instantiate and start/stop the listener
            hm.start()
            hm.stop()
            results.append(("✓", "Hotkey (Win+Space)", "Win32 global hotkey listener available"))
        else:
            from app.desktop.hotkey import HotkeyManager
            hm = HotkeyManager(key=cfg.hotkey)
            ok, msg = await hm.register()
            results.append(("✓" if ok else "⚠", "Hotkey (Super+Space)", msg[:90]))
    except Exception as e:
        results.append(("⚠", "Hotkey", str(e)))

    # 12 Screen capture
    try:
        portal_ok = "Screenshot" in subprocess.check_output(["gdbus", "introspect", "--session", "--dest", "org.freedesktop.portal.Desktop", "--object-path", "/org/freedesktop/portal/desktop"], text=True, timeout=5)
        results.append(("✓" if portal_ok else "⚠", "Screen capture portal", "Screenshot portal available" if portal_ok else "Portal missing"))
    except Exception as e:
        results.append(("⚠", "Screen capture", str(e)))

    # 13 SQLite
    try:
        db_path = cfg.db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path))
        conn.execute("SELECT 1")
        conn.close()
        # also test via get_db helper which creates tables
        from app.memory.database import get_db as _get_db
        _conn = _get_db(db_path)
        _conn.close()
        results.append(("✓", "SQLite", str(db_path)))
    except Exception as e:
        results.append(("✗", "SQLite", str(e)))

    # 14 Browser
    for b in ["google-chrome", "firefox", "brave-browser"]:
        p = shutil.which(b)
        if p:
            try:
                ver = subprocess.check_output([b, "--version"], text=True, timeout=3).strip()
            except Exception:
                ver = p
            results.append(("✓", f"Browser {b}", ver))
            break
    else:
        results.append(("✗", "Browser", "No browser found"))

    # 15 Config
    try:
        _ = cfg.all()
        results.append(("✓", "Config", "config/config.yaml loaded"))
    except Exception as e:
        results.append(("✗", "Config", str(e)))

    # Print
    for sym, label, detail in results:
        print(f"{sym} {label:25} {detail}")

    # Summary
    fails = sum(1 for s, _, _ in results if s == "✗")
    warns = sum(1 for s, _, _ in results if s == "⚠")
    print(f"\nSummary: {fails} failed, {warns} warnings out of {len(results)} checks.")
    if fails == 0 and warns <= 3:
        print("Ready for Phase 1 vertical slice — run: kaz-ai start")
    else:
        print("Fix ✗ items before vertical slice. See COMPATIBILITY_REPORT.md and README.md.")

def handle_config(args):
    cfg = get_config()
    if args.show:
        import yaml, json
        import pathlib
        data = cfg.all()
        print(yaml.dump(data, default_flow_style=False))
    elif args.path:
        print("Database:", cfg.db_path)
        print("Data folder:", DATA_DIR)
        print("User config:", USER_CONFIG)
        from pathlib import Path
        print("Project config:", Path(__file__).parents[1] / "config" / "config.yaml")
    else:
        print("Use --show or --path")

async def handle_test_microphone():
    from app.audio.microphone import Microphone
    mic = Microphone()
    ok, msg = await mic.check_available()
    print(f"Microphone: {'OK' if ok else 'FAIL'} — {msg}")
    if ok:
        print("Sources:")
        for s in mic.list_sources():
            print(f"  - {s.name}")
        print(f"Default: {mic.default_source()}")
        # quick 2 sec record test if ffmpeg available
        if shutil.which("ffmpeg"):
            print("Testing 2s recording to /tmp/kaz-ai-test.wav ...")
            proc = await mic.start_recording("/tmp/kaz-ai-test.wav", max_duration=2)
            await asyncio.sleep(2.5)
            await mic.stop_recording(proc)
            if Path("/tmp/kaz-ai-test.wav").exists():
                size = Path("/tmp/kaz-ai-test.wav").stat().st_size
                print(f"Recorded /tmp/kaz-ai-test.wav ({size} bytes) — playback with: paplay /tmp/kaz-ai-test.wav")
            else:
                print("Recording failed — check ffmpeg/pulse")
        else:
            print("ffmpeg missing — cannot test recording")

async def handle_test_model():
    cfg = get_config()
    from app.ai.ollama import OllamaProvider
    host = cfg.ai_host
    print(f"Testing Ollama at {host} ...")
    prov = OllamaProvider(host=host)
    models = await prov.list_models()
    print(f"Models: {models or '(none — pull with: ollama pull gemma3:4b)'}")
    try:
        resp = await prov.generate("Say 'hello from KAZ AI' in 5 words.", model=models[0] if models else "gemma3:4b", max_tokens=20)
        print(f"Response: {resp.text}")
        await prov.close()
    except Exception as e:
        print(f"Model test failed: {e}")
        print("Hint: sudo dnf install ollama && ollama serve & && ollama pull gemma3:4b")
        await prov.close()

async def handle_test_hotkey():
    cfg = get_config()
    import sys
    if sys.platform in ("win32", "cygwin"):
        from app.desktop.windows_hotkey import WindowsHotkeyManager
        hm = WindowsHotkeyManager(key=cfg.hotkey)
        hm.start()
        hm.stop()
        print(f"Hotkey {cfg.hotkey}: OK — Win32 global hotkey listener verified")
    else:
        from app.desktop.hotkey import HotkeyManager
        hm = HotkeyManager(key=cfg.hotkey)
        ok, msg = await hm.register()
        print(f"Hotkey {cfg.hotkey}: {'OK' if ok else 'WARN'} — {msg}")
        print(hm.setup_instructions())

def _ensure_tools_registered(reg):
    from app.tools.applications import OpenApplicationArgs, CloseApplicationArgs, open_application, close_application
    from app.tools.browser import OpenUrlArgs, SearchWebArgs, SearchYouTubeArgs, WebAnswerArgs, open_url, search_web, search_youtube, web_answer
    from app.tools.filesystem import ListFilesArgs, SearchFilesArgs, OpenFileArgs, CreateFileArgs, DeleteFileArgs, list_files, search_files, open_file, create_file, delete_file
    from app.tools.media import SetVolumeArgs, MediaControlArgs, set_volume, media_control
    from app.tools.screen import ScreenshotArgs, take_screenshot_tool
    from app.tools.clipboard import EmptyArgs, SetClipboardArgs, ClipboardHistoryArgs, get_clipboard_tool, set_clipboard_tool, get_selected_text_tool, clipboard_history_tool
    from app.tools.data_guard import DataGuardArgs, data_guard_tool
    from app.tools.tasks import CreateReminderArgs, ListRemindersArgs, CompleteReminderArgs, create_reminder, list_reminders, complete_reminder
    from app.tools.email import SendEmailArgs, send_email
    from app.core.permissions import PermissionLevel
    from app.tools.registry import ToolDefinition
    from app.tools.dictation import DictateArgs, dictate_and_type
    from app.tools.whatsapp import (SendWhatsappArgs, send_whatsapp_message, WhatsappCallArgs, whatsapp_call,
                                    WhatsappReadArgs, whatsapp_read_last_message, WhatsappSetupArgs, whatsapp_setup)
    from app.tools.windows_control import WindowControlArgs, window_control
    from app.tools.calendar import AddCalendarEventArgs, GetCalendarArgs, ClearCalendarArgs, add_calendar_event, get_calendar_events, clear_calendar_events
    from app.tools.spotify import PlaySpotifyArgs, play_spotify
    from app.tools.screen import ReadScreenArgs, read_screen_tool
    from app.memory.journal import AddJournalEntryArgs, SearchJournalArgs, add_journal_entry, search_journal_entries
    from app.tools.power import EmptyArgs as PowerArgs, suspend_system, hibernate_system, POWER_PRECHECKS
    from app.tools.meeting import RecordMeetingArgs, record_meeting
    from app.tools.timer_alarm import CancelTimersArgs, cancel_timers
    from app.tools.daily import (SystemStatusArgs, system_status, ConvertCurrencyArgs, convert_currency, DraftEmailArgs, draft_email,
                                 BriefingArgs, daily_briefing, EmptyArgs as LockArgs, lock_screen, DarkModeArgs, set_dark_mode)
    from app.tools.copilot import InterviewCopilotArgs, interview_copilot_tool
    from app.inbox.triage import InboxTriageArgs, inbox_triage_tool
    from app.voicenotes.service import VoiceNoteArgs, voice_note_tool
    from app.tools.email import SearchEmailArgs, ReadUnreadEmailsArgs, search_email, read_unread_emails
    from app.tools.calendar import SyncCalendarFeedArgs, sync_calendar_feed
    from app.tools.proactive import ProactiveBriefArgs, eod_wrapup_tool
    from app.tools.contacts import (
        SaveContactArgs, FindContactArgs, ScheduleFollowupArgs, ListFollowupsArgs, CompleteFollowupArgs,
        save_contact, find_contact_tool, schedule_followup, list_followups_tool, complete_followup_tool,
    )

    tools_to_reg = [
        ("system_status", "Report battery level, memory, storage space, Wi-Fi, uptime (what: battery, memory, disk, wifi, all)", SystemStatusArgs, system_status, PermissionLevel.SAFE),
        ("convert_currency", "Convert money between currencies using live rates; defaults to Nigerian naira", ConvertCurrencyArgs, convert_currency, PermissionLevel.SAFE),
        ("draft_email", "Open a pre-filled Gmail draft for the user to review; writes the full email text. Never sends.", DraftEmailArgs, draft_email, PermissionLevel.SAFE),
        ("daily_briefing", "Morning/day briefing: date, weather, calendar, open tasks, timers, battery", BriefingArgs, daily_briefing, PermissionLevel.SAFE),
        ("lock_screen", "Lock the computer screen", LockArgs, lock_screen, PermissionLevel.SAFE),
        ("set_dark_mode", "Switch system theme to dark, light, or toggle", DarkModeArgs, set_dark_mode, PermissionLevel.SAFE),
        ("web_answer", "Answer a factual question from the web WITHOUT opening a browser (who/what/when/how much questions, news, facts)", WebAnswerArgs, web_answer, PermissionLevel.SAFE),
        ("cancel_timers", "Stop/cancel active timers and alarms (scope: all, timers, alarms)", CancelTimersArgs, cancel_timers, PermissionLevel.SAFE),
        ("record_meeting", "Start, stop, or check recording a meeting with the Note Taker app (action: start, stop, status)", RecordMeetingArgs, record_meeting, PermissionLevel.SAFE),
        ("suspend_system", "Suspend (sleep) the computer", PowerArgs, suspend_system, PermissionLevel.CONFIRMATION_REQUIRED),
        ("hibernate_system", "Hibernate the computer", PowerArgs, hibernate_system, PermissionLevel.CONFIRMATION_REQUIRED),
        ("open_application", "Open an application by name/alias", OpenApplicationArgs, open_application, PermissionLevel.SAFE),
        ("close_application", "Close an application", CloseApplicationArgs, close_application, PermissionLevel.SAFE),
        ("open_url", "Open a URL in browser", OpenUrlArgs, open_url, PermissionLevel.SAFE),
        ("search_web", "Search web and open browser", SearchWebArgs, search_web, PermissionLevel.SAFE),
        ("search_youtube", "Search YouTube", SearchYouTubeArgs, search_youtube, PermissionLevel.SAFE),
        ("list_files", "List files in directory", ListFilesArgs, list_files, PermissionLevel.SAFE),
        ("search_files", "Search files by pattern", SearchFilesArgs, search_files, PermissionLevel.SAFE),
        ("open_file", "Open file with default app", OpenFileArgs, open_file, PermissionLevel.SAFE),
        ("create_file", "Create a file", CreateFileArgs, create_file, PermissionLevel.CONFIRMATION_REQUIRED),
        ("delete_file", "Delete a file (needs confirm)", DeleteFileArgs, delete_file, PermissionLevel.CONFIRMATION_REQUIRED),
        ("set_volume", "Set system volume", SetVolumeArgs, set_volume, PermissionLevel.SAFE),
        ("media_control", "Media control play/pause/next", MediaControlArgs, media_control, PermissionLevel.SAFE),
        ("window_control", "Close, minimize, maximize, or restore the currently focused window", WindowControlArgs, window_control, PermissionLevel.SAFE),
        ("take_screenshot", "Capture screen", ScreenshotArgs, take_screenshot_tool, PermissionLevel.SAFE),
        ("read_screen", "Read and describe screen using multimodal AI vision", ReadScreenArgs, read_screen_tool, PermissionLevel.SAFE),
        ("get_clipboard", "Read clipboard", EmptyArgs, get_clipboard_tool, PermissionLevel.SAFE),
        ("set_clipboard", "Write clipboard", SetClipboardArgs, set_clipboard_tool, PermissionLevel.SAFE),
        ("get_selected_text", "Get selected text", EmptyArgs, get_selected_text_tool, PermissionLevel.SAFE),
        ("clipboard_history", "Text the user copied earlier: list, search, copy back or paste an item (1 = latest), clear, pause or resume the history", ClipboardHistoryArgs, clipboard_history_tool, PermissionLevel.SAFE),
        ("data_usage", "Internet data used on this PC (today, yesterday, week, month) and by which apps, the data plan for the current network (set, remove, how much is left), and whether the network is metered", DataGuardArgs, data_guard_tool, PermissionLevel.SAFE),
        ("create_reminder", "Create reminder/task", CreateReminderArgs, create_reminder, PermissionLevel.SAFE),
        ("list_reminders", "List reminders", ListRemindersArgs, list_reminders, PermissionLevel.SAFE),
        ("complete_reminder", "Complete reminder", CompleteReminderArgs, complete_reminder, PermissionLevel.SAFE),
        ("send_email", "Send email (needs confirm)", SendEmailArgs, send_email, PermissionLevel.CONFIRMATION_REQUIRED),
        ("dictate_and_type", "Listen to voice and paste/type into active text box", DictateArgs, dictate_and_type, PermissionLevel.SAFE),
        ("send_whatsapp_message", "Send a WhatsApp message to a contact (by name or number)", SendWhatsappArgs, send_whatsapp_message, PermissionLevel.CONFIRMATION_REQUIRED),
        ("whatsapp_call", "Start a WhatsApp audio or video call with a contact", WhatsappCallArgs, whatsapp_call, PermissionLevel.CONFIRMATION_REQUIRED),
        ("whatsapp_read_last_message", "Read the most recent message a WhatsApp contact sent", WhatsappReadArgs, whatsapp_read_last_message, PermissionLevel.SAFE),
        ("whatsapp_setup", "Open the dedicated KAZ WhatsApp window and check whether it is linked/logged in", WhatsappSetupArgs, whatsapp_setup, PermissionLevel.SAFE),
        ("add_calendar_event", "Add event/meeting/reminder to calendar", AddCalendarEventArgs, add_calendar_event, PermissionLevel.SAFE),
        ("get_calendar_events", "Fetch calendar schedule and upcoming meetings for the user", GetCalendarArgs, get_calendar_events, PermissionLevel.SAFE),
        ("clear_calendar_events", "Clear scheduled events from calendar for today or all", ClearCalendarArgs, clear_calendar_events, PermissionLevel.SAFE),
        ("play_spotify", "Play a song, artist, album, or playlist on Spotify", PlaySpotifyArgs, play_spotify, PermissionLevel.SAFE),
        ("add_journal_entry", "Record note/journal entry of plans or thoughts discussed", AddJournalEntryArgs, add_journal_entry, PermissionLevel.SAFE),
        ("search_journal", "Search notes and journal entries by keyword or date", SearchJournalArgs, search_journal_entries, PermissionLevel.SAFE),
        ("interview_copilot", "Start, stop, pause, resume, toggle, or check status of Interview Copilot (live answers from computer audio); action area drags a rectangle and answers from that part of the screen", InterviewCopilotArgs, interview_copilot_tool, PermissionLevel.SAFE),
        ("inbox_triage", "Morning inbox triage: rank what needs an answer and draft replies for approval; never sends", InboxTriageArgs, inbox_triage_tool, PermissionLevel.SAFE),
        ("create_voice_note_task", "Record a short voice note and create a task from it, with a due date when one was stated", VoiceNoteArgs, voice_note_tool, PermissionLevel.SAFE),
        ("search_email", "Search emails by subject, sender, or body", SearchEmailArgs, search_email, PermissionLevel.SAFE),
        ("read_unread_emails", "Read recent unread emails from inbox", ReadUnreadEmailsArgs, read_unread_emails, PermissionLevel.SAFE),
        ("sync_calendar_feed", "Sync events from an ICS or CalDAV calendar feed URL", SyncCalendarFeedArgs, sync_calendar_feed, PermissionLevel.SAFE),
        ("eod_wrapup", "End-of-day wrap-up: completed tasks, open tasks, and tomorrow's first calendar event", ProactiveBriefArgs, eod_wrapup_tool, PermissionLevel.SAFE),
        ("save_contact", "Save or update a contact (name, email, phone, notes)", SaveContactArgs, save_contact, PermissionLevel.SAFE),
        ("find_contact", "Search contacts by name, email, phone, or notes", FindContactArgs, find_contact_tool, PermissionLevel.SAFE),
        ("schedule_followup", "Schedule a follow-up reminder for a contact", ScheduleFollowupArgs, schedule_followup, PermissionLevel.SAFE),
        ("list_followups", "List pending or completed contact follow-ups", ListFollowupsArgs, list_followups_tool, PermissionLevel.SAFE),
        ("complete_followup", "Mark a contact follow-up as completed", CompleteFollowupArgs, complete_followup_tool, PermissionLevel.SAFE),
    ]

    for name, desc, args_cls, fn, perm in tools_to_reg:
        if not reg.get(name):
            reg.register(ToolDefinition(name, desc, args_cls, fn, perm, precheck=POWER_PRECHECKS.get(name)))

_conversation_history: list[dict[str, str]] = []

from app.ai.conversation import ConversationManager
from app.memory.store import MemoryStore
from app.skills.registry import get_skill_registry

conv_mgr = ConversationManager()
mem_store = MemoryStore()

def get_history_context() -> str:
    if not _conversation_history:
        return ""
    user_name = get_config().user_name
    lines = ["Recent Conversation History:"]
    for msg in _conversation_history[-8:]:
        role = user_name if msg["role"] == "user" else "KAZ"
        lines.append(f"{role}: {msg['content']}")
    return "\n".join(lines)

# ---- standby: "shutdown Kaz" / HUD power button. No HUD, no unsolicited messages, until the shortcut is pressed ----
STANDBY_FLAG = DATA_DIR / "standby"   # kaz-ui.service won't start while this exists
_quiet: bool = STANDBY_FLAG.exists()
_hud_hidden: bool = False   # Super+Shift+H privacy toggle: hides the whole HUD window (island + any reply card)

def is_quiet() -> bool:
    return _quiet

_SHUTDOWN_VERBS = r"(?:shut\s?down|shutdown|shut\s?off|turn\s?off|switch\s?off|power\s?off|go\s?(?:off|offline)|go\s+to\s+sleep|stand\s?by)"
# The speech model often mishears "Kaz" ("cars", "cuz", "powers"...).
_KAZ_WORDS = r"(?:kaz|kaaz|cars|cuz|cas|kas|powers|assistant|yourself)"

def _is_shutdown_phrase(low: str) -> bool:
    import re
    low = low.strip().lower()
    return bool(
        re.search(rf"\b{_SHUTDOWN_VERBS}\b.*\b{_KAZ_WORDS}\b", low)
        or re.search(rf"\b{_KAZ_WORDS}\b.*\b{_SHUTDOWN_VERBS}\b", low)
        or re.search(rf"\b(?:shut|turn|switch|power)\s+{_KAZ_WORDS}\s+(?:down|off)\b", low)   # "turn yourself off"
        or re.fullmatch(r"(?:shut\s?down|shutdown|go to sleep)[.!]?", low)
    )

def _systemctl_user(action: str, unit: str) -> None:
    import subprocess
    try:
        subprocess.Popen(["systemctl", "--user", action, unit], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass

def _hud_service(action: str) -> None:
    """Start/stop the HUD: systemd kaz-ui.service on Linux, a child process on Windows."""
    if sys.platform == "win32":
        from app.ui import hud
        hud.start() if action == "start" else hud.stop()
    else:
        _systemctl_user(action, "kaz-ui.service")

async def _wait_for_hud() -> None:
    from app.core.ipc import ipc_exists
    from app.ui.bridge import SOCK_PATH
    for _ in range(50):  # up to ~7s for the HUD to open its socket
        if ipc_exists(SOCK_PATH):
            break
        await asyncio.sleep(0.15)
    await asyncio.sleep(0.4)

async def _enter_standby(tts, cancel_session: bool = False) -> None:
    """Go quiet: remember it on disk, stop the HUD (frees its RAM), mute alerts. Alarms/timers you set still ring."""
    global _quiet
    _quiet = True
    STANDBY_FLAG.parent.mkdir(parents=True, exist_ok=True)
    STANDBY_FLAG.touch()
    try:
        tts.interrupt()
    except Exception:
        pass
    if cancel_session and _session_task and not _session_task.done():
        _session_task.cancel()
    _hud_service("stop")

async def _wake() -> None:
    """Leave standby (the shortcut was pressed): bring the HUD back and restore its timers."""
    global _quiet
    if not _quiet:
        return
    _quiet = False
    STANDBY_FLAG.unlink(missing_ok=True)
    _hud_service("start")
    await _wait_for_hud()
    from app.tools.timer_alarm import resync_hud
    resync_hud()

# ---- approval flow: CONFIRMATION_REQUIRED tools never run until the user says yes ----
_pending_action: dict | None = None
_AFFIRM = ("yes", "yeah", "yep", "yup", "sure", "confirm", "confirmed", "go ahead", "do it", "approve", "approved", "proceed", "okay", "ok", "please do")
_DENY = ("no", "nope", "cancel", "don't", "dont", "do not", "stop", "never mind", "nevermind", "abort", "deny")

_FAREWELLS = {"never mind", "nevermind", "thats all", "that's all", "nothing", "nothing else", "bye", "goodbye", "exit", "quit", "no thanks", "im good", "i'm good"}

def _norm(text: str) -> str:
    import re
    return re.sub(r"[^a-z' ]", "", text.lower()).strip()

def _describe_action(tool: str, args: dict) -> str:
    friendly = {"suspend_system": "suspend your PC", "hibernate_system": "hibernate your PC"}
    if tool in friendly:
        return friendly[tool]
    detail = ", ".join(f"{k}: {v}" for k, v in args.items())
    return f"run {tool.replace('_', ' ')}" + (f" ({detail[:120]})" if detail else "")

async def _ask_confirmation(res: dict, overlay, tts) -> str:
    global _pending_action
    _pending_action = {"tool": res["tool"], "arguments": res.get("arguments", {})}
    summary = _describe_action(res["tool"], _pending_action["arguments"])
    question = f"Do you want me to {summary}? Say yes to confirm."
    print(f"KAZ: {question}")
    _conversation_history.append({"role": "assistant", "content": question})
    conv_mgr.add_message("assistant", question)
    overlay.update("Approval", question)
    await tts.speak(question)
    return question

# ---- WhatsApp disambiguation: "I didn't see that contact, but here's who I do see" ----
_pending_whatsapp: dict | None = None
_ORDINALS = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4, "5th": 4}

def _pick_candidate(said: str, candidates: list[str]) -> str | None:
    import re
    n = _norm(said)
    # Bare number ("2", "number 2"): checked against the ORIGINAL text, since _norm strips digits.
    m = re.search(r"\b([1-9])\b", said)
    if m and 0 <= int(m.group(1)) - 1 < len(candidates):
        return candidates[int(m.group(1)) - 1]
    # Ordinal word ("first", "the second one", ...). Deliberately excludes bare "one"/"two"/"three": in "the second
    # one" the trailing "one" means "candidate", not position 1, and would otherwise always win over "second".
    for word, idx in _ORDINALS.items():
        if word in n and idx < len(candidates):
            return candidates[idx]
    # otherwise: did they just say (part of) one of the names themselves?
    matches = [c for c in candidates if _norm(c) and (_norm(c) in n or n in _norm(c))]
    return matches[0] if len(matches) == 1 else None

async def _resolve_pending_whatsapp(cmd: str, overlay, tts, reg) -> str | None:
    """If KAZ just offered a list of WhatsApp candidates, consume this utterance as a pick. Returns the reply, or
    None if it doesn't look like a pick (the pending offer is then dropped, same as an unrelated reply to a
    confirmation)."""
    global _pending_whatsapp
    if not _pending_whatsapp:
        return None
    pending, _pending_whatsapp = _pending_whatsapp, None
    choice = _pick_candidate(cmd, pending["candidates"])
    if not choice:
        return None  # unrelated request: drop the offer, handle the new command normally
    res = await reg.call(pending["tool"], {"recipient": choice, **pending["arguments"]})
    if res.get("needs_confirmation"):
        return await _ask_confirmation(res, overlay, tts)
    msg = res.get("result", res.get("error", "Done."))
    print(f"KAZ: {msg}")
    _conversation_history.append({"role": "assistant", "content": msg})
    conv_mgr.add_message("assistant", msg)
    overlay.update("Speaking", msg)
    await tts.speak(msg)
    return msg

async def _resolve_pending(cmd: str, overlay, tts, reg) -> str | None:
    """If an action awaits approval, consume this utterance. Returns the reply, or None if not a yes/no."""
    global _pending_action
    if not _pending_action:
        return None
    n = _norm(cmd)
    pending, _pending_action = _pending_action, None
    if any(n == w or n.startswith(w + " ") for w in _AFFIRM):
        res = await reg.call(pending["tool"], pending["arguments"], confirmed=True)
        msg = res.get("result", res.get("error", "Done."))
    elif any(n == w or n.startswith(w + " ") for w in _DENY):
        msg = "Okay, cancelled."
    else:
        return None  # unrelated request: the pending action is dropped, handle the new command normally
    print(f"KAZ: {msg}")
    _conversation_history.append({"role": "assistant", "content": msg})
    conv_mgr.add_message("assistant", msg)
    overlay.update("Speaking", msg)
    await tts.speak(msg)
    return msg

async def process_user_command(cmd: str, overlay, tts, reg, router) -> str:
    import re, json
    from app.desktop.windows import get_active_app, get_window_title

    cmd_clean = cmd.strip()
    if not cmd_clean or conv_mgr.is_no_response_needed(cmd_clean):
        return ""
    low = cmd_clean.lower()

    pending_reply = await _resolve_pending(cmd_clean, overlay, tts, reg)
    if pending_reply is not None:
        return pending_reply
    pending_wa_reply = await _resolve_pending_whatsapp(cmd_clean, overlay, tts, reg)
    if pending_wa_reply is not None:
        return pending_wa_reply

    # Record user message in conversation history & manager
    _conversation_history.append({"role": "user", "content": cmd_clean})
    conv_mgr.add_message("user", cmd_clean)

    user_name = get_config().user_name

    # Memory Persistence Fast Handlers
    if low.startswith("remember that ") or low.startswith("remember this "):
        mem_text = re.sub(r"^remember\s+(?:that|this)\s+", "", cmd_clean, flags=re.IGNORECASE).strip()
        mem_store.add_memory(mem_text, category="user_preference", importance=2)
        resp = f"Got it, {user_name}. I've stored that in persistent memory under {conv_mgr.active_topic}."
        print(f"KAZ: {resp}")
        _conversation_history.append({"role": "assistant", "content": resp})
        conv_mgr.add_message("assistant", resp)
        overlay.update("Speaking", resp)
        await tts.speak(resp)
        return resp
    elif any(k in low for k in ("what do you remember", "show my memories", "search memories")):
        query = re.sub(r"^(?:what do you remember about|show my memories|search memories)\s*", "", cmd_clean, flags=re.IGNORECASE).strip()
        mems = mem_store.search_memories(query or conv_mgr.active_topic, limit=5)
        if mems:
            mem_items = ", ".join(m["content"] for m in mems)
            resp = f"Here is what I remember: {mem_items}."
        else:
            resp = f"I don't have any specific memories saved about that yet, {user_name}."
        print(f"KAZ: {resp}")
        _conversation_history.append({"role": "assistant", "content": resp})
        conv_mgr.add_message("assistant", resp)
        overlay.update("Speaking", resp)
        await tts.speak(resp)
        return resp

    # 1. Wake word / Greeting / Identity
    if low in ("hey kaz", "kaz", "hi kaz", "hello kaz"):
        resp = f"Yes {user_name}? At your service."
        print(f"KAZ: {resp}")
        _conversation_history.append({"role": "assistant", "content": resp})
        overlay.update("Speaking", resp)
        await tts.speak(resp)
        return resp
    elif any(k in low for k in ("who built you", "who made you", "who created you", "who programmed you", "who developed you", "who is your creator")):
        resp = "I'm KAZ, an open-source desktop AI assistant built by TMB."
        print(f"KAZ: {resp}")
        _conversation_history.append({"role": "assistant", "content": resp})
        overlay.update("Speaking", resp)
        await tts.speak(resp)
        return resp
    elif any(k in low for k in ("who are you", "what are you", "introduce yourself")):
        resp = (
            f"I'm KAZ, an open-source desktop AI assistant built by TMB. "
            f"I'm here to help you, {user_name}, with your desktop, apps, web research, tasks, calendar, and more."
        )
        print(f"KAZ: {resp}")
        _conversation_history.append({"role": "assistant", "content": resp})
        overlay.update("Speaking", resp)
        await tts.speak(resp)
        return resp

    if _is_shutdown_phrase(low):
        msg = f"Okay, shutting down. Press {get_config().hotkey_spoken} whenever you need me."
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg)
        await tts.speak(msg)
        await _enter_standby(tts)
        return msg

    # Interview Copilot voice/typed fast handlers
    if "copilot" in low or "interview copilot" in low:
        if any(w in low for w in ("stop", "close", "end", "turn off", "disable", "kill", "exit")):
            action = "stop"
        elif "pause" in low:
            action = "pause"
        elif "resume" in low or "continue" in low:
            action = "resume"
        elif "status" in low:
            action = "status"
        elif any(w in low for w in ("start", "spin up", "launch", "open", "turn on", "enable", "run", "activate")) or low.strip() in ("copilot", "interview copilot"):
            action = "start"
        else:
            action = None
        if action is not None:
            res = await reg.call("interview_copilot", {"action": action})
            msg = res.get("result", res.get("error", f"Interview Copilot {action}."))
            print(f"KAZ: {msg}")
            _conversation_history.append({"role": "assistant", "content": msg})
            conv_mgr.add_message("assistant", msg)
            overlay.update("Speaking" if action != "start" else "Listening", msg)
            await tts.speak(msg)
            return msg

    # Copilot area select: drag a rectangle, KAZ reads what is in it. A deliberate gesture, never
    # called from the transcription hot path.
    if re.search(r"\b(select an area|describe (?:this|that) area|what(?:'s| is) in this area|area select)\b", low):
        question = cmd_clean if re.search(r"\b(what|why|how|which|error|problem)\b", low) else "What is shown here?"
        res = await reg.call("interview_copilot", {"action": "area", "question": question})
        msg = res.get("result", res.get("error", "I couldn't read that area."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        conv_mgr.add_message("assistant", msg)
        overlay.update("Speaking", msg[:120])
        await tts.speak_sentences(msg)
        return msg

    # Clipboard history, before the media shortcut below (which reacts to "pause"/"previous"). Handled here so the
    # copied text is shown on screen and never sent to a cloud model: only the first, text-free line is spoken and kept.
    if get_config().get("clipboard_history.enabled", True):
        from app.tools.clipboard import parse_history_command
        clip_args = parse_history_command(low)
        if clip_args:
            res = await reg.call("clipboard_history", clip_args)
            msg = res.get("result", res.get("error", "I couldn't do that."))
            short = msg.split("\n", 1)[0]
            print(f"KAZ: {msg}")
            _conversation_history.append({"role": "assistant", "content": short})
            from app.ui.overlay import silent_reply
            if isinstance(tts, TypedReplyTTS) or silent_reply.get():   # typed or phone: the reply is read on a screen
                await tts.speak(msg)
            else:
                from app.ui.bridge import send_reply
                send_reply(msg)
                overlay.update("Speaking", short)
                await tts.speak(short)
            return msg

    # Data usage and data plans ("how much data have I used", "set my data plan to 10 GB").
    from app.desktop import data_usage as _data_usage
    if _data_usage.IS_WINDOWS and get_config().get("data_guard.enabled", True):
        from app.tools.data_guard import parse_data_command
        data_args = parse_data_command(low)
        if data_args:
            overlay.update("Thinking", "Checking data usage...")
            res = await reg.call("data_usage", data_args)
            msg = res.get("result", res.get("error", "I couldn't check the data usage."))
            print(f"KAZ: {msg}")
            _conversation_history.append({"role": "assistant", "content": msg})
            overlay.update("Speaking", msg)
            await tts.speak(msg)
            return msg

    # Cancel timers/alarms must be checked before the media shortcut below, which also reacts to "stop".
    if re.search(r"\b(stop|cancel|clear|delete|remove|turn off|dismiss|kill)\b.*\b(alarms?|timers?)\b", low):
        scope = "alarms" if "alarm" in low and "timer" not in low else ("timers" if "timer" in low and "alarm" not in low else "all")
        res = await reg.call("cancel_timers", {"scope": scope})
        msg = res.get("result", res.get("error", "Done."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg)
        await tts.speak(msg)
        return msg

    # Meeting recording must be checked before the media shortcut below, which also reacts to "stop".
    m = re.search(r"\b(start|begin|stop|end|finish|status)\b.*\b(recording|record)\b|\brecord (?:this|the|my|a)? ?(?:meeting|call)\b|\b(?:stop|end|finish) (?:the |this )?meeting\b", low)
    if m and re.search(r"\b(meeting|call|recording|record)\b", low) and not re.search(r"\b(screen|voice memo|dictat)", low):
        action = "stop" if re.search(r"\b(stop|end|finish)\b", low) else ("status" if re.search(r"\b(status|am i recording|is it recording)\b", low) else "start")
        res = await reg.call("record_meeting", {"action": action})
        msg = res.get("result", res.get("error", "I couldn't do that."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg)
        await tts.speak(msg)
        return msg

    # Meeting notes: "summarise the meeting" after a recording has stopped. Uses the most recent
    # folder under the meetings notes dir; if none exists, say so instead of inventing one.
    if re.search(r"\b(notes|summary|summarise|summarize)\b.*\b(meeting|recording)\b", low):
        from pathlib import Path as _Path
        from app.meetings.notes import process_recording, save_notes_markdown, store_notes
        from app.meetings.extract import to_markdown
        notes_dir = _Path(str(get_config().get("meetings.notes_dir", "~/Documents/KAZ Meetings"))).expanduser()
        folders = sorted((p for p in notes_dir.iterdir() if p.is_dir()),
                         key=lambda p: p.stat().st_mtime, reverse=True) if notes_dir.is_dir() else []
        if not folders:
            msg = "I couldn't find a meeting recording to summarise."
        else:
            try:
                notes, _transcript = await process_recording(folders[0])
                path = save_notes_markdown(notes)
                store_notes(notes)
                msg = to_markdown(notes) + f"\nSaved to {path}."
            except Exception as e:
                msg = f"I couldn't make notes from that recording: {e}"
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        conv_mgr.add_message("assistant", msg)
        overlay.update("Speaking", msg[:120])
        await tts.speak_sentences(msg)
        return msg

    # Briefing must be checked before the calendar shortcut below (which also reacts to "my day").
    if re.search(r"\b(briefing|brief me|catch me up|good morning kaz|good morning)\b", low):
        res = await reg.call("daily_briefing", {})
        msg = res.get("result", res.get("error", "I couldn't put a briefing together."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg[:120])
        await tts.speak_sentences(msg)
        return msg

    # Screen shortcuts. The speech model often hears "screenshot" as "skate shots"/"screen shots", so match the variants.
    if re.search(r"\b(screen\s?shots?|skate\s?shots?|scream\s?shots?|print\s?screen|prt\s?sc|picture of (?:my|the) screen|(?:capture|snap) (?:my|the) screen)\b", low):
        area = any(w in low for w in ("area", "region", "select", "part of", "crop", "window"))
        res = await reg.call("take_screenshot", {"mode": "area" if area else "screen"})
        msg = res.get("result", res.get("error", "I couldn't take the screenshot."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg)
        await tts.speak(msg)
        return msg
    if re.search(r"\b(what(?:'s| is) on (?:my|the) screen|read (?:my|the) screen|look at (?:my|the) screen|what am i looking at)\b", low):
        overlay.update("Thinking", "Looking at your screen...")
        res = await reg.call("read_screen", {"query": cmd_clean})
        msg = res.get("result", res.get("error", "I couldn't read the screen."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg[:120])
        await tts.speak_sentences(msg)
        return msg

    # 2. Fast Intent routing (0ms latency on CPU)
    if any(k in low for k in ("continue", "resume", "unpause", "pause", "stop", "skip", "next", "prev", "previous")):
        if any(k in low for k in ("continue", "resume", "unpause")):
            act = "play"
        elif any(k in low for k in ("pause", "stop")):
            act = "pause"
        elif any(k in low for k in ("next", "skip")):
            act = "next"
        elif any(k in low for k in ("previous", "prev", "back")):
            act = "previous"
        else:
            act = "playpause"
        res = await reg.call("media_control", {"action": act})
        msg = res.get("result", res.get("error", f"Resumed playback, {user_name}."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Executing", msg)
        await tts.speak(msg)
        return msg
    elif ("spotify" in low or low.startswith("play ")) and ("play" in low or "listen" in low or "song" in low or "music" in low):
        song = re.sub(r"^(?:open\s+spotify\s+and\s+)?(?:play|listen\s+to)\s+", "", cmd_clean, flags=re.IGNORECASE)
        song = re.sub(r"\s+on\s+spotify$", "", song, flags=re.IGNORECASE)
        song = re.sub(r"^spotify\s+", "", song, flags=re.IGNORECASE)
        song = re.sub(r"^my\s+", "", song, flags=re.IGNORECASE)
        song = re.sub(r"\s+back$", "", song, flags=re.IGNORECASE)
        song = song.strip() or "music"
        res = await reg.call("play_spotify", {"song": song})
        msg = res.get("result", res.get("error", f"Playing {song} on Spotify."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Executing", msg)
        await tts.speak(msg)
        return msg
    from app.tools.calendar import get_calendar_flow, reset_calendar_flow
    cal_flow = get_calendar_flow()

    # Interactive Calendar Flow Step 1: User responds "Yeah, [event]" to add event to empty calendar
    if cal_flow["step"] == 1:
        if any(low.startswith(prefix) for prefix in ("yeah", "yes", "sure", "add", "okay")):
            event_title = re.sub(r"^(?:yeah|yes|sure|okay|add)\s*,?\s*", "", cmd_clean, flags=re.IGNORECASE).strip()
            if not event_title:
                # Bare "yes": don't invent an event. Keep the flow open and ask for the title.
                ask = "Sure. What should I call it?"
                print(f"KAZ: {ask}")
                _conversation_history.append({"role": "assistant", "content": ask})
                overlay.update("Speaking", ask)
                await tts.speak(ask)
                return ask
            ack_msg = "Okay, updating your calendar now."
            print(f"KAZ: {ack_msg}")
            overlay.update("Updating Calendar", ack_msg)
            await tts.speak(ack_msg)

            res = await reg.call("add_calendar_event", {"title": event_title, "start_time": "Pending time"})
            msg = res.get("result", f"Okay, I've currently added {event_title} to your calendar. Would you like me to set up a reminder for it?")
            print(f"KAZ: {msg}")
            _conversation_history.append({"role": "assistant", "content": msg})
            overlay.update("Speaking", msg)
            await tts.speak(msg)
            return msg
        else:
            reset_calendar_flow()

    # Interactive Calendar Flow Step 2: User specifies reminder time ("At 4 PM")
    elif cal_flow["step"] == 2:
        if "at " in low or any(k in low for k in ("pm", "am", "clock", "tomorrow", "today", "reminder")):
            time_str = cmd_clean.strip()
            from app.memory.calendar import CalendarStore
            CalendarStore().update_latest_event_time(time_str)
            reset_calendar_flow()
            msg = f"I've added the time successfully, {user_name}."
            print(f"KAZ: {msg}")
            _conversation_history.append({"role": "assistant", "content": msg})
            overlay.update("Speaking", msg)
            await tts.speak(msg)
            return msg
        else:
            reset_calendar_flow()

    elif any(k in low for k in ("clear my calendar", "clear calendar", "wipe my calendar", "wipe calendar", "delete my calendar", "empty my calendar")):
        scope = "all" if "all" in low else "today"
        res = await reg.call("clear_calendar_events", {"scope": scope})
        msg = res.get("result", res.get("error", "Calendar cleared."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg)
        await tts.speak(msg)
        return msg
    elif any(k in low for k in ("calendar", "schedule", "do today", "have to do", "my day", "events")):
        res = await reg.call("get_calendar_events", {"query": "today"})
        msg = res.get("result", res.get("error", "No events found."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg)
        await tts.speak(msg)
        return msg
    elif low.startswith("open ") and not re.search(
            r"\b(tab|tabs|browser|search|website|web page|webpage|\blink\b|google it|http://|https://|www\.|\.com|\.org|\.net)\b", low):
        # "open <app>" only (e.g. "open brave", "open spotify"). Anything about tabs/searching/links/URLs
        # ("open a new tab and search for ...") falls through to the LLM, which has the actual browser/search tools.
        app_name = re.sub(r"^open\s+", "", cmd_clean, flags=re.IGNORECASE).strip()
        res = await reg.call("open_application", {"application": app_name})
        msg = res.get("result", res.get("error", f"Opening {app_name}..."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Executing", msg)
        await tts.speak(f"Opening {app_name}, {user_name}.")
        return msg
    elif "dictate" in low or "type for me" in low:
        res = await reg.call("dictate_and_type", {"duration": 5})
        msg = res.get("result", "")
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Dictating", msg)
        await tts.speak(f"Dictation complete, {user_name}.")
        return msg
    elif any(k in low for k in ("read my screen", "what is on my screen", "look at my screen", "describe screen", "picture my screen", "screen content")):
        overlay.update("Analyzing Screen", "Capturing screen vision...")
        res = await reg.call("read_screen", {"query": cmd_clean})
        msg = res.get("result", res.get("error", "Analyzed screen."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg[:120])
        await tts.speak(msg)
        return msg
    elif any(k in low for k in ("note down", "journal this", "record this plan", "keep a note", "save to journal", "log this")):
        res = await reg.call("add_journal_entry", {"entry": cmd_clean, "category": "plan"})
        msg = res.get("result", f"Note recorded in journal, {user_name}.")
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Journaled", msg)
        await tts.speak(msg)
        return msg
    elif any(k in low for k in ("what time is it", "what is the time", "tell me the time", "current time", "what's the time")):
        import datetime
        now_str = datetime.datetime.now().strftime("%I:%M %p")
        msg = f"It is currently {now_str}, {user_name}."
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg)
        await tts.speak(msg)
        return msg
    elif any(k in low for k in ("what date is it", "what is today's date", "what is the date", "today's date", "what's today's date")):
        import datetime
        date_str = datetime.datetime.now().strftime("%A, %B %d, %Y")
        msg = f"Today is {date_str}, {user_name}."
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg)
        await tts.speak(msg)
        return msg
    elif any(k in low for k in ("take a voice note", "voice note", "note to self")):
        res = await reg.call("create_voice_note_task", {})
        msg = res.get("result", res.get("error", "I couldn't capture that voice note."))
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Speaking", msg)
        await tts.speak(msg)
        return msg
    elif any(k in low for k in ("remind me", "set a reminder", "create a reminder", "add reminder", "new reminder")):
        title_clean = re.sub(r"^(?:please\s+)?(?:remind\s+me\s+to|remind\s+me|set\s+a\s+reminder\s+to|set\s+a\s+reminder|create\s+a\s+reminder\s+to|add\s+reminder\s+to|add\s+reminder)\s+", "", cmd_clean, flags=re.IGNORECASE).strip()
        res = await reg.call("create_reminder", {"title": title_clean or cmd_clean})
        msg = f"Reminder set: {title_clean or cmd_clean}, {user_name}."
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Reminder Set", msg)
        await tts.speak(msg)
        return msg
    elif any(k in low for k in ("set a timer", "set timer", "create timer", "timer for", "minute timer", "second timer", "hour timer")):
        from app.tools.timer_alarm import set_timer_tool, SetTimerArgs
        dur_clean = re.sub(r"^(?:please\s+)?(?:set\s+a\s+timer\s+for|set\s+a\s+timer|set\s+timer\s+for|set\s+timer|create\s+a\s+timer\s+for|create\s+timer)\s+", "", cmd_clean, flags=re.IGNORECASE).strip()
        ok, msg = await set_timer_tool(SetTimerArgs(duration_str=dur_clean or cmd_clean), tts=tts, overlay=overlay)
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Timer Set" if ok else "Timer Error", msg)
        await tts.speak(msg)
        return msg
    elif any(k in low for k in ("set an alarm", "set alarm", "create alarm", "alarm for", "alarm at")):
        from app.tools.timer_alarm import set_alarm_tool, SetAlarmArgs
        alarm_clean = re.sub(r"^(?:please\s+)?(?:set\s+an\s+alarm\s+for|set\s+an\s+alarm\s+at|set\s+an\s+alarm|set\s+alarm\s+for|set\s+alarm\s+at|set\s+alarm|create\s+alarm)\s+", "", cmd_clean, flags=re.IGNORECASE).strip()
        ok, msg = await set_alarm_tool(SetAlarmArgs(time_str=alarm_clean or cmd_clean), tts=tts, overlay=overlay)
        print(f"KAZ: {msg}")
        _conversation_history.append({"role": "assistant", "content": msg})
        overlay.update("Alarm Set" if ok else "Alarm Error", msg)
        await tts.speak(msg)
        return msg

    # 3. LLM router fallback with friend/advisor persona & memory
    try:
        active = get_active_app()
        wt = get_window_title()
        skill_reg = get_skill_registry()
        tools_schema = skill_reg.get_schemas_for_intent(cmd_clean)
        import datetime
        now_ctx = datetime.datetime.now().strftime("%A, %B %d, %Y at %I:%M %p")

        if re.search(r"\b(?:and then|after that)\b", low) or low.startswith("workflow "):
            from app.agents.workflow import MultiStepRunner
            runner = MultiStepRunner(registry=reg, router=router)
            workflow_res = await runner.run(cmd_clean)
            if workflow_res.get("needs_confirmation"):
                return await _ask_confirmation(workflow_res["pending_confirmation"], overlay, tts)
            if workflow_res.get("steps"):
                final_msg = workflow_res["summary"]
                print(f"KAZ: {final_msg}")
                _conversation_history.append({"role": "assistant", "content": final_msg})
                conv_mgr.add_message("assistant", final_msg)
                overlay.update("Speaking", final_msg[:120])
                await tts.speak_sentences(final_msg)
                return final_msg

        prompt = conv_mgr.build_prompt_context(
            user_input=cmd_clean,
            active_app=active or "Desktop",
            window_title=wt or "Main",
            current_time=now_ctx
        )

        from app.ai.router import classify_tier
        resp = await router.generate_fast(prompt, system="", tools=tools_schema, tier=classify_tier(cmd_clean))

        tool_calls = resp.tool_calls
        if not tool_calls and resp.text:
            text = resp.text.strip()
            cleaned = text
            if cleaned.startswith("```"):
                cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
                cleaned = re.sub(r"\s*```$", "", cleaned)
            json_match = re.search(r"\{.*\}", cleaned, re.DOTALL)
            if json_match:
                try:
                    parsed = json.loads(json_match.group(0))
                    if isinstance(parsed, dict) and ("tool" in parsed or "name" in parsed):
                        if "name" in parsed and "tool" not in parsed:
                            parsed["tool"] = parsed["name"]
                        tool_calls = [parsed]
                except Exception:
                    pass

        if tool_calls:
            results_list = []
            for tc in tool_calls:
                tool_name = tc.get("tool") or tc.get("name")
                args = tc.get("arguments", {})
                print(f"Tool call: {tool_name}({args})")
                res = await reg.call(tool_name, args)
                if res.get("needs_confirmation"):
                    return await _ask_confirmation(res, overlay, tts)
                if res.get("candidates"):
                    global _pending_whatsapp
                    _pending_whatsapp = {"tool": res["pending_tool"], "arguments": res.get("pending_args", {}),
                                          "candidates": res["candidates"]}
                    msg = res.get("result", "I couldn't find that contact.")
                    print(f"KAZ: {msg}")
                    _conversation_history.append({"role": "assistant", "content": msg})
                    conv_mgr.add_message("assistant", msg)
                    overlay.update("Speaking", msg[:120])
                    await tts.speak_sentences(msg)
                    return msg
                res_str = res.get("result", res.get("error", "Executed tool."))
                print(f"Tool result: {res_str}")
                results_list.append(res_str)
            final_msg = "\n".join(results_list)
            _conversation_history.append({"role": "assistant", "content": final_msg})
            conv_mgr.add_message("assistant", final_msg)
            overlay.update("Speaking", final_msg[:120])
            await tts.speak_sentences(final_msg)
            return final_msg
        else:
            final_msg = re.sub(r'^(?:USER(?:\s*\(TMB\))?|TMB|TMB\s*AI|KAZ\s*AI|KAZ|JARVIS|AI)\s*:\s*', '', resp.text, flags=re.IGNORECASE).strip()
            final_msg = re.sub(r'\bUSER(?:\s*\(TMB\))?\s*:\s*.*$', '', final_msg, flags=re.IGNORECASE | re.DOTALL).strip()
            print(f"KAZ: {final_msg}")
            _conversation_history.append({"role": "assistant", "content": final_msg})
            conv_mgr.add_message("assistant", final_msg)
            overlay.update("Speaking", final_msg[:120])
            await tts.speak_sentences(final_msg)
            return final_msg
    except Exception as e:
        err_msg = f"Sorry {user_name}, I encountered an issue: {e}"
        print(f"[AI error: {e}]")
        _conversation_history.append({"role": "assistant", "content": err_msg})
        overlay.update("Error", str(e))
        await tts.speak(err_msg)
        return err_msg

async def handle_start(args):
    cfg = get_config()
    setup_logging(cfg.get("logging.level", "INFO"), cfg.get("logging.file") or str(DATA_DIR / "logs" / "kaz-ai.log"))
    logger = get_logger()
    logger.info("KAZ AI starting...")
    if sys.platform == "win32":
        from app.setup.server import needs_setup
        if needs_setup():   # first run: no keys anywhere and setup never finished or skipped
            print("No API keys yet: opening KAZ setup. KAZ runs on this PC only until you add some.")
            subprocess.Popen(kaz_command("setup"), cwd=str(Path(__file__).resolve().parents[1]),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    from app.tools.registry import get_registry
    reg = get_registry()
    _ensure_tools_registered(reg)
    logger.info(f"Registered tools: {reg.all_names()}")

    import datetime
    from app.ui.overlay import get_overlay
    from app.audio.tts import SpeechSynthesizer
    hour = datetime.datetime.now().hour
    if 0 <= hour < 12:
        time_greeting = "Good morning"
    elif 12 <= hour < 18:
        time_greeting = "Good afternoon"
    else:
        time_greeting = "Good evening"

    from app.audio.sounds import play_sound
    asyncio.create_task(play_sound("startup"))

    user_name = cfg.user_name
    greeting_text = (
        f"{time_greeting}, {user_name}. I'm KAZ, an open-source desktop AI assistant built by TMB. "
        f"Systems are online and ready. How can I assist you today?"
    )
    overlay = get_overlay()
    tts = SpeechSynthesizer()

    if cfg.get("monitor.enabled", True):
        from app.desktop.system_monitor import SystemMonitor
        sys_mon = SystemMonitor(
            posture_mins=cfg.get("monitor.posture_minutes", 45),
            idle_suspend_mins=cfg.get("monitor.idle_suspend_minutes", 0),
            is_busy=lambda: _session_task is not None and not _session_task.done(),
            is_quiet=is_quiet,
        )
        await sys_mon.start(tts=tts, overlay=overlay)

    from app.core.ipc import IS_WINDOWS
    if IS_WINDOWS and not _quiet:  # no systemd kaz-ui.service on Windows: KAZ launches the HUD itself
        from app.ui import hud
        if hud.start():
            await _wait_for_hud()

    if not args.daemon:
        overlay.show("Listening", greeting_text)
        await tts.speak(greeting_text)

    if sys.platform in ("win32", "cygwin"):
        from app.desktop.windows_hotkey import WindowsHotkeyManager
        hm = WindowsHotkeyManager(key=cfg.hotkey)
        msg = f"Win32 global hotkey {cfg.hotkey}"
    else:
        from app.desktop.hotkey import HotkeyManager
        hm = HotkeyManager(key=cfg.hotkey)
        ok, msg = await hm.register()
    logger.info(f"Hotkey: {msg}")

    if args.daemon:
        from app.core import control
        ctx = await _build_context()
        stop = asyncio.Event()
        wake_listener = None

        async def on_command(cmd: str) -> str:
            if cmd == "toggle":
                return await _toggle_session(ctx)
            if cmd == "copilot-toggle":
                if _quiet:
                    await _wake()
                from app.tools.copilot import toggle_copilot
                ok, msg = await toggle_copilot()
                return "ok" if ok else f"error: {msg}"
            if cmd == "settings-get":
                import json as _json
                from app.core.settings_store import load_settings_payload
                return _json.dumps(load_settings_payload())
            if cmd.startswith("settings-save "):
                import json as _json
                from app.core.settings_store import SettingsUpdate, save_settings_payload
                try:
                    data = _json.loads(cmd[14:])
                    saved = save_settings_payload(SettingsUpdate(**data))
                    new_cfg = get_config()
                    if "hotkey.key" in (data.get("config") or {}):
                        # Re-bind on the running platform: GNOME custom keybinding on Linux, Win32 on Windows.
                        if sys.platform in ("win32", "cygwin"):
                            from app.desktop.windows_hotkey import WindowsHotkeyManager
                            _start_windows_hotkey(WindowsHotkeyManager(key=new_cfg.hotkey), ctx)
                        else:
                            from app.desktop.hotkey import HotkeyManager
                            await HotkeyManager(key=new_cfg.hotkey).register()
                    if "wake_word.enabled" in (data.get("config") or {}) or "wake_word.threshold" in (data.get("config") or {}):
                        nonlocal wake_listener
                        if wake_listener is not None:
                            wake_listener.stop()
                            wake_listener = None
                        if new_cfg.get("wake_word.enabled", False):
                            from app.audio.wake_word import WakeWordListener
                            loop = asyncio.get_running_loop()
                            def _on_wake():
                                if _session_task and not _session_task.done():
                                    return
                                asyncio.run_coroutine_threadsafe(_toggle_session(ctx), loop)
                            wake_listener = WakeWordListener(
                                on_wake=_on_wake,
                                model_name=new_cfg.get("wake_word.model_name", "hey_jarvis"),
                                threshold=float(new_cfg.get("wake_word.threshold", 0.5)),
                                cooldown_seconds=float(new_cfg.get("wake_word.cooldown_seconds", 2.5)),
                            )
                            wake_listener.start()
                    return _json.dumps(saved)
                except Exception as e:
                    return _json.dumps({"error": str(e)})
            if cmd == "settings-open":
                from app.ui.bridge import send
                return "ok" if send({"type": "settings", "open": True}) else "no-hud"
            if cmd == "voice-note":
                asyncio.create_task(_capture_voice_note(ctx))
                return "ok"
            if cmd.startswith("text "):
                return await _handle_typed(ctx, cmd[5:].strip())
            if cmd == "ask":
                if _quiet:
                    return "standby"
                from app.ui.bridge import send, send_reply
                text = await _grab_selection()
                if not text:
                    send_reply("Highlight some text first, then press the shortcut again.")
                    return "empty"
                send({"type": "selection", "text": text[:6000]})
                return "ok"
            if cmd.startswith("ask "):
                if _quiet:
                    return "standby"
                import json as _json
                try:
                    payload = _json.loads(cmd[4:])
                except Exception:
                    return "bad-request"
                return await _handle_selection(ctx, payload)
            if cmd == "pair":
                return _remote_server.new_code() if _remote_server else "disabled"
            if cmd.startswith("media "):
                # Island pause/play button. Same verified path as the voice command.
                act = cmd[6:].strip()
                if act not in ("play", "pause", "next", "previous"):
                    return "bad-request"
                if act == "play":
                    from app.desktop.music_watch import resume_last
                    if await resume_last():
                        return "ok"
                res = await ctx.reg.call("media_control", {"action": act})
                return "ok" if "error" not in res else "failed"
            if cmd == "type":
                from app.ui.bridge import send_input_open
                return "ok" if send_input_open() else "no-hud"
            if cmd == "hide-toggle":
                global _hud_hidden
                _hud_hidden = not _hud_hidden
                from app.ui.bridge import send_visibility
                send_visibility(not _hud_hidden)
                return "hidden" if _hud_hidden else "shown"
            if cmd == "shutdown":
                await _enter_standby(ctx.tts, cancel_session=True)
                return "standby"
            if cmd == "wake":
                await _wake()
                return "ok"
            if cmd == "status":
                return "ok stt_loaded=%s standby=%s" % (ctx.stt.loaded, _quiet)
            if cmd == "quit":
                stop.set()
                return "bye"
            return "unknown"

        if sys.platform in ("win32", "cygwin"):
            _start_windows_hotkey(hm, ctx)

        from app.desktop.music_watch import watch as _music_watch
        _music_task = asyncio.create_task(_music_watch(lambda: _quiet))

        async def _on_hold_release():
            # Held Right Ctrl, dragged a selection, let go: same flow as the Super+Shift+E shortcut, just one
            # gesture instead of select-then-press-a-key. A brief settle delay first: releasing the key can land
            # a few milliseconds before the app has finished committing the full drag to the primary selection,
            # and grabbing too early caught only a fragment of what was actually highlighted.
            if _quiet:
                return
            from app.ui.bridge import send
            await asyncio.sleep(0.2)
            text = await _grab_selection()
            if text:
                send({"type": "selection", "text": text[:6000]})

        from app.desktop.key_hold import watch_hold_key
        asyncio.create_task(watch_hold_key(_on_hold_release))

        from app.memory.calendar import watch_calendar_reminders
        asyncio.create_task(watch_calendar_reminders())
        from app.tools.daily import schedule_daily_briefing_push, schedule_watcher_alerts
        asyncio.create_task(schedule_daily_briefing_push())
        asyncio.create_task(schedule_watcher_alerts())
        from app.tools.proactive import watch_proactive_pa
        asyncio.create_task(watch_proactive_pa(tts=ctx.tts, overlay=ctx.overlay, is_quiet=is_quiet))
        if sys.platform in ("win32", "cygwin"):   # both watchers are Windows-only for now
            if cfg.get("clipboard_history.enabled", True):
                from app.desktop.clipboard_watch import watch_clipboard
                from app.tools.clipboard import history_store
                asyncio.create_task(watch_clipboard(history_store()))
            if cfg.get("data_guard.enabled", True):
                from app.tools.data_guard import watch_data_usage
                asyncio.create_task(watch_data_usage(tts=ctx.tts, overlay=ctx.overlay, is_quiet=is_quiet))

        if cfg.get("wake_word.enabled", False):
            from app.audio.wake_word import WakeWordListener
            loop = asyncio.get_running_loop()
            def _on_wake():
                if _session_task and not _session_task.done():
                    return
                asyncio.run_coroutine_threadsafe(_toggle_session(ctx), loop)
            wake_listener = WakeWordListener(
                on_wake=_on_wake,
                model_name=cfg.get("wake_word.model_name", "hey_jarvis"),
                threshold=float(cfg.get("wake_word.threshold", 0.5)),
                cooldown_seconds=float(cfg.get("wake_word.cooldown_seconds", 2.5)),
            )
            wake_listener.start()

        async def _on_suspend():
            # A real suspend freezes the whole process; whatever was mid-flight would otherwise just resume
            # exactly where it left off the instant the lid reopens. Stop it now so there's nothing left to resume.
            try:
                ctx.tts.interrupt()
            except Exception:
                pass
            if _session_task and not _session_task.done():
                _session_task.cancel()
            from app.ui.bridge import send_state
            send_state("idle")

        from app.desktop.suspend_watch import watch_suspend
        asyncio.create_task(watch_suspend(_on_suspend))

        async def janitor():
            idle = cfg.get("speech.stt.unload_after_seconds", 300)
            while True:
                await asyncio.sleep(30)
                if ctx.stt.unload_if_idle(idle):
                    logger.info("STT model unloaded after idle to free RAM")

        server = await control.serve(on_command)
        tray = None
        if sys.platform in ("win32", "cygwin") and cfg.get("tray.enabled", True):
            from app.desktop.tray_windows import Tray
            tray = Tray(asyncio.get_running_loop(), on_command, lambda: _quiet, lambda: _hud_hidden, DATA_DIR / "logs")
            tray.start()
        from app.ui.bridge import send_timer_clear
        send_timer_clear()  # drop stale HUD countdowns, then re-add the ones restored from the database
        from app.tools.timer_alarm import restore_timers
        n_restored = await restore_timers(ctx.tts, ctx.overlay)
        if n_restored:
            logger.info(f"Restored {n_restored} timer(s)/alarm(s) from the database")
        asyncio.create_task(janitor())
        if cfg.get("remote.enabled", True):
            from app.remote.server import RemoteServer

            async def _remote_run(text: str, cap) -> str:
                from app.ui.overlay import silent_reply
                silent_reply.set(True)  # the answer goes to the phone: the laptop island must not announce "Speaking"
                return await process_user_command(text, ctx.overlay, cap, ctx.reg, ctx.router)

            try:
                async def _remote_synth(text: str):
                    import re, tempfile, subprocess as _sp
                    from app.audio.tts import SpeechSynthesizer
                    spoken = re.sub(r"\s+", " ", text).strip()
                    if len(spoken) > 600:
                        spoken = spoken[:600].rsplit(".", 1)[0] + "."
                    with tempfile.TemporaryDirectory(prefix="kaz-tts-") as d:
                        wav, m4a = f"{d}/r.wav", f"{d}/r.m4a"
                        if not await SpeechSynthesizer().synth_wav(spoken, wav):
                            return None
                        if not shutil.which("ffmpeg"):   # e.g. Windows: phones play WAV too, it is just larger
                            return open(wav, "rb").read()
                        r = await asyncio.to_thread(_sp.run, ["ffmpeg", "-loglevel", "error", "-y", "-i", wav, "-c:a", "aac", "-b:a", "48k", m4a])
                        return open(m4a, "rb").read() if r.returncode == 0 else None

                async def _remote_power(action: str) -> bool:
                    if action == "sleep":
                        await _enter_standby(ctx.tts, cancel_session=True)
                    else:
                        await _wake()
                    return True

                async def _remote_media(action: str) -> bool:
                    if action == "play":
                        from app.desktop.music_watch import resume_last
                        if await resume_last():
                            return True
                    res = await ctx.reg.call("media_control", {"action": action})
                    return "error" not in res

                global _remote_server
                _remote = _remote_server = RemoteServer(_remote_run, lambda: _quiet, transcribe=ctx.stt.transcribe, synth=_remote_synth, media=_remote_media, power=_remote_power, port=int(cfg.get("remote.port", 8765)))
                await _remote.start()
            except OSError as e:
                logger.warning("Phone remote not started: %s", e)
        overlay.hide()  # HUD shows its idle capsule
        if sys.platform in ("win32", "cygwin"):
            logger.info(f"KAZ daemon ready. {cfg.hotkey} -> Win32 global hotkey -> control socket.")
        else:
            logger.info("KAZ daemon ready. Super+Space -> `kaz-ai toggle` -> control socket.")
        try:
            await stop.wait()
        finally:
            if wake_listener is not None:
                wake_listener.stop()
            if sys.platform in ("win32", "cygwin"):
                hm.stop()
            if tray is not None:
                tray.stop()
            server.close()
    else:
        print("\nKAZ - Open-Source Desktop AI Assistant (built by TMB) Ready.")
        print(f"Hotkey: {cfg.hotkey} (Windows Key + Spacebar) — {msg}")
        print(f"Tools: {', '.join(reg.all_names())}")
        print(f"KAZ Doctor: kaz-ai doctor")
        print(f"\nFirst milestone commands to try (type and Enter, or speak 'Hey KAZ'):")
        print(f"  - Hey KAZ")
        print(f"  - open_application brave")
        print(f"  - search_web 'React Server Components'")
        print(f"  - get_calendar_events")
        print(f"\nPress Ctrl+C to exit.\n")

        from app.ai.router import get_router
        router = get_router()
        if sys.platform in ("win32", "cygwin"):
            from types import SimpleNamespace
            from app.audio.stt import SpeechRecognizer
            _start_windows_hotkey(hm, SimpleNamespace(reg=reg, overlay=overlay, tts=tts, router=router, stt=SpeechRecognizer()))
        while True:
            try:
                cmd = await asyncio.get_event_loop().run_in_executor(None, lambda: input("kaz-ai> ").strip())
            except (EOFError, KeyboardInterrupt):
                break
            if not cmd:
                continue
            if cmd in ("exit", "quit", "q"):
                break
            low = cmd.lower()
            if low in ("voice", "v"):
                from app.audio.microphone import Microphone
                from app.audio.stt import SpeechRecognizer
                from app.audio.sounds import play_sound
                from app.audio.ducking import duck_spotify, restore_spotify
                import random
                await duck_spotify(duck_level=0.15)
                try:
                    overlay.update("Listening", "Listening...")
                    asyncio.create_task(play_sound("listen"))
                    await asyncio.sleep(0.1)

                    mic = Microphone()
                    wav_path = "/tmp/kaz-ai-voice.wav"
                    has_speech, spoken_wav = await mic.record_with_vad(wav_path, max_duration=8.0)
                    if not has_speech:
                        print("No speech detected.")
                        continue

                    asyncio.create_task(play_sound("transcribing"))
                    overlay.update("Transcribing", "Transcribing voice...")
                    stt = SpeechRecognizer()
                    spoken_cmd = await stt.transcribe(spoken_wav)
                    print(f"Heard: '{spoken_cmd}'")
                    while spoken_cmd and not spoken_cmd.startswith("[STT"):
                        if any(term in spoken_cmd.lower() for term in ("never mind", "nevermind", "that's all", "thats all", "nothing", "stop", "bye", "exit", "quit")):
                            farewell = f"Alright {user_name}, I'm right here whenever you need me."
                            print(f"KAZ: {farewell}")
                            _conversation_history.append({"role": "assistant", "content": farewell})
                            overlay.update("Speaking", farewell)
                            await tts.speak(farewell)
                            break

                        asyncio.create_task(play_sound("complete"))
                        overlay.update("Reasoning", f"Processing: {spoken_cmd}")
                        resp_text = await process_user_command(spoken_cmd, overlay, tts, reg, router)

                        from app.tools.calendar import get_calendar_flow
                        cal_flow = get_calendar_flow()
                        should_continue = (
                            cal_flow["step"] > 0 or
                            (resp_text and resp_text.strip().endswith("?")) or
                            any(phrase in (resp_text or "").lower() for phrase in ("would you like", "anything else", "what about", "shall i", "do you want", "tell me", "let me know"))
                        )

                        if should_continue:
                            print("[KAZ] Conversation flow active - auto-activating microphone for user response...")
                            overlay.update("Listening", "Listening for your response...")
                            asyncio.create_task(play_sound("listen"))
                            has_resp, resp_wav = await mic.record_with_vad(wav_path, max_duration=8.0)
                            if not has_resp:
                                break

                            asyncio.create_task(play_sound("transcribing"))
                            overlay.update("Transcribing", "Transcribing your response...")
                            spoken_cmd = await stt.transcribe(resp_wav)
                            print(f"Auto-mic heard: '{spoken_cmd}'")
                        else:
                            break
                finally:
                    await restore_spotify()
                continue
            await _run_typed_in_terminal(cmd, overlay, tts, reg, router)

        if sys.platform in ("win32", "cygwin"):
            hm.stop()
        overlay.hide()
        logger.info("KAZ AI stopped.")

async def _build_context():
    """Heavy, shareable objects. Built once in the daemon; per-press only in the no-daemon fallback."""
    from types import SimpleNamespace
    from app.tools.registry import get_registry
    from app.ui.overlay import get_overlay
    from app.audio.tts import SpeechSynthesizer
    from app.audio.stt import SpeechRecognizer
    from app.ai.router import get_router
    reg = get_registry()
    _ensure_tools_registered(reg)
    ctx = SimpleNamespace(reg=reg, overlay=get_overlay(), tts=SpeechSynthesizer(),
                          router=get_router(), stt=SpeechRecognizer())
    from app.tools.timer_alarm import set_defaults
    set_defaults(ctx.tts, ctx.overlay)
    return ctx

async def run_voice_session(ctx):
    """One hotkey press: listen -> transcribe -> act/answer, continuing while KAZ asks follow-ups."""
    from app.audio.microphone import Microphone, _default_wav_path
    from app.audio.sounds import play_sound
    from app.audio.ducking import duck_spotify, restore_spotify

    reg, overlay, tts, router = ctx.reg, ctx.overlay, ctx.tts, ctx.router
    user_name = get_config().user_name

    tts.interrupt()  # barge-in: pressing the hotkey while KAZ talks cuts it off
    asyncio.create_task(ctx.stt.warm())  # load the model while the user is still speaking
    await duck_spotify(duck_level=0.15)

    overlay.show("Listening", "Listening...")
    asyncio.create_task(play_sound("listen"))

    mic = Microphone()
    wav_path = _default_wav_path("kaz-ai-toggle-voice.wav")
    try:
        has_speech, spoken_wav = await mic.record_with_vad(wav_path, max_duration=10.0)
        if not has_speech:
            msg = f"I didn't hear anything, {user_name}."
            overlay.update("Error", msg)
            await tts.speak(msg)
            return

        asyncio.create_task(play_sound("transcribing"))
        overlay.update("Transcribing", "Transcribing voice command...")
        stt = ctx.stt
        spoken_cmd = await stt.transcribe(spoken_wav)
        print(f"Hotkey heard: '{spoken_cmd}'")

        while spoken_cmd and not spoken_cmd.startswith("[STT"):
            if _norm(spoken_cmd) in _FAREWELLS:
                farewell = f"Alright {user_name}, I'm right here whenever you need me."
                print(f"KAZ: {farewell}")
                _conversation_history.append({"role": "assistant", "content": farewell})
                overlay.update("Speaking", farewell)
                await tts.speak(farewell)
                break

            asyncio.create_task(play_sound("complete"))
            overlay.update("Reasoning", f"Processing: {spoken_cmd}")
            resp_text = await process_user_command(spoken_cmd, overlay, tts, reg, router)

            # Auto-activate microphone if KAZ asked the user a question or if conversational flow is ongoing
            from app.tools.calendar import get_calendar_flow
            cal_flow = get_calendar_flow()
            should_continue = (
                cal_flow["step"] > 0 or
                (resp_text and resp_text.strip().endswith("?")) or
                any(phrase in (resp_text or "").lower() for phrase in ("would you like", "anything else", "what about", "shall i", "do you want", "tell me", "let me know"))
            )

            if should_continue:
                print("[KAZ] Conversation flow active - auto-activating microphone for user response...")
                overlay.update("Listening", "Listening for your response...")
                asyncio.create_task(play_sound("listen"))
                has_resp, resp_wav = await mic.record_with_vad(wav_path, max_duration=8.0)
                if not has_resp:
                    break

                asyncio.create_task(play_sound("transcribing"))
                overlay.update("Transcribing", "Transcribing your response...")
                spoken_cmd = await stt.transcribe(resp_wav)
                print(f"Auto-mic heard: '{spoken_cmd}'")
            else:
                break
        else:
            if not spoken_cmd or spoken_cmd.startswith("[STT"):
                asyncio.create_task(play_sound("alert"))
                msg = f"I didn't catch that, {user_name}."
                overlay.update("Error", msg)
                await tts.speak(msg)
    except Exception as e:   # a background task: without this the error is only "never retrieved" noise
        get_logger().exception("Voice session failed")
        msg = f"Something went wrong with listening: {e}"
        print(f"KAZ: {msg}")
        overlay.update("Error", msg[:120])
        await asyncio.sleep(3)   # leave the error on the HUD long enough to read
    finally:
        await restore_spotify()
        await asyncio.sleep(1)
        overlay.hide()

# ---- typing to KAZ: HUD keyboard button / `kaz-ai type` shortcut. Same brain and tools as voice ----
class TypedReplyTTS:
    """Stands in for the speaker on typed messages: replies go to the HUD card; spoken only if typing.speak_replies."""
    def __init__(self, inner=None):
        self.inner = inner

    async def speak(self, text: str, **kwargs):
        from app.ui.bridge import send_reply
        send_reply(text)
        if self.inner:
            await self.inner.speak(text, **kwargs)

    async def speak_sentences(self, text: str):
        from app.ui.bridge import send_reply
        send_reply(text)
        if self.inner:
            await self.inner.speak_sentences(text)

    def interrupt(self):
        if self.inner:
            self.inner.interrupt()

class _StdoutTee(io.StringIO):
    """Passes everything printed through to the real stdout while keeping a copy."""
    def __init__(self, real):
        super().__init__()
        self.real = real

    def write(self, s):
        self.real.write(s)
        return super().write(s)

    def flush(self):
        self.real.flush()

async def _run_typed_in_terminal(cmd: str, overlay, tts, reg, router) -> None:
    """Typed text at the kaz-ai> prompt takes the same path as HUD typing. Some handlers print their own
    "KAZ:" line and others only speak, so the reply is printed here unless the handler already did."""
    import contextlib
    tee = _StdoutTee(sys.stdout)
    typed_tts = TypedReplyTTS(tts if get_config().get("typing.speak_replies", False) else None)
    try:
        with contextlib.redirect_stdout(tee):
            resp = await process_user_command(cmd, overlay, typed_tts, reg, router)
    except Exception as e:
        get_logger().exception("Typed command failed")
        resp = f"Sorry, something went wrong: {e}"
    if resp and f"KAZ: {resp}" not in tee.getvalue():
        print(f"KAZ: {resp}")

_text_task: asyncio.Task | None = None
_remote_server = None

async def _capture_voice_note(ctx) -> None:
    """Super+N: record a voice note, make a task from it, speak the result.

    Runs in the background: the hotkey command returns at once, and the
    recording itself takes up to the configured max duration.
    """
    from app.voicenotes.service import capture_voice_note
    try:
        task = await capture_voice_note()
        msg = f"Task added: {task['title']}, due {task['due_at'] or 'no due date'}."
    except Exception as e:
        msg = f"I couldn't capture that voice note: {e}"
    print(f"KAZ: {msg}")
    ctx.overlay.update("Speaking", msg)
    await ctx.tts.speak(msg)


async def _handle_typed(ctx, msg: str) -> str:
    global _text_task
    if _quiet:
        return "standby"
    if _text_task and not _text_task.done():
        return "busy"
    cfg = get_config()
    tts = TypedReplyTTS(ctx.tts if cfg.get("typing.speak_replies", False) else None)

    async def run():
        from app.ui.bridge import send_reply
        from app.ui.overlay import silent_reply
        silent_reply.set(not cfg.get("typing.speak_replies", False))
        ctx.overlay.update("Thinking", msg[:80])
        try:
            await process_user_command(msg, ctx.overlay, tts, ctx.reg, ctx.router)
        except Exception as e:  # never leave the island stuck on "Thinking"
            send_reply(f"Sorry, something went wrong: {e}")
            ctx.overlay.update("Error", "Something went wrong")

    _text_task = asyncio.create_task(run())
    return "ok"

# ---- Ask KAZ about highlighted text: Super+Shift+E -> `kaz-ai ask` -> grabs your selection -> island panel ----
SELECTION_SYSTEM = ("You are KAZ, an open-source desktop AI assistant built by TMB, helping the user with text they highlighted on their screen. Reply in plain text only: no markdown, "
                    "no bullet symbols, no emojis. Be clear and concise, at most 5 short sentences. If you are not sure, say so.")

async def _grab_selection() -> str:
    """The text currently highlighted anywhere. Ctrl+C + comparing the clipboard before/after is the reliable,
    cross-app method, and is tried FIRST: checked live, GNOME's Wayland "primary selection" (old X11-style
    highlight-to-copy, no explicit Ctrl+C) sits there unchanged no matter what gets freshly highlighted in Brave —
    Chromium-based browsers don't implement it for page text — so trusting it as a first guess returns stale
    leftover content instead of what was actually just selected. Primary selection is now only a last resort, for
    the few apps that support it but for some reason don't respond to a simulated Ctrl+C."""
    import subprocess

    def run(cmd: list[str], **kw) -> str:
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=2, **kw).stdout.strip()
        except Exception:
            return ""

    if sys.platform == "win32":
        from app.desktop.clipboard import copy_selection_windows
        return await copy_selection_windows()

    if shutil.which("wl-paste") and shutil.which("ydotool"):
        from app.desktop.screenshot import _ydotool
        before = run(["wl-paste", "-n"])
        ok, _ = _ydotool("29:1", "46:1", "46:0", "29:0")  # Ctrl+C
        if ok:
            await asyncio.sleep(0.35)
            copied = run(["wl-paste", "-n"])
            if copied and copied != before:
                if before:   # put TMB's own previous clipboard back so this never clobbers it
                    subprocess.run(["wl-copy"], input=before.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return copied

    for cmd in (["wl-paste", "-p", "-n"], ["xclip", "-selection", "primary", "-o"]):
        if shutil.which(cmd[0]):
            text = run(cmd)
            if text:
                return text
    return ""

_selection_task: asyncio.Task | None = None

async def _handle_selection(ctx, payload: dict) -> str:
    """Run explain / search / summarize / a custom question about highlighted text; the answer goes to the island card."""
    global _selection_task
    from app.ui.bridge import send_reply
    mode = str(payload.get("mode") or "explain")
    text = str(payload.get("text") or "").strip()
    question = str(payload.get("question") or "").strip()
    if not text:
        return "empty"
    if _selection_task and not _selection_task.done():
        return "busy"

    async def run():
        from app.ui.overlay import silent_reply
        silent_reply.set(not get_config().get("typing.speak_replies", False))
        ctx.overlay.update("Thinking", {"search": "Searching...", "summarize": "Summarizing...", "ask": question[:60]}.get(mode, "Explaining..."))
        try:
            if mode == "search":
                from app.tools.browser import search_web, SearchWebArgs
                res = await search_web(SearchWebArgs(query=" ".join(text.split())[:150], open_browser=True))
                answer = res["result"]
            else:
                instruction = {
                    "explain": "Explain this text in simple, clear language. If it is code or an error message, say what it means and how to fix it.",
                    "summarize": "Summarize this text in 2 or 3 short sentences.",
                    "ask": f"Answer this question about the text: {question}",
                }.get(mode, "Explain this text simply.")
                resp = await ctx.router.generate_fast(f'{instruction}\n\nText:\n"""\n{text[:5000]}\n"""',
                                                      system=SELECTION_SYSTEM, max_tokens=350)
                answer = resp.text.strip() or "I couldn't come up with an answer for that."
            send_reply(answer)
            ctx.overlay.update("Speaking", answer[:120])
            if get_config().get("typing.speak_replies", False):
                await ctx.tts.speak_sentences(answer)
        except Exception as e:
            send_reply(f"Sorry, something went wrong: {e}")
            ctx.overlay.update("Error", "Something went wrong")

    _selection_task = asyncio.create_task(run())
    return "ok"

_session_task: asyncio.Task | None = None

def _start_windows_hotkey(hm, ctx) -> None:
    """Each Win32 hotkey press toggles a voice session. The callback runs on the hotkey thread, so the
    event loop is captured here, on the loop's own thread."""
    loop = asyncio.get_running_loop()
    hm.on_trigger(lambda: asyncio.run_coroutine_threadsafe(_toggle_session(ctx), loop))
    hm.start()

async def _toggle_session(ctx) -> str:
    global _session_task
    if _quiet and not (_session_task and not _session_task.done()):
        # Waking takes a few seconds (the HUD has to start). Reply to the shortcut immediately and finish in the
        # background; otherwise `kaz-ai toggle` times out and would think no daemon is running.
        async def _wake_then_listen():
            await _wake()
            await run_voice_session(ctx)
        _session_task = asyncio.create_task(_wake_then_listen())
        return "waking"
    if _session_task and not _session_task.done():
        _session_task.cancel()
        ctx.tts.interrupt()
        return "stopped"
    _session_task = asyncio.create_task(run_voice_session(ctx))
    return "started"

async def handle_toggle():
    """Hotkey entry point. Signals the daemon (starting it if needed) instead of loading everything per press."""
    from app.core.control import send_command, spawn_daemon, wait_for_daemon
    if send_command("toggle") is not None:
        return
    spawn_daemon()
    if await wait_for_daemon(25) and send_command("toggle") is not None:
        return
    # Last resort: run this one session in-process so the hotkey is never dead.
    await run_voice_session(await _build_context())

def main():
    if FROZEN and sys.stdout is None:
        # The windowed KAZ.exe has no console. Its output, including native libraries' (file descriptors 1 and 2) and
        # crash tracebacks, goes to logs/console.log, so a process that dies still says why.
        import faulthandler
        log_dir = DATA_DIR / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        out = open(log_dir / "console.log", "a", encoding="utf-8", buffering=1)
        os.dup2(out.fileno(), 1)
        os.dup2(out.fileno(), 2)
        sys.stdout = sys.stderr = out
        faulthandler.enable(out)
    for stream in (sys.stdout, sys.stderr):   # redirected output on Windows defaults to cp1252, which can't print ✓
        if not stream.isatty() and (stream.encoding or "").lower() != "utf-8" and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if len(sys.argv) > 2 and sys.argv[1] == "--module":   # `KAZ.exe --module <module> ...`, see app/core/launch.py
        import runpy
        sys.argv = [sys.argv[2], *sys.argv[3:]]
        runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
        return
    try:
        _main_impl()
    except (KeyboardInterrupt, SystemExit):
        print("\nKAZ stopped.")

def _print_remote_pairing():
    """Print the link that pairs a phone with KAZ (token stays in the URL fragment, never sent over the network)."""
    import shutil, subprocess
    from app.remote import tailscale
    from app.remote.server import get_token
    port = get_config().get("remote.port", 8765)
    host = tailscale.status()["host"]
    if not host:
        print("Tailscale isn't set up on this laptop yet:")
        if sys.platform == "win32":
            print("  install Tailscale for Windows from https://tailscale.com/download/windows and sign in")
        else:
            print("  sudo dnf install tailscale && sudo systemctl enable --now tailscaled && sudo tailscale up")
        print("then install Tailscale on your phone and sign in with the same account. Run this command again after.")
        return
    serve = f"tailscale serve --bg --https=443 localhost:{port}"
    print("One-time: expose KAZ to your private network only (HTTPS, tailnet-only):")
    print(f"  {serve}   (in a terminal opened as administrator)\n" if sys.platform == "win32" else f"  sudo {serve}\n")
    print("Open this on your phone (it contains your private pairing key; don't share it):")
    print(f"  https://{host}/#t={get_token()}")
    if sys.platform == "win32":
        print("Or run kaz-ai pair for a window that sets this up and shows a QR code.")
    if shutil.which("qrencode"):
        subprocess.run(["qrencode", "-t", "ANSIUTF8", f"https://{host}/#t={get_token()}"])

def _main_impl():
    parser = argparse.ArgumentParser(prog="kaz-ai", description="KAZ AI — Local Linux Assistant")
    sub = parser.add_subparsers(dest="cmd")

    p_start = sub.add_parser("start", help="Start assistant")
    p_start.add_argument("--daemon", action="store_true", help="Run as daemon (systemd)")

    p_stop = sub.add_parser("stop", help="Stop assistant")
    p_status = sub.add_parser("status", help="Status")
    p_doctor = sub.add_parser("doctor", help="Run diagnostics")
    p_config = sub.add_parser("config", help="Show config")
    p_config.add_argument("--show", action="store_true", help="Show config yaml")
    p_config.add_argument("--path", action="store_true", help="Show paths")

    p_remote = sub.add_parser("remote", help="Show the phone pairing link, or a one-time code with --code")
    p_remote.add_argument("--code", action="store_true", help="Print a 6-digit one-time code to pair the phone's home-screen app")
    sub.add_parser("setup", help="Open the setup window: your name and API keys (Windows)")
    sub.add_parser("pair", help="Open the window that pairs a phone with KAZ: Tailscale checks and a QR code (Windows)")
    sub.add_parser("settings", help="Open the KAZ Settings Web UI in your browser")
    sub.add_parser("hide", help="Toggle hiding the HUD island (Super+Shift+H)")
    sub.add_parser("test-microphone", help="Test mic")
    sub.add_parser("test-model", help="Test Ollama model")
    sub.add_parser("test-hotkey", help="Test hotkey")
    sub.add_parser("toggle", help="Toggle assistant (for hotkey manual setup)")
    sub.add_parser("copilot-toggle", help="Toggle Interview Copilot (bound to Super+I / Win+I)")
    sub.add_parser("voice-note", help="Record a voice note and create a task (bound to Super+N)")
    sub.add_parser("type", help="Open the typing box in the HUD (bind this to a shortcut)")
    sub.add_parser("ask", help="Ask KAZ about the text you highlighted (bind this to a shortcut)")

    sub.add_parser("benchmark-stt", help="Benchmark STT model latency, CPU, RAM & RTF")
    sub.add_parser("audio-test", help="Test microphone levels, noise floor, and PipeWire status")
    sub.add_parser("voice-debug", help="Debug VAD start/stop, STT latency, CPU & RAM")
    sub.add_parser("screen-test", help="Test Wayland screen capture and portal permission")

    args = parser.parse_args()

    if not args.cmd:
        print("KAZ AI — no command given. Running doctor...\n")
        asyncio.run(run_doctor())
        parser.print_help()
        return

    if args.cmd == "doctor":
        asyncio.run(run_doctor())
    elif args.cmd == "config":
        handle_config(args)
    elif args.cmd == "test-microphone":
        asyncio.run(handle_test_microphone())
    elif args.cmd == "test-model":
        asyncio.run(handle_test_model())
    elif args.cmd == "test-hotkey":
        asyncio.run(handle_test_hotkey())
    elif args.cmd == "benchmark-stt":
        from app.audio.diagnostics import run_stt_benchmark
        asyncio.run(run_stt_benchmark())
    elif args.cmd == "audio-test":
        from app.audio.diagnostics import run_audio_test
        asyncio.run(run_audio_test())
    elif args.cmd == "voice-debug":
        from app.audio.diagnostics import run_voice_debug
        asyncio.run(run_voice_debug())
    elif args.cmd == "screen-test":
        from app.audio.diagnostics import run_screen_test
        asyncio.run(run_screen_test())
    elif args.cmd == "status":
        from app.audio.diagnostics import run_status_display
        asyncio.run(run_status_display())
    elif args.cmd == "start":
        asyncio.run(handle_start(args))
    elif args.cmd == "setup":
        if sys.platform != "win32":
            print("The setup window is Windows only for now; put your keys in .env (see .env.example).")
        else:
            from app.setup.server import run_setup
            asyncio.run(run_setup())
    elif args.cmd == "pair":
        if sys.platform != "win32":
            print("The pairing window is Windows only for now; run kaz-ai remote for the pairing link.")
        else:
            from app.setup.server import run_setup
            asyncio.run(run_setup("pair"))
    elif args.cmd == "toggle":
        asyncio.run(handle_toggle())
    elif args.cmd == "copilot-toggle":
        from app.core.control import send_command
        reply = send_command("copilot-toggle", timeout=5.0)
        if reply is None:
            print("KAZ isn't running. " + ("Run kaz-ai start --daemon to start it." if sys.platform == "win32" else "Press Super+Space once to start it."))
        else:
            print(reply)
    elif args.cmd == "voice-note":
        from app.core.control import send_command
        reply = send_command("voice-note", timeout=5.0)
        if reply is None:
            print("KAZ isn't running. " + ("Run kaz-ai start --daemon to start it." if sys.platform == "win32" else "Press Super+Space once to start it."))
        else:
            print("Listening for your voice note...")
    elif args.cmd == "ask":
        from app.core.control import send_command
        reply = send_command("ask", timeout=6.0)
        if reply is None:
            print("KAZ isn't running. " + ("Run kaz-ai start --daemon to start it." if sys.platform == "win32" else "Press Super+Space once to start it."))
        elif reply == "empty":
            print("Nothing highlighted.")
    elif args.cmd == "remote" and args.code:
        from app.core.control import send_command
        reply = send_command("pair")
        print(f"Pairing code (valid 5 minutes, one use): {reply}" if reply and reply.isdigit() else "KAZ isn't running or the phone remote is off.")
    elif args.cmd == "remote":
        _print_remote_pairing()
    elif args.cmd == "settings":
        from app.core.control import send_command
        reply = send_command("settings-open", timeout=3.0)
        if reply == "ok":
            print("Opened Settings dropdown in KAZ HUD.")
        else:
            from app.core.settings_store import ENV_PATH
            from app.core.config import USER_CONFIG
            print(f"KAZ HUD isn't running. User config: {USER_CONFIG} | Secrets: {ENV_PATH}")
    elif args.cmd == "type":
        from app.core.control import send_command
        reply = send_command("type")
        if reply is None:
            print("KAZ isn't running. " + ("Run kaz-ai start --daemon to start it." if sys.platform == "win32" else "Press Super+Space once to start it."))
        elif reply == "no-hud":
            print("The KAZ island isn't running (standby?). Press Super+Space to wake KAZ.")
    elif args.cmd == "hide":
        from app.core.control import send_command
        reply = send_command("hide-toggle")
        if reply is None:
            print("KAZ isn't running.")
        else:
            print("HUD hidden." if reply == "hidden" else "HUD shown.")
    elif args.cmd == "stop" and sys.platform == "win32":
        # No pkill on Windows: ask the daemon to quit over its control pipe (its HUD closes with it).
        from app.core.control import send_command
        print("Stopped the KAZ daemon." if send_command("quit") else
              "No KAZ daemon is running. A terminal session stops with 'exit' or Ctrl+C.")
    elif args.cmd == "stop":
        try:
            subprocess.run(["pkill", "-f", "kaz-ai start"], check=False)
            print("Stopped kaz-ai (if running).")
        except Exception as e:
            print(e)
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
