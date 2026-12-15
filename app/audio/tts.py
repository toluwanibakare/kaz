"""Text-to-Speech — Piper local TTS."""
from __future__ import annotations
import sys
import shutil
import subprocess
import asyncio
import tempfile
from pathlib import Path

from app.core.config import DATA_DIR, PROJECT_ROOT
from app.core.launch import module_command

BUNDLED_VOICES = PROJECT_ROOT / "assets" / "voices"   # filled only in the Windows build (scripts/build_windows.ps1)


def voice_path(voice: str) -> Path:
    """The Piper model for `voice`: a downloaded copy in the data folder, else the one bundled with the build, else
    the data-folder path a download goes to."""
    name = voice if voice.endswith(".onnx") else f"{voice}.onnx"
    for path in (DATA_DIR / "voices" / name, BUNDLED_VOICES / name):
        if path.exists():
            return path
    return DATA_DIR / "voices" / name

_voices: dict[str, object] = {}


def _render_in_process(model_path: str, text: str, out_wav: str) -> bool:
    """Windows: keep the Piper voice loaded. A fresh `python -m piper` there costs about 5 s per sentence
    (import plus model load) before any audio is made."""
    import wave
    try:
        from piper_tts import PiperVoice
    except ImportError:
        from piper import PiperVoice  # type: ignore
    voice = _voices.get(model_path)
    if voice is None:
        voice = _voices[model_path] = PiperVoice.load(model_path)
    with wave.open(out_wav, "wb") as w:
        voice.synthesize_wav(text, w)
    return Path(out_wav).stat().st_size > 44


async def _render(piper_cmd: list[str], model_path: Path, text: str, out_wav: str) -> bool:
    """Text to a WAV file with Piper: in-process on Windows when possible, else the piper command."""
    if sys.platform == "win32":
        try:
            if await asyncio.to_thread(_render_in_process, str(model_path), text, out_wav):
                return True
        except Exception:
            pass
    proc = await asyncio.create_subprocess_exec(*piper_cmd, "--model", str(model_path), "--output_file", out_wav,
                                                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE)
    await proc.communicate(input=text.encode())
    return proc.returncode == 0 and Path(out_wav).exists()


class SpeechSynthesizer:
    def __init__(self, voice: str | None = None, speed: float | None = None):
        from app.core.config import get_config
        cfg = get_config()
        self.voice = voice or cfg.get("speech.tts.voice", "en_GB-alan-medium")
        self.speed = speed or cfg.get("speech.tts.speed", 1.05)
        self._proc: subprocess.Popen | None = None
        self._play_proc: asyncio.subprocess.Process | None = None
        self._level_task: asyncio.Task | None = None

    def _stop_levels(self):
        if self._level_task and not self._level_task.done():
            self._level_task.cancel()
        self._level_task = None
        try:
            from app.ui.bridge import send_level
            send_level(0.0)   # end on silence right away (the cancelled task would only do it a moment later)
        except Exception:
            pass

    def interrupt(self):
        self._stop_levels()
        """Immediately stop any active audio playback (Barge-in / Interruption)."""
        if self._play_proc and self._play_proc.returncode is None:
            try:
                self._play_proc.terminate()
            except Exception:
                pass
            self._play_proc = None

    async def speak(self, text: str, max_chars: int = 1500) -> str:
        self.interrupt()
        # Smooth truncation for very long responses
        if len(text) > max_chars:
            text = text[:max_chars].rsplit('.', 1)[0] + "."

        # Strip speaker labels like "KAZ:", "KAZ AI:", "JARVIS:", "AI:" so TTS never reads out speaker names
        import re
        text = re.sub(r'^(?:KAZ\s*AI|KAZ|JARVIS|AI)\s*:\s*', '', text, flags=re.IGNORECASE).strip()
        text = re.sub(r'\bKAZ\b', 'Kaz', text)
        text = re.sub(r'\bKAZ AI\b', 'Kaz AI', text)

        # Simplify iPhone and Samsung device names (e.g. iPhone 15 Pro Max 256GB -> iPhone)
        text = re.sub(r'\biPhone\s+(?:\d+[A-Za-z]*|SE|X[R|S]?)(?:\s+(?:Pro\s*Max|Pro|Plus|Mini))?(?:\s+\d+\s*(?:GB|TB))?', 'iPhone', text, flags=re.IGNORECASE)
        text = re.sub(r'\bSamsung(?:\s+Galaxy)?(?:\s+(?:[A-Z]\d+[A-Za-z0-9]*|Note\s*\d+|Fold\s*\d*|Flip\s*\d*))?(?:\s+(?:Ultra|Plus|FE))?(?:\s+\d+\s*(?:GB|TB))?', 'Samsung', text, flags=re.IGNORECASE)

        from app.audio.ducking import duck_spotify, restore_spotify, should_announce_music_interrupt
        if should_announce_music_interrupt(vol_threshold=0.35) and not any(k in text.lower() for k in ("interrupt", "music", "sorry")):
            from app.core.config import get_config
            user_name = get_config().user_name
            # user_name is already in the preface, so drop a leading "Boss,"/"TMB,"/<user_name> from the message itself.
            body = re.sub(
                rf"^(?:(?:hey|hi|okay|alright)\s+)?(?:boss|tmb|kaz|{re.escape(user_name)})\s*[,!:.\-]*\s*",
                "",
                text.strip(),
                flags=re.IGNORECASE,
            )
            if body and not re.match(r"^(?:I\b|I')", body) and not body[:2].isupper():
                body = body[0].lower() + body[1:]
            text = f"Sorry to interrupt your music, {user_name}, but {body or text}"

        await duck_spotify()

        try:
            out_wav = str(Path(tempfile.gettempdir()) / "kaz-ai-tts.wav")
            model_path = voice_path(self.voice)

            # Download voice model if missing
            if not model_path.exists():
                try:
                    import urllib.request
                    model_path.parent.mkdir(parents=True, exist_ok=True)
                    v_clean = self.voice.replace(".onnx", "")
                    parts = v_clean.split("-")
                    if len(parts) >= 3:
                        locale = parts[0]
                        lang = locale.split("_")[0]
                        speaker = parts[1]
                        quality = parts[2]
                        base_url = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{lang}/{locale}/{speaker}/{quality}"
                        urllib.request.urlretrieve(f"{base_url}/{v_clean}.onnx", str(model_path))
                        urllib.request.urlretrieve(f"{base_url}/{v_clean}.onnx.json", f"{model_path}.json")
                    else:
                        base_url = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium"
                        urllib.request.urlretrieve(f"{base_url}/en_US-lessac-medium.onnx", str(model_path))
                        urllib.request.urlretrieve(f"{base_url}/en_US-lessac-medium.onnx.json", f"{model_path}.json")
                except Exception:
                    pass

            piper_cmd = None
            if shutil.which("piper"):
                piper_cmd = ["piper"]
            elif shutil.which("piper-tts"):
                piper_cmd = ["piper-tts"]
            else:
                try:
                    import piper  # type: ignore
                    piper_cmd = module_command("piper")
                except ImportError:
                    pass

            if piper_cmd and model_path.exists():
                try:
                    await _render(piper_cmd, model_path, text, out_wav)
                    player = shutil.which("paplay") or shutil.which("pw-play") or shutil.which("aplay")
                    if player or sys.platform == "win32":
                        from app.audio.levels import envelope_from_wav, stream_levels
                        envelope = envelope_from_wav(out_wav)   # the waveform follows the reply's real audio
                        if player:
                            self._play_proc = await asyncio.create_subprocess_exec(player, out_wav)
                        else:   # Windows has none of those players
                            from app.audio.playback_windows import WavPlayback
                            self._play_proc = WavPlayback(out_wav)
                        self._level_task = asyncio.create_task(stream_levels(envelope))
                        await self._play_proc.wait()
                        self._stop_levels()
                        self._play_proc = None
                    return "spoken via piper"
                except Exception as e:
                    pass

            # Fallback espeak / spd-say
            if shutil.which("espeak-ng"):
                self._play_proc = await asyncio.create_subprocess_exec("espeak-ng", text)
                await self._play_proc.wait()
                self._play_proc = None
                return "spoken via espeak-ng"
            if shutil.which("espeak"):
                self._play_proc = await asyncio.create_subprocess_exec("espeak", text)
                await self._play_proc.wait()
                self._play_proc = None
                return "spoken via espeak"
            if shutil.which("spd-say"):
                self._play_proc = await asyncio.create_subprocess_exec("spd-say", text)
                await self._play_proc.wait()
                self._play_proc = None
                return "spoken via spd-say"

            return f"[TTS output: {text[:120]}]"
        finally:
            await restore_spotify()

    async def synth_wav(self, text: str, out_wav: str) -> bool:
        """Render text to a wav file with the same Piper voice, without playing it (used for the phone remote)."""
        import re
        text = re.sub(r'^(?:KAZ\s*AI|KAZ|JARVIS|AI)\s*:\s*', '', text, flags=re.IGNORECASE).strip()
        text = re.sub(r'\bKAZ\b', 'Kaz', text)
        model_path = voice_path(self.voice)
        piper_cmd = ["piper"] if shutil.which("piper") else (["piper-tts"] if shutil.which("piper-tts") else None)
        if piper_cmd is None:
            try:
                import piper  # type: ignore  # noqa: F401
                piper_cmd = module_command("piper")
            except ImportError:
                return False
        if not model_path.exists() or not text:
            return False
        return await _render(piper_cmd, model_path, text, out_wav)

    async def speak_sentences(self, text: str) -> str:
        """Stream TTS playback sentence-by-sentence for lower latency."""
        import re
        sentences = re.split(r'(?<=[.!?])\s+', text)
        for sentence in sentences:
            sentence = sentence.strip()
            if sentence:
                await self.speak(sentence)
        return "spoken in sentences"

    async def stop(self):
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
