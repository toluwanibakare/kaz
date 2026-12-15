"""Voice Dictation Tool — listen and type/paste into active text box."""
from __future__ import annotations
import asyncio
import shutil
import subprocess
import sys
import logging
from pydantic import BaseModel, Field
from app.audio.microphone import Microphone
from app.audio.stt import SpeechRecognizer
from app.desktop.clipboard import set_clipboard

logger = logging.getLogger("kaz-ai.dictation")

class DictateArgs(BaseModel):
    duration: int = Field(default=7, description="Recording duration in seconds")

async def dictate_and_type(args: DictateArgs | None = None) -> tuple[bool, str]:
    duration = args.duration if args else 7
    from app.audio.microphone import _default_wav_path
    wav_path = _default_wav_path("kaz-ai-dictation.wav")  # /tmp on Linux, %TEMP% on Windows

    mic = Microphone()
    ok, msg = await mic.check_available()
    if not ok:
        return False, f"Microphone unavailable: {msg}"

    # Record voice
    logger.info(f"Dictation recording for {duration} seconds...")
    proc = await mic.start_recording(wav_path, max_duration=duration)
    await asyncio.sleep(duration)
    await mic.stop_recording(proc)

    # Transcribe via faster-whisper
    stt = SpeechRecognizer()
    text = await stt.transcribe(wav_path)
    if not text or text.startswith("[STT"):
        return False, f"Dictation failed to transcribe text: {text}"

    # Copy to clipboard
    set_clipboard(text)

    # Simulate Paste into active text field
    pasted = False
    if sys.platform == "win32":
        import ctypes
        keybd = ctypes.windll.user32.keybd_event
        for vk, flags in ((0x11, 0), (0x56, 0), (0x56, 2), (0x11, 2)):  # Ctrl down, V down, V up, Ctrl up
            keybd(vk, 0, flags, 0)
        pasted = True
    elif shutil.which("ydotool"):
        try:
            # ydotool key ctrl+v
            subprocess.run(["ydotool", "key", "29:1", "47:1", "47:0", "29:0"], timeout=2)
            pasted = True
        except Exception:
            pass

    if not pasted and shutil.which("wtype"):
        try:
            subprocess.run(["wtype", text], timeout=2)
            pasted = True
        except Exception:
            pass

    if not pasted and shutil.which("xdotool"):
        try:
            subprocess.run(["xdotool", "key", "ctrl+v"], timeout=2)
            pasted = True
        except Exception:
            pass

    status = "Pasted directly into active text box" if pasted else "Copied to clipboard (press Ctrl+V to paste)"
    return True, f"Dictated text: '{text}' — {status}"
