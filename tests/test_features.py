"""Tests for audio ducking, journaling, system monitor, and screen vision."""
import pytest
import datetime
from pathlib import Path
from app.audio.ducking import is_spotify_playing, get_spotify_volume, AudioDucker
from app.memory.journal import AddJournalEntryArgs, SearchJournalArgs, add_journal_entry, search_journal_entries
from app.desktop.system_monitor import get_battery_info, get_network_state

def test_audio_ducking():
    is_playing = is_spotify_playing()
    assert isinstance(is_playing, bool)
    vol = get_spotify_volume()
    assert isinstance(vol, float)
    ducker = AudioDucker(duck_level=0.15)
    ducker.duck()
    ducker.restore()

@pytest.mark.asyncio
async def test_journal_entry():
    res = await add_journal_entry(AddJournalEntryArgs(entry="Testing journal entry for Kaz AI", category="test"))
    assert res[0] is True

    search_res = await search_journal_entries(SearchJournalArgs(query="Testing journal"))
    assert search_res[0] is True
    assert "Testing journal" in search_res[1]

def test_system_monitor_helpers():
    cap, stat = get_battery_info()
    assert 0 <= cap <= 100
    assert isinstance(stat, str)

    net = get_network_state()
    assert net in ("online", "offline")

def test_screen_glow():
    from app.ui.screen_glow import ScreenGlowManager
    mgr = ScreenGlowManager()
    mgr.show_glow("Listening")
    mgr.show_glow("Speaking")
    mgr.hide_glow()

@pytest.mark.asyncio
async def test_clear_calendar():
    from app.tools.calendar import add_calendar_event, clear_calendar_events, AddCalendarEventArgs, ClearCalendarArgs
    await add_calendar_event(AddCalendarEventArgs(title="Test Meeting", start_time="Today at 5 PM"))
    ok, msg = await clear_calendar_events(ClearCalendarArgs(scope="today"))
    assert ok is True
    assert "cleared your calendar for today" in msg

def test_time_and_date_helpers():
    now_str = datetime.datetime.now().strftime("%I:%M %p")
    date_str = datetime.datetime.now().strftime("%A, %B %d, %Y")
    assert len(now_str) > 0
    assert len(date_str) > 0

@pytest.mark.asyncio
async def test_take_screenshot(tmp_path, monkeypatch):
    """Mocked: the real tool would capture the live screen and overwrite the clipboard."""
    import app.tools.screen as screen
    shot_dir = tmp_path / "shot"
    shot_dir.mkdir()
    png = shot_dir / "screen.png"
    png.write_bytes(b"\x89PNG fake")
    copied = []

    async def no_shell():
        return False, "keyboard helper unavailable"   # force the backup path in this test

    async def fake_capture():
        return True, str(png)
    monkeypatch.setattr(screen, "shell_screenshot", no_shell)
    monkeypatch.setattr(screen, "capture_screen", fake_capture)
    monkeypatch.setattr(screen, "save_to_pictures", lambda p: tmp_path / "saved.png")
    monkeypatch.setattr(screen, "copy_image_to_clipboard", lambda p: copied.append(str(p)) or True)

    monkeypatch.setattr(screen.sys, "platform", "linux")   # the GNOME path; Windows has its own test
    ok, msg = await screen.take_screenshot_tool(screen.ScreenshotArgs())
    assert ok is True and "clipboard" in msg
    assert copied and not shot_dir.exists()  # temp capture is deleted after use

@pytest.mark.asyncio
async def test_screenshot_prefers_gnome_shortcut(monkeypatch):
    import app.tools.screen as screen
    async def shell_ok():
        return True, "/tmp/x.png"
    async def must_not_run():
        raise AssertionError("backup capture should not run when the GNOME shortcut worked")
    monkeypatch.setattr(screen, "shell_screenshot", shell_ok)
    monkeypatch.setattr(screen, "capture_screen", must_not_run)
    monkeypatch.setattr(screen.sys, "platform", "linux")   # the GNOME path; Windows has its own test
    ok, msg = await screen.take_screenshot_tool(screen.ScreenshotArgs())
    assert ok and "clipboard" in msg
