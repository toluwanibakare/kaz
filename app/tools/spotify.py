"""Spotify tool — find a track via the Spotify Web API (client credentials) and play it through MPRIS.

Needs SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET in .env (free dev app at developer.spotify.com).
Without them it opens the Spotify search page and says so honestly; it never claims to be playing.
"""
from __future__ import annotations
import asyncio
import base64
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import httpx
from pydantic import BaseModel, Field

MPRIS_NAME = "org.mpris.MediaPlayer2.spotify"
MPRIS_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"

class PlaySpotifyArgs(BaseModel):
    song: str = Field(description="Song, artist, or album name to play on Spotify, e.g. Starboy by The Weeknd")

_token: dict = {"value": None, "exp": 0.0}

async def _gdbus(*args: str) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        "gdbus", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await proc.communicate()
    return proc.returncode, (out or err).decode().strip()

async def _mpris_up() -> bool:
    rc, _ = await _gdbus("call", "--session", "--dest", MPRIS_NAME, "--object-path", MPRIS_PATH,
                         "--method", "org.freedesktop.DBus.Properties.Get", PLAYER_IFACE, "PlaybackStatus")
    return rc == 0

async def _ensure_spotify_running(timeout: float = 25.0) -> bool:
    if await _mpris_up():
        return True
    if not shutil.which("flatpak"):
        return False
    subprocess.Popen(["flatpak", "run", "com.spotify.Client"], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await asyncio.sleep(1.0)
        if await _mpris_up():
            return True
    return False

async def _access_token(client: httpx.AsyncClient) -> str | None:
    cid, secret = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
    if not cid or not secret:
        return None
    if _token["value"] and time.time() < _token["exp"] - 30:
        return _token["value"]
    basic = base64.b64encode(f"{cid}:{secret}".encode()).decode()
    r = await client.post("https://accounts.spotify.com/api/token",
                          headers={"Authorization": f"Basic {basic}"}, data={"grant_type": "client_credentials"})
    r.raise_for_status()
    j = r.json()
    _token.update(value=j["access_token"], exp=time.time() + j.get("expires_in", 3600))
    return _token["value"]

_JUNK = ("karaoke", "made popular by", "tribute", "cover version", "originally performed", "instrumental", "lullaby",
         "party tyme", "sing-along", "backing track", "8-bit", "piano version", "rendition")

def _pick_track(items: list[dict], query: str) -> dict | None:
    """Best real recording, not the first hit: drop karaoke/tribute copies, favour the artist named in the query, then popularity."""
    q = query.lower()
    best, best_score = None, -1e9
    for t in items:
        name = t["name"].lower()
        artists = " ".join(a["name"] for a in t["artists"]).lower()
        album = (t.get("album") or {}).get("name", "").lower()
        score = t.get("popularity", 0)
        if any(j in f"{name} {artists} {album}" for j in _JUNK) and not any(j in q for j in _JUNK):
            score -= 200
        if any(a["name"].lower() in q and a["name"].lower() != q.strip() for a in t["artists"]):
            score += 60
        if name == q.strip():
            score += 40
        elif name in q or q in name:
            score += 20
        if score > best_score:
            best, best_score = t, score
    return best

async def _search(client: httpx.AsyncClient, token: str, query: str):
    r = await client.get("https://api.spotify.com/v1/search", headers={"Authorization": f"Bearer {token}"},
                         params={"q": query, "type": "track,artist,album", "limit": 10})
    r.raise_for_status()
    j = r.json()
    t = _pick_track(j.get("tracks", {}).get("items") or [], query)
    if t:
        # Start the song inside its album: a lone track has no queue, so Next/Previous (phone app, island) would do nothing.
        album = (t.get("album") or {}).get("uri")
        uri = f"https://open.spotify.com/track/{t['id']}?context={album}" if album and t.get("id") else t["uri"]
        return uri, f"{t['name']} by {t['artists'][0]['name']}", t.get("id")
    if j.get("artists", {}).get("items"):
        a = j["artists"]["items"][0]
        return a["uri"], a["name"], None
    if j.get("albums", {}).get("items"):
        a = j["albums"]["items"][0]
        return a["uri"], f"{a['name']} by {a['artists'][0]['name']}", None
    return None

def _open_uri_windows(uri: str) -> bool:
    """Hand a spotify: URI to the installed Spotify app (Windows has no MPRIS to drive or verify it)."""
    try:
        os.startfile(uri)
        return True
    except OSError:
        return False

async def play_spotify(args: PlaySpotifyArgs):
    query = args.song.strip()
    windows = sys.platform == "win32"
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            token = await _access_token(client)
        except httpx.HTTPError as e:
            return False, f"I couldn't reach Spotify's API: {e}"
        if not token:
            # No API credentials: open the Spotify desktop app on its own search page (never the web player).
            if windows:
                _open_uri_windows(f"spotify:search:{urllib.parse.quote(query)}")
            elif await _ensure_spotify_running():
                await _gdbus("call", "--session", "--dest", MPRIS_NAME, "--object-path", MPRIS_PATH,
                             "--method", f"{PLAYER_IFACE}.OpenUri", f"spotify:search:{urllib.parse.quote(query)}")
            return False, (f"I opened {query} in the Spotify app, but I can't start playback yet. "
                           "Add SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET to the dot env file.")
        try:
            hit = await _search(client, token, query)
        except httpx.HTTPError as e:
            return False, f"Spotify search failed: {e}"
    if not hit:
        return False, f"I couldn't find {query} on Spotify."
    uri, label, track_id = hit

    if windows:
        if not _open_uri_windows(uri):
            return False, "Spotify doesn't seem to be installed on this PC."
        return True, f"I opened {label} in Spotify. I can't confirm playback on Windows, so press play if it hasn't started."

    if not await _ensure_spotify_running():
        return False, "I couldn't start Spotify."
    async def current() -> tuple[str, str]:
        """(PlaybackStatus, track id). The old track can still read 'Playing' for a moment while Spotify switches,
        so success must wait for the *track itself* to change, not just the status."""
        _, st = await _gdbus("call", "--session", "--dest", MPRIS_NAME, "--object-path", MPRIS_PATH,
                             "--method", "org.freedesktop.DBus.Properties.Get", PLAYER_IFACE, "PlaybackStatus")
        _, meta = await _gdbus("call", "--session", "--dest", MPRIS_NAME, "--object-path", MPRIS_PATH,
                               "--method", "org.freedesktop.DBus.Properties.Get", PLAYER_IFACE, "Metadata")
        m = re.search(r"'mpris:trackid':\s*<'([^']*)'>", meta)
        return st, (m.group(1) if m else "")


    for attempt in range(2):   # one retry: OpenUri occasionally lands as a no-op while Spotify is mid-switch
        rc, out = await _gdbus("call", "--session", "--dest", MPRIS_NAME, "--object-path", MPRIS_PATH,
                               "--method", f"{PLAYER_IFACE}.OpenUri", uri)
        if rc != 0:
            return False, f"Spotify wouldn't open {label}: {out[:120]}"

        switched = track_id is None   # no track id to compare against (an artist/album hit): fall back to PlaybackStatus only
        for i in range(12):
            await asyncio.sleep(0.75)
            st, tid = await current()
            if not switched and track_id and tid and track_id in tid:
                switched = True
            if switched and "Playing" in st:
                return True, f"Playing {label}."
            if i == 5 and "Playing" not in st:
                await _gdbus("call", "--session", "--dest", MPRIS_NAME, "--object-path", MPRIS_PATH,
                             "--method", f"{PLAYER_IFACE}.Play")
        if switched:
            break   # the track changed but never reached Playing: no point re-opening the same URI
    return False, f"I found {label}, but Spotify isn't playing it. It may need you to log in."
