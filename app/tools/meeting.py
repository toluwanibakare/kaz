"""Meeting recorder — KAZ records the meeting itself (no screen-share permission prompt, no third-party app).

Mixes your microphone with the computer's audio output (the other people on a call) into one compressed file, then on
stop transcribes it and writes notes. Recording runs as a detached ffmpeg process, so it survives a daemon restart.
On Windows the detached process is app.audio.loopback_windows (WASAPI loopback, no ffmpeg), writing 10-minute WAV parts.

Files go to ~/Documents/KAZ Meetings/<date time>/: meeting.ogg (Windows: meeting-000.wav, ...), transcript.txt, notes.md.
"""
from __future__ import annotations
import asyncio
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from pydantic import BaseModel, Field

from app.core.config import DATA_DIR
from app.core.launch import module_command

log = logging.getLogger("kaz-ai.meeting")

MEETINGS_ROOT = Path.home() / "Documents" / "KAZ Meetings"
STATE_FILE = DATA_DIR / "meeting.json"
MIC_BOOST = 2.5   # the laptop mic is set low (about 38%); lift it so your voice is as loud as the call audio
GROQ_FILE_LIMIT = 24 * 1024 * 1024
IS_WINDOWS = sys.platform == "win32"
PROJECT_ROOT = Path(__file__).resolve().parents[2]

class RecordMeetingArgs(BaseModel):
    action: str = Field(default="start", description="start, stop, or status")

def _pactl(*args: str) -> str:
    try:
        return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        return ""

def _read_state() -> dict | None:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return None

def _unit_alive(unit: str) -> bool:
    r = subprocess.run(["systemctl", "--user", "is-active", unit], capture_output=True, text=True)
    return r.stdout.strip() in ("active", "activating", "deactivating")

def _active() -> dict | None:
    st = _read_state()
    if IS_WINDOWS:
        from app.audio.loopback_windows import pid_alive
        alive = st and st.get("pid") and pid_alive(st["pid"]) and not (Path(st["folder"]) / "done").exists()
        return st if alive else None
    if st and st.get("unit") and _unit_alive(st["unit"]):
        return st
    return None

def _audio_parts(folder: Path) -> list[Path]:
    return sorted(folder.glob("meeting-*.wav")) if IS_WINDOWS else [folder / "meeting.ogg"]

def _start_windows(folder: Path) -> tuple[bool, str]:
    """Detached recorder process (survives a daemon restart, like the Linux systemd unit)."""
    try:
        from app.audio.loopback_windows import loopback_device, mic_device
    except ImportError:
        return False, "I can't record because numpy is missing."
    try:
        import pyaudiowpatch  # noqa: F401
    except ImportError:
        return False, "I can't record because PyAudioWPatch is missing. Run pip install PyAudioWPatch."
    has_mic, has_loop = bool(mic_device()), bool(loopback_device())
    if not has_mic and not has_loop:
        return False, "I can't find a microphone or speakers to record from."
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    with open(folder / "recorder.log", "w") as logf:
        proc = subprocess.Popen(module_command("app.audio.loopback_windows", "record", str(folder)),
                                cwd=PROJECT_ROOT, stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT,
                                creationflags=flags)
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"pid": proc.pid, "folder": str(folder), "started": time.time()}))
    what = "your voice and the call audio" if has_mic and has_loop else ("your voice only" if has_mic else "the computer's audio only")
    return True, what

def _fmt_dur(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m} minute{'s' if m != 1 else ''}" if m else f"{s} seconds"

def _start_ffmpeg(out: Path) -> str:
    """Launch ffmpeg in its own transient systemd unit and return the unit name."""
    mic = _pactl("get-default-source")
    sink = _pactl("get-default-sink")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "pulse", "-i", mic]
    if sink:
        graph = (f"[0:a]aresample=16000,pan=mono|c0=c0,volume={MIC_BOOST}[m];"
                 "[1:a]aresample=16000,pan=mono|c0=0.5*c0+0.5*c1[s];"
                 "[m][s]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95")
        cmd += ["-f", "pulse", "-i", f"{sink}.monitor", "-filter_complex", graph]
    else:
        cmd += ["-af", f"aresample=16000,pan=mono|c0=c0,volume={MIC_BOOST}"]
    cmd += ["-ac", "1", "-c:a", "libopus", "-b:a", "24k", str(out)]
    # Own transient systemd unit: a daemon restart (which kills the daemon's cgroup) must not cut the recording.
    unit = "kaz-meeting-" + datetime.now().strftime("%H%M%S")
    subprocess.run(["systemd-run", "--user", "--collect", f"--unit={unit}", "--quiet",
                    "--property=KillSignal=SIGINT", "--property=TimeoutStopSec=15", *cmd],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=open(out.with_suffix(".log"), "w"))
    return unit

async def _start() -> tuple[bool, str]:
    if _active():
        return True, "I'm already recording this meeting."
    if IS_WINDOWS:
        folder = MEETINGS_ROOT / datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        folder.mkdir(parents=True, exist_ok=True)
        ok, what = _start_windows(folder)
        if not ok:
            return False, what
        for _ in range(40):   # audio device start-up takes about 3 s before the first part appears
            await asyncio.sleep(0.25)
            if _audio_parts(folder) or not _active():
                break
        if not _active() or not _audio_parts(folder):
            (folder / "stop").touch()   # never leave a recorder running without a state file
            try:
                STATE_FILE.unlink()
            except OSError:
                pass
            err = (folder / "recorder.log").read_text(errors="ignore")[-160:]
            return False, f"I couldn't start recording. {err}".strip()
        return True, f"Recording the meeting, {what}. Make sure everyone knows. Say stop recording when it's over."
    if not shutil.which("ffmpeg"):
        return False, "I can't record because ffmpeg is missing."
    folder = MEETINGS_ROOT / datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    folder.mkdir(parents=True, exist_ok=True)
    audio = folder / "meeting.ogg"
    unit = _start_ffmpeg(audio)
    await asyncio.sleep(2.0)
    if not _unit_alive(unit) or not audio.exists():
        err = ""
        try:
            err = audio.with_suffix(".log").read_text()[-160:]
        except OSError:
            pass
        return False, f"I couldn't start recording. {err}".strip()
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"unit": unit, "folder": str(folder), "started": time.time()}))
    return True, "Recording the meeting, your voice and the call audio. Make sure everyone knows. Say stop recording when it's over."

async def _transcribe(parts: list[Path]) -> str | None:
    """Groq Whisper on the whole recording (opus at 24 kbps is ~11 MB per hour); chunked if it is ever bigger.
    Windows WAV parts are already under the limit."""
    from app.audio.stt import SpeechRecognizer
    stt = SpeechRecognizer()
    if not stt._groq_active() or not parts:
        return None
    audio = parts[0]
    if len(parts) == 1 and audio.suffix == ".ogg" and audio.stat().st_size > GROQ_FILE_LIMIT:
        seg = audio.parent / "chunks"
        seg.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(audio), "-f", "segment",
                        "-segment_time", "1200", "-c", "copy", str(seg / "part_%03d.ogg")], check=False)
        parts = sorted(seg.glob("part_*.ogg"))
    texts = []
    for p in parts:
        t = await stt._transcribe_groq(str(p))
        if t is None:
            return None
        texts.append(t)
    return "\n".join(texts).strip()

async def _write_notes(folder: Path, duration: float) -> str:
    """Transcribe + summarise; returns a short spoken line. Runs in the background after stop."""
    from app.ui.bridge import send_reply, send_state
    send_state("thinking", "Writing meeting notes")
    transcript = await _transcribe(_audio_parts(folder))
    if not transcript:
        msg = f"The recording is saved in {folder}, but I couldn't transcribe it (speech service unavailable)."
        send_reply(msg)
        send_state("idle")
        return msg
    (folder / "transcript.txt").write_text(transcript, encoding="utf-8")
    notes = transcript
    try:
        from app.ai.router import get_router
        resp = await get_router().generate_fast(
            "Write meeting notes from this transcript. Plain text, no markdown symbols other than line breaks. Sections: "
            "SUMMARY (3-5 sentences), DECISIONS (one per line), ACTION ITEMS (who, what, by when if said). "
            "Do not invent anything not in the transcript.\n\nTRANSCRIPT:\n" + transcript[:60000],
            tier="research", system="You write accurate, concise meeting notes.", max_tokens=900)
        if resp.text.strip():
            notes = resp.text.strip()
    except Exception as e:
        log.warning("Meeting summary failed: %s", e)
        notes = "(Summary unavailable; full transcript below.)\n\n" + transcript
    (folder / "notes.md").write_text(f"# Meeting, {folder.name}\nLength: {_fmt_dur(duration)}\n\n{notes}\n\n---\nTranscript: transcript.txt\n", encoding="utf-8")
    send_reply(notes[:1500])
    send_state("idle")
    from app.remote.push import notify_nowait
    notify_nowait("Meeting notes ready", notes[:200], tag="kaz-meeting")
    return f"Meeting notes are ready in {folder}."

_notes_tasks: set[asyncio.Task] = set()

async def _stop() -> tuple[bool, str]:
    st = _active()
    if not st:
        return False, "No meeting is being recorded right now."
    folder = Path(st["folder"])
    if IS_WINDOWS:
        (folder / "stop").touch()   # the recorder closes its WAV part and exits
        for _ in range(40):
            if not _active():
                break
            await asyncio.sleep(0.25)
        else:
            subprocess.run(["taskkill", "/PID", str(st["pid"]), "/F"], capture_output=True)  # WAV headers stay valid
    else:
        unit = st["unit"]
        subprocess.run(["systemctl", "--user", "kill", "--signal=SIGINT", unit], capture_output=True)  # lets ffmpeg finish the file
        for _ in range(40):
            if not _unit_alive(unit):
                break
            await asyncio.sleep(0.25)
        else:
            subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True)
    duration = time.time() - float(st.get("started", time.time()))
    try:
        STATE_FILE.unlink()
    except OSError:
        pass
    if sum(p.stat().st_size for p in _audio_parts(folder) if p.exists()) < 2000:
        return False, "I stopped, but the recording came out empty."
    task = asyncio.create_task(_write_notes(folder, duration))
    _notes_tasks.add(task)
    task.add_done_callback(_notes_tasks.discard)
    return True, f"Stopped. {_fmt_dur(duration)} recorded. I'm writing the notes now and they'll show on screen."

async def record_meeting(args: RecordMeetingArgs):
    action = args.action.lower().strip()
    if action == "status":
        st = _active()
        if not st:
            return True, "No meeting is being recorded."
        return True, f"Recording a meeting, {_fmt_dur(time.time() - float(st['started']))} so far."
    if action in ("stop", "end", "finish"):
        return await _stop()
    return await _start()
