"""Media / volume tools via PipeWire pactl (the Windows platform adapter on Windows)."""
from __future__ import annotations
import subprocess, shutil, sys
from pydantic import BaseModel

class SetVolumeArgs(BaseModel):
    level: int  # 0-100 or delta
    change: str = "set"  # set, up, down, mute, unmute

class MediaControlArgs(BaseModel):
    action: str  # play, pause, next, previous, stop

async def set_volume(args: SetVolumeArgs):
    if sys.platform == "win32":
        from app.platform import get_platform_adapter
        step = 5 if args.change in ("up", "down") else args.level  # same 5% step as the pactl path
        return await get_platform_adapter().set_volume(step, args.change)
    if not shutil.which("pactl") and not shutil.which("wpctl"):
        return False, "No audio control found (pactl/wpctl missing)"
    try:
        if args.change == "up":
            subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", "+5%"], check=False)
            return True, "Volume up 5%"
        if args.change == "down":
            subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", "-5%"], check=False)
            return True, "Volume down 5%"
        if args.change == "mute":
            subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"], check=False)
            return True, "Muted"
        if args.change == "unmute":
            subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], check=False)
            return True, "Unmuted"
        # set absolute
        subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{args.level}%"], check=False)
        return True, f"Volume set to {args.level}%"
    except Exception as e:
        return False, str(e)

async def _mpris_players() -> list[str]:
    from app.tools.spotify import _gdbus
    rc, out = await _gdbus("call", "--session", "--dest", "org.freedesktop.DBus", "--object-path",
                           "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.ListNames")
    if rc != 0:
        return []
    return [n.strip("' ") for n in out.replace("([", "").replace("],)", "").split(",")
            if n.strip("' ").startswith("org.mpris.MediaPlayer2.")]

async def _status(dest: str) -> str:
    from app.tools.spotify import _gdbus, PLAYER_IFACE, MPRIS_PATH
    rc, out = await _gdbus("call", "--session", "--dest", dest, "--object-path", MPRIS_PATH,
                           "--method", "org.freedesktop.DBus.Properties.Get", PLAYER_IFACE, "PlaybackStatus")
    return out if rc == 0 else ""

async def _call(dest: str, method: str):
    from app.tools.spotify import _gdbus, PLAYER_IFACE, MPRIS_PATH
    return await _gdbus("call", "--session", "--dest", dest, "--object-path", MPRIS_PATH,
                        "--method", f"{PLAYER_IFACE}.{method}")

async def media_control(args: MediaControlArgs):
    """Control playback and verify the result. play/resume targets Spotify (launching it if needed);
    pause/next/previous target whichever player is actually playing."""
    import asyncio
    from app.tools.spotify import MPRIS_NAME, _ensure_spotify_running

    action_raw = args.action.lower().strip()
    if action_raw in ("play", "resume", "continue", "unpause"):
        method, label, want = "Play", "Resumed playback", "Playing"
    elif action_raw in ("pause", "stop"):
        method, label, want = "Pause", "Paused playback", "Paused"
    elif action_raw in ("next", "skip"):
        method, label, want = "Next", "Skipped to the next track", None
    elif action_raw in ("previous", "prev", "back"):
        method, label, want = "Previous", "Went back a track", None
    else:
        method, label, want = "PlayPause", "Toggled playback", None

    if sys.platform == "win32":
        # No MPRIS: send the media key to whichever app owns playback. Windows has a single play/pause key,
        # so play and pause both toggle, and the result can't be verified without a new dependency.
        from app.platform import get_platform_adapter
        key = {"Play": "play", "Pause": "pause", "Next": "next", "Previous": "previous"}.get(method, "play_pause")
        ok, msg = await get_platform_adapter().media_control(key)
        return (True, f"{label}.") if ok else (False, msg)

    players = await _mpris_players()

    if method == "Play":
        if MPRIS_NAME not in players:
            if not await _ensure_spotify_running():
                return False, "Spotify isn't running and I couldn't start it."
            await asyncio.sleep(2.0)  # let Spotify restore its last session
        target = MPRIS_NAME
    else:
        playing = [p for p in players if "Playing" in await _status(p)]
        target = MPRIS_NAME if MPRIS_NAME in players and (not playing or MPRIS_NAME in playing) else (playing[0] if playing else None)
        if target is None:
            return False, "Nothing is playing right now."

    await _call(target, method)
    if want:
        for _ in range(4):
            await asyncio.sleep(1.0)
            if want in await _status(target):
                return True, f"{label}, TMB."
            if method == "Play":
                await _call(target, method)
        if method == "Play":
            return False, "I started Spotify but it didn't begin playing. It may need you to pick a song or log in."
        return False, "I sent that, but the player didn't change state."
    return True, f"{label}, TMB."
