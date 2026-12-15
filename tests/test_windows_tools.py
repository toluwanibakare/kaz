"""Windows tool ports. Anything with a side effect (volume, theme, keys, launching apps) is faked, so the
suite never changes the machine; read-only probes (memory, uptime, battery) run for real."""
from __future__ import annotations

import ctypes
import sys
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows tool paths")


class Recorder:
    def __init__(self, result=(True, "ok")):
        self.calls, self.result = [], result

    async def __call__(self, *a):
        self.calls.append(a)
        return self.result


@pytest.fixture
def adapter(monkeypatch):
    fake = SimpleNamespace(set_volume=Recorder(), media_control=Recorder(), lock_screen=Recorder(),
                           notify=lambda *a: fake.notified.append(a), notified=[])
    monkeypatch.setattr("app.platform.get_platform_adapter", lambda: fake)
    return fake


# ---- volume and media
@pytest.mark.parametrize("change,level,expected", [("up", 40, (5, "up")), ("down", 0, (5, "down")),
                                                   ("set", 30, (30, "set")), ("mute", 0, (0, "mute"))])
async def test_volume_tool_uses_adapter_with_5_percent_steps(adapter, change, level, expected):
    from app.tools.media import SetVolumeArgs, set_volume

    await set_volume(SetVolumeArgs(level=level, change=change))
    assert adapter.set_volume.calls == [expected]


class FakeEndpoint:
    def __init__(self, level):
        self.level, self.muted = level, None

    def GetMasterVolumeLevelScalar(self):
        return self.level

    def SetMasterVolumeLevelScalar(self, v, ctx):
        self.level = v

    def SetMute(self, on, ctx):
        self.muted = on


@pytest.mark.parametrize("start,change,level,end", [(0.5, "set", 30, 0.30), (0.98, "up", 5, 1.0),
                                                    (0.02, "down", 5, 0.0), (0.5, "up", 5, 0.55)])
async def test_adapter_volume_uses_current_pycaw_api_and_clamps(monkeypatch, start, change, level, end):
    from pycaw import pycaw
    from app.platform.windows import WindowsAdapter

    ep = FakeEndpoint(start)
    monkeypatch.setattr(pycaw.AudioUtilities, "GetSpeakers", staticmethod(lambda: SimpleNamespace(EndpointVolume=ep)))
    ok, _ = await WindowsAdapter.set_volume(None, level, change)
    assert ok and ep.level == pytest.approx(end)


async def test_adapter_mute_and_unmute(monkeypatch):
    from pycaw import pycaw
    from app.platform.windows import WindowsAdapter

    ep = FakeEndpoint(0.5)
    monkeypatch.setattr(pycaw.AudioUtilities, "GetSpeakers", staticmethod(lambda: SimpleNamespace(EndpointVolume=ep)))
    assert (await WindowsAdapter.set_volume(None, 0, "mute"))[0] and ep.muted is True
    assert (await WindowsAdapter.set_volume(None, 0, "unmute"))[0] and ep.muted is False


@pytest.mark.parametrize("action,key", [("resume", "play"), ("pause", "pause"), ("skip", "next"), ("back", "previous")])
async def test_media_tool_sends_matching_media_key(adapter, action, key):
    from app.tools.media import MediaControlArgs, media_control

    ok, _ = await media_control(MediaControlArgs(action=action))
    assert ok and adapter.media_control.calls == [(key,)]


async def test_adapter_media_control_is_no_longer_reported_unimplemented(monkeypatch):
    import win32api
    from app.platform.windows import WindowsAdapter

    sent = []
    monkeypatch.setattr(win32api, "keybd_event", lambda vk, scan, flags, extra: sent.append((vk, flags)))
    ok, _ = await WindowsAdapter.media_control(None, "next")
    assert ok and sent[0][0] == 0xB0


# ---- lock, theme, status
async def test_lock_screen_uses_adapter(adapter):
    from app.tools.daily import EmptyArgs, lock_screen

    assert (await lock_screen(EmptyArgs()))[0] and adapter.lock_screen.calls == [()]


class FakeKey:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.mark.parametrize("mode,current_light,want", [("dark", 1, 0), ("light", 0, 1), ("toggle", 1, 0), ("toggle", 0, 1)])
async def test_dark_mode_writes_both_registry_values_and_broadcasts(monkeypatch, mode, current_light, want):
    from app.tools import daily

    written, broadcast = {}, []
    fake_winreg = SimpleNamespace(HKEY_CURRENT_USER=1, KEY_READ=1, KEY_SET_VALUE=2, REG_DWORD=4,
                                  OpenKey=lambda *a: FakeKey(),
                                  QueryValueEx=lambda key, name: (current_light, 4),
                                  SetValueEx=lambda key, name, r, t, v: written.update({name: v}))
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(
        SendMessageTimeoutW=lambda *a: broadcast.append(a[3]))))
    ok, _ = await daily.set_dark_mode(daily.DarkModeArgs(mode=mode))
    assert ok and written == {"AppsUseLightTheme": want, "SystemUsesLightTheme": want}
    assert broadcast == ["ImmersiveColorSet"]


def test_netsh_ssid_parsing_skips_bssid():
    from app.tools.daily import parse_netsh_ssid

    out = "    Name                   : Wi-Fi\n    State                  : connected\n" \
          "    SSID                   : Home Net 5G\n    BSSID                  : aa:bb:cc:dd:ee:ff\n"
    assert parse_netsh_ssid(out) == "Home Net 5G"
    assert parse_netsh_ssid("    State : disconnected\n") is None


def test_status_probes_read_this_machine():
    from app.desktop.system_monitor import get_battery_info, get_idle_seconds
    from app.tools.daily import _meminfo, _uptime

    total, avail = _meminfo()
    assert 0 < avail <= total < 4096
    assert "minutes" in _uptime()
    cap, stat = get_battery_info()
    assert 0 <= cap <= 100 and stat in ("Charging", "Discharging", "Full")
    assert get_idle_seconds() >= 0


# ---- files, sounds, notifications
async def test_open_file_uses_default_app(monkeypatch, tmp_path):
    from app.tools import filesystem

    f = tmp_path / "notes.txt"
    f.write_text("x")
    opened = []
    monkeypatch.setattr(filesystem.os, "startfile", opened.append, raising=False)
    assert (await filesystem.open_file(filesystem.OpenFileArgs(path=str(f))))[0]
    assert opened == [str(f)]


def test_play_wav_windows_is_async(monkeypatch):
    import winsound
    from app.audio import sounds

    played = []
    monkeypatch.setattr(winsound, "PlaySound", lambda path, flags: played.append((path, flags)))
    assert sounds.play_wav_windows("complete")
    assert played[0][0].endswith("complete.wav") and played[0][1] & winsound.SND_ASYNC
    assert not sounds.play_wav_windows("no-such-sound")


def test_desktop_toast_goes_to_windows_adapter(adapter, monkeypatch):
    from app.desktop import notifications

    monkeypatch.setattr("app.core.config.get_config", lambda: SimpleNamespace(get=lambda k, d=None: True))
    monkeypatch.setattr("app.ui.bridge.send_state", lambda *a: True)
    notifications.notify("Reminder", "Stand up")
    assert adapter.notified == [("Reminder", "Stand up", "normal")]


async def test_dictation_pastes_with_ctrl_v(monkeypatch):
    from app.tools import dictation

    class Mic:
        async def check_available(self): return True, ""
        async def start_recording(self, path, max_duration): return None
        async def stop_recording(self, proc): pass

    class STT:
        async def transcribe(self, path): return "hello world"

    keys, clip = [], []
    monkeypatch.setattr(dictation, "Microphone", Mic)
    monkeypatch.setattr(dictation, "SpeechRecognizer", STT)
    monkeypatch.setattr(dictation, "set_clipboard", clip.append)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(keybd_event=lambda vk, s, f, e: keys.append((vk, f)))))
    ok, msg = await dictation.dictate_and_type(dictation.DictateArgs(duration=0))
    assert ok and clip == ["hello world"] and "Pasted" in msg
    assert keys == [(0x11, 0), (0x56, 0), (0x56, 2), (0x11, 2)]


# ---- apps
@pytest.fixture
def start_menu(tmp_path):
    for name in ["Google Chrome", "Chrome Remote Desktop", "Brave", "Brave Beta", "Microsoft Edge",
                 "VLC media player - reset preferences and cache files", "Uninstall Brave", "Word"]:
        (tmp_path / f"{name}.lnk").touch()
    return [tmp_path]


@pytest.mark.parametrize("names,expected", [
    (["chrome", "google-chrome"], "Google Chrome"),   # exact alias beats prefix "Chrome Remote Desktop"
    (["brave"], "Brave"),                             # shortest exact, not "Brave Beta"
    (["edge"], "Microsoft Edge"),                     # whole word
    (["files"], None),                                # never the VLC reset shortcut
    (["uninstall brave"], None),                      # maintenance shortcuts never match
    (["ord"], None),                                  # not a partial word of "Word"
])
def test_find_shortcut_ranking(start_menu, names, expected):
    from app.desktop.windows_apps import find_shortcut

    hit = find_shortcut(names, start_menu)
    assert (hit.stem if hit else None) == expected


def test_builtins_for_linux_names():
    from app.desktop.windows_apps import _target

    assert _target("files", None)[1].lower().endswith("explorer.exe")
    assert _target("terminal", None)[1].lower().endswith(("wt.exe", "powershell.exe"))


def test_close_refuses_explorer(monkeypatch):
    from app.desktop import windows_apps

    monkeypatch.setattr(windows_apps.subprocess, "run", lambda *a, **k: pytest.fail("must not taskkill explorer"))
    ok, msg = windows_apps.close_app("files", None)
    assert not ok and "Explorer" in msg


def test_close_asks_app_to_close_without_force(monkeypatch):
    from app.desktop import windows_apps

    ran = []
    monkeypatch.setattr(windows_apps, "_exe_name", lambda n, i: "brave.exe")
    monkeypatch.setattr(windows_apps.subprocess, "run", lambda args, **k: ran.append(args) or SimpleNamespace(returncode=0))
    assert windows_apps.close_app("brave", None)[0]
    assert ran == [["taskkill", "/IM", "brave.exe"]]  # no /F: the app can save its work


def test_open_app_launches_shortcut(monkeypatch, start_menu):
    from app.desktop import windows_apps

    opened = []
    monkeypatch.setattr(windows_apps, "_start_menu_dirs", lambda: start_menu)
    monkeypatch.setattr(windows_apps.os, "startfile", opened.append, raising=False)
    assert windows_apps.open_app("brave", None)[0]
    assert opened == [str(start_menu[0] / "Brave.lnk")]


# ---- spotify
async def test_spotify_opens_track_uri_and_does_not_claim_playback(monkeypatch):
    from app.tools import spotify

    opened = []

    async def token(client): return "t"
    async def search(client, tok, q): return ("spotify:track:abc", "Starboy by The Weeknd", "abc")

    monkeypatch.setattr(spotify, "_access_token", token)
    monkeypatch.setattr(spotify, "_search", search)
    monkeypatch.setattr(spotify.os, "startfile", opened.append, raising=False)
    ok, msg = await spotify.play_spotify(spotify.PlaySpotifyArgs(song="starboy"))
    assert ok and opened == ["spotify:track:abc"]
    assert "opened" in msg and "can't confirm" in msg


async def test_spotify_without_keys_opens_search(monkeypatch):
    from app.tools import spotify

    opened = []

    async def token(client): return None

    monkeypatch.setattr(spotify, "_access_token", token)
    monkeypatch.setattr(spotify.os, "startfile", opened.append, raising=False)
    ok, _ = await spotify.play_spotify(spotify.PlaySpotifyArgs(song="star boy"))
    assert not ok and opened == ["spotify:search:star%20boy"]


async def test_read_screen_capture_uses_mss_not_the_linux_portal(monkeypatch, tmp_path):
    """"Describe my screen" failed on Windows with "PyGObject unavailable": capture_screen only ran the portal helper."""
    import app.platform.windows as win
    from app.desktop import screenshot
    shot = tmp_path / "shot.png"
    monkeypatch.setattr(win, "grab_screen_png", lambda: str(shot))

    async def no_portal(*a, **k):
        raise AssertionError("portal helper must not run on Windows")
    monkeypatch.setattr(screenshot.asyncio, "create_subprocess_exec", no_portal)
    assert await screenshot.capture_screen() == (True, str(shot))

    def broken():
        raise OSError("no display")
    monkeypatch.setattr(win, "grab_screen_png", broken)
    ok, msg = await screenshot.capture_screen()
    assert not ok and "no display" in msg
