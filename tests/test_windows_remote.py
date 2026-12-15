"""Phone remote features on Windows: spoken hotkey, WAV replies, screenshots, Spotify state and volume, pairing hints.
Win32, mss and pycaw are faked; the live checks are in docs/WINDOWS_PORT.md."""
import asyncio
import sys

import pytest

from app.core.config import Config


def test_hotkey_spoken_per_platform(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert Config({}).hotkey_spoken == "Windows, Alt and Space"
    monkeypatch.setattr(sys, "platform", "linux")
    assert Config({}).hotkey_spoken == "Super and Space"


@pytest.mark.parametrize("data,kind", [(b"RIFF....WAVEfmt ", "audio/wav"), (b"\x00\x00\x00\x20ftypM4A ", "audio/mp4")])
def test_reply_audio_type_follows_the_bytes(data, kind):
    from app.remote.server import RemoteServer

    async def synth(text):
        return data
    s = RemoteServer(lambda t, c: None, lambda: False, synth=synth)
    assert asyncio.run(s._audio_for("hi"))["audio_type"] == kind


def test_standby_reply_names_the_windows_hotkey(monkeypatch, tmp_path):
    import aiohttp
    from app.core import config as config_mod
    from app.remote import server
    from app.remote.server import RemoteServer, get_token
    monkeypatch.setattr(server, "TOKEN_FILE", tmp_path / "remote_token")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(config_mod, "get_config", lambda: Config({}))

    async def main():
        s = RemoteServer(lambda t, c: None, lambda: True, port=8797)
        await s.start()
        async with aiohttp.ClientSession() as c:
            r = await c.post("http://127.0.0.1:8797/api/text", json={"text": "hi"},
                             headers={"Authorization": f"Bearer {get_token()}"})
            return (await r.json())["reply"]
    assert "Windows, Alt and Space" in asyncio.run(main())


def test_spotify_title_parsing():
    from app.desktop.spotify_windows import parse
    assert parse(["GDI+ Window (Spotify.exe)", "Burna Boy - Last Last"]) == {"title": "Last Last", "artist": "Burna Boy"}
    assert parse(["Spotify Premium"]) is None
    assert parse(["Spotify - Advertisement"]) is None


def test_spotify_paused_only_after_seen_playing(monkeypatch):
    from app.desktop import spotify_windows as sw
    monkeypatch.setattr(sw, "_last", None)
    monkeypatch.setattr(sw, "get_volume", lambda: 40)
    monkeypatch.setattr(sw, "_pids", lambda: {7})
    titles = ["Spotify Premium"]
    monkeypatch.setattr(sw, "_titles", lambda pids: titles)
    assert sw.now_playing()["paused"] is False            # idle Spotify is not "paused"
    titles[:] = ["Tems - Free Mind"]
    np = sw.now_playing()
    assert np == {"playing": True, "paused": False, "title": "Free Mind", "artist": "Tems", "volume": 40}
    titles[:] = ["Spotify Premium"]
    assert sw.now_playing()["paused"] is True and sw.now_playing()["title"] == "Free Mind"
    monkeypatch.setattr(sw, "_pids", lambda: set())
    assert sw.now_playing()["paused"] is False and sw._last is None


def test_music_watch_delegates_on_windows(monkeypatch):
    from app.desktop import music_watch, spotify_windows
    monkeypatch.setattr(music_watch, "IS_WINDOWS", True)
    monkeypatch.setattr(spotify_windows, "now_playing", lambda: {"playing": True, "title": "x"})
    monkeypatch.setattr(spotify_windows, "set_volume", lambda v: int(v))
    assert asyncio.run(music_watch.now_playing())["title"] == "x"
    assert asyncio.run(music_watch.set_volume(33)) == 33
    assert asyncio.run(music_watch.resume_last()) is False   # caller falls back to the media key


def test_screenshot_tool_on_windows(tmp_path, monkeypatch):
    from app.desktop import screenshot, screenshot_windows
    from app.platform import windows
    from app.tools.screen import ScreenshotArgs, take_screenshot_tool
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(screenshot, "SCREENSHOT_DIR", tmp_path / "Screenshots")
    shot = tmp_path / "grab.png"
    shot.write_bytes(b"png")
    monkeypatch.setattr(windows, "grab_screen_png", lambda: str(shot))
    copied = []
    monkeypatch.setattr(screenshot_windows, "copy_image", lambda p: copied.append(p) or True)
    ok, msg = asyncio.run(take_screenshot_tool(ScreenshotArgs(mode="screen")))
    saved = list((tmp_path / "Screenshots").glob("Screenshot from *.png"))
    assert ok and "clipboard" in msg and len(saved) == 1 and copied == saved and not shot.exists()
    monkeypatch.setattr(screenshot_windows, "open_snip", lambda: (True, "snip"))
    assert asyncio.run(take_screenshot_tool(ScreenshotArgs(mode="area"))) == (True, "snip")


def test_pairing_hints_on_windows_without_tailscale(monkeypatch, capsys):
    import shutil
    from app import main
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(main.os.path, "exists", lambda p: False)
    main._print_remote_pairing()
    out = capsys.readouterr().out
    assert "tailscale.com/download/windows" in out and "sudo" not in out and "dnf" not in out


def test_ducking_uses_spotify_not_the_system_volume(monkeypatch):
    """Windows ducking once reported Spotify as always playing, so the first reply began "Sorry to interrupt your
    music" with no music on, and it targeted the whole system volume."""
    from app.audio import ducking
    from app.desktop import spotify_windows as sw
    monkeypatch.setattr(ducking, "IS_WINDOWS", True)
    monkeypatch.setattr(ducking, "_announced_music_interrupt", False)
    monkeypatch.setattr(sw, "current_track", lambda: None)
    assert ducking.is_spotify_playing() is False
    assert ducking.should_announce_music_interrupt() is False
    set_calls = []
    monkeypatch.setattr(sw, "current_track", lambda: {"title": "Free Mind", "artist": "Tems"})
    monkeypatch.setattr(sw, "get_volume", lambda: 80)
    monkeypatch.setattr(sw, "set_volume", lambda p: set_calls.append(round(p)))
    assert ducking.is_spotify_playing() and ducking.get_spotify_volume() == 0.8
    assert ducking.get_spotify_track_title() == "Free Mind"
    ducking.set_spotify_volume(0.15)
    assert set_calls == [15]


def test_each_chat_screenshot_opens_its_own_full_image(monkeypatch, tmp_path):
    """Thumbnails carry an id; the phone fetches that exact file to share or save. Unknown ids and missing
    tokens get nothing, and only screenshots handed to the phone can be fetched."""
    import aiohttp
    from PIL import Image
    from app.core import config as config_mod
    from app.desktop import screenshot
    from app.remote import server
    from app.remote.server import RemoteServer, get_token
    monkeypatch.setattr(server, "TOKEN_FILE", tmp_path / "remote_token")
    monkeypatch.setattr(config_mod, "get_config", lambda: Config({}))
    shots = tmp_path / "Screenshots"
    shots.mkdir()
    monkeypatch.setattr(screenshot, "SCREENSHOT_DIR", shots)
    names = iter(["first.png", "second.png"])

    async def run(text, tts):
        name = next(names)
        Image.new("RGB", (40, 30), "red" if name == "first.png" else "blue").save(shots / name)
        return "Screenshot saved."

    async def main():
        s = RemoteServer(run, lambda: False, port=8798)
        await s.start()
        auth = {"Authorization": f"Bearer {get_token()}"}
        base = "http://127.0.0.1:8798"
        try:
            async with aiohttp.ClientSession() as c:
                first = (await (await c.post(base + "/api/text", json={"text": "take a screenshot"}, headers=auth)).json())["screenshot"]
                second = (await (await c.post(base + "/api/text", json={"text": "take a screenshot"}, headers=auth)).json())["screenshot"]
                r1 = await c.get(base + "/api/screenshot/" + first["id"], headers=auth)
                body1 = await r1.read()
                r2 = await c.get(base + "/api/screenshot/" + second["id"], headers=auth)
                no_token = (await c.get(base + "/api/screenshot/" + first["id"])).status
                unknown = (await c.get(base + "/api/screenshot/first.png", headers=auth)).status
                latest = await (await c.get(base + "/api/screenshot/latest", headers=auth)).read()
                return first, second, r1, body1, await r2.read(), no_token, unknown, latest
        finally:
            await s.stop()

    first, second, r1, body1, body2, no_token, unknown, latest = asyncio.run(main())
    assert first["name"] == "first.png" and second["name"] == "second.png" and first["id"] != second["id"]
    assert body1 == (shots / "first.png").read_bytes() and body2 == (shots / "second.png").read_bytes()
    assert 'filename="first.png"' in r1.headers["Content-Disposition"]
    assert no_token == 401 and unknown == 404 and latest == body2
