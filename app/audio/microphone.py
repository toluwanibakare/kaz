"""Microphone handling: cross-platform audio capture with Silero VAD gating.

Default: Fedora Linux / PipeWire / PulseAudio (`pactl`, `parec`, `ffmpeg`).
Windows / macOS fallback: `sounddevice` (PortAudio) when installed via `[stt]`.
"""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from app.audio.vad import VADSegmenter


def _is_windows() -> bool:
    return sys.platform in ("win32", "cygwin")


def _default_wav_path(filename: str) -> str:
    if _is_windows():
        return str(Path(tempfile.gettempdir()) / filename)
    return f"/tmp/{filename}"


@dataclass
class MicInfo:
    name: str
    is_default: bool
    state: str


class _SoundDeviceRecording:
    """Handle returned by Microphone.start_recording on Windows."""

    def __init__(self, path: str, max_duration: int):
        self.path = path
        self.max_duration = max_duration
        self.returncode: Optional[int] = None
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        import numpy as np
        import sounddevice as sd

        rate = 16000
        frames: list[np.ndarray] = []

        def callback(indata, _frame_count, _time_info, _status):
            frames.append(indata.copy())

        try:
            with sd.InputStream(samplerate=rate, channels=1, dtype="int16", callback=callback):
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=float(self.max_duration))
                except asyncio.TimeoutError:
                    pass
            pcm = np.concatenate(frames, axis=0).tobytes() if frames else b""
            with wave.open(self.path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(rate)
                wf.writeframes(pcm)
            self.returncode = 0
        except Exception:
            self.returncode = 1

    async def stop(self) -> None:
        self._stop.set()
        await self._task


class Microphone:
    def __init__(self):
        self.recording = False

    def list_sources(self) -> list[MicInfo]:
        """List available audio input sources."""
        if _is_windows():
            try:
                import sounddevice as sd
                devices = sd.query_devices()
                default_idx = sd.default.device[0] if sd.default.device else None
                infos = []
                for idx, dev in enumerate(devices):
                    if int(dev.get("max_input_channels", 0)) > 0:
                        infos.append(
                            MicInfo(
                                name=str(dev.get("name", f"Device {idx}")),
                                is_default=(idx == default_idx),
                                state="available",
                            )
                        )
                return infos
            except Exception:
                return []

        try:
            out = subprocess.check_output(["pactl", "list", "sources", "short"], text=True)
            infos = []
            for line in out.strip().splitlines():
                parts = line.split()
                if len(parts) >= 2:
                    infos.append(MicInfo(name=parts[1], is_default=False, state="unknown"))
            return infos
        except Exception:
            return []

    def default_source(self) -> Optional[str]:
        if _is_windows():
            try:
                import sounddevice as sd
                dev = sd.query_devices(kind="input")
                name = dev.get("name") if isinstance(dev, dict) else None
                return str(name) if name else None
            except Exception:
                return None

        try:
            out = subprocess.check_output(["pactl", "get-default-source"], text=True).strip()
            return out if out else None
        except Exception:
            try:
                out = subprocess.check_output(["pactl", "info"], text=True)
                for line in out.splitlines():
                    if "Default Source" in line:
                        return line.split(":", 1)[1].strip()
            except Exception:
                pass
            return None

    async def check_available(self) -> tuple[bool, str]:
        if _is_windows():
            try:
                import sounddevice  # noqa: F401
            except ImportError:
                return False, "sounddevice not installed. Run: pip install -e \".[stt]\""
            src = self.default_source()
            if not src:
                return False, "No default microphone found."
            return True, f"Microphone ready: {src}"

        src = self.default_source()
        if not src:
            return False, "No default microphone found. Check PipeWire/WirePlumber."
        if shutil.which("arecord"):
            try:
                out = subprocess.check_output(["arecord", "-l"], text=True)
                if "card" not in out.lower():
                    return False, "No capture hardware devices found (arecord -l empty)."
            except Exception as e:
                return False, f"arecord failed: {e}"
        return True, f"Microphone ready: {src}"

    async def start_recording(
        self,
        path: Optional[str] = None,
        max_duration: int = 30,
    ):
        """Record audio to WAV via sounddevice (Windows) or ffmpeg/pulse (Linux)."""
        target_path = path or _default_wav_path("kaz-ai-recording.wav")
        self.recording = True
        if _is_windows():
            try:
                import sounddevice  # noqa: F401
            except ImportError as exc:
                self.recording = False
                raise RuntimeError("sounddevice not found - install via pip install -e '.[stt]'") from exc
            return _SoundDeviceRecording(target_path, max_duration)

        if not shutil.which("ffmpeg"):
            self.recording = False
            raise RuntimeError("ffmpeg not found - install via sudo dnf install ffmpeg")
        cmd = ["ffmpeg", "-y", "-f", "pulse", "-i", "default", "-t", str(max_duration), target_path]
        return await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

    async def stop_recording(self, proc):
        if isinstance(proc, _SoundDeviceRecording):
            await proc.stop()
        elif proc and proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2)
            except asyncio.TimeoutError:
                proc.kill()
        self.recording = False

    async def _record_with_vad_windows(
        self,
        output_path: str,
        max_duration: float,
        segmenter: VADSegmenter,
        overlay_cb: Optional[callable],
    ) -> Tuple[bool, str]:
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError("sounddevice not found - install via pip install -e '.[stt]'") from exc

        from app.audio.levels import MicMeter
        from app.ui.bridge import send_level

        meter = MicMeter()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.recording = True
        full_pcm = bytearray()

        def callback(indata, _frame_count, _time_info, _status):
            loop.call_soon_threadsafe(queue.put_nowait, bytes(indata))

        deadline = loop.time() + max_duration
        try:
            with sd.RawInputStream(
                samplerate=16000,
                blocksize=512,
                channels=1,
                dtype="int16",
                callback=callback,
            ):
                while True:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        break
                    try:
                        frame = await asyncio.wait_for(queue.get(), timeout=min(0.25, remaining))
                    except asyncio.TimeoutError:
                        continue
                    full_pcm.extend(frame)
                    send_level(meter.level(frame))
                    state, _prob = segmenter.push_frame(frame)
                    if state in ("speech_start", "speech_continue"):
                        if overlay_cb and state == "speech_start":
                            overlay_cb("Listening...", "Speech detected...")
                    if state == "speech_end":
                        break
        finally:
            self.recording = False
            try:
                send_level(0.0)
            except Exception:
                pass

        return self._finalize_vad_wav(output_path, segmenter, full_pcm)

    def _finalize_vad_wav(
        self,
        output_path: str,
        segmenter: VADSegmenter,
        full_pcm: bytearray,
    ) -> Tuple[bool, str]:
        min_speech_bytes = int(16000 * 0.3 * 2)  # 0.3 sec = 9600 bytes
        if len(segmenter.speech_audio) >= min_speech_bytes:
            audio_to_write = segmenter.speech_audio
        elif len(full_pcm) >= min_speech_bytes:
            audio_to_write = full_pcm
        else:
            return False, "No audio captured (too short)."

        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        with wave.open(output_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(audio_to_write)
        return True, output_path

    async def record_with_vad(
        self,
        output_path: Optional[str] = None,
        max_duration: float = 10.0,
        vad_segmenter: Optional[VADSegmenter] = None,
        overlay_cb: Optional[callable] = None,
    ) -> Tuple[bool, str]:
        """Stream audio, run Silero VAD, and stop when the speech turn finishes."""
        target_path = output_path or _default_wav_path("kaz-ai-voice.wav")
        segmenter = vad_segmenter or VADSegmenter()
        segmenter.reset()

        if _is_windows():
            return await self._record_with_vad_windows(target_path, max_duration, segmenter, overlay_cb)

        # parec starts much faster than ffmpeg, so less of the first word is lost.
        if shutil.which("parec"):
            cmd = ["parec", "--rate=16000", "--channels=1", "--format=s16le", "--latency-msec=30"]
        elif shutil.which("ffmpeg"):
            cmd = [
                "ffmpeg", "-y", "-loglevel", "quiet", "-f", "pulse", "-i", "default",
                "-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1",
            ]
        else:
            raise RuntimeError("Neither parec nor ffmpeg found")

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )

        from app.audio.levels import MicMeter
        from app.ui.bridge import send_level

        meter = MicMeter()
        self.recording = True
        chunk_size = 1024  # 512 samples at 16kHz 16-bit PCM = 32ms
        loop_start = asyncio.get_running_loop().time()
        full_pcm = bytearray()

        try:
            while True:
                now = asyncio.get_running_loop().time()
                if (now - loop_start) >= max_duration:
                    break

                try:
                    # Silero needs exact 512-sample frames; a plain read() can return a partial chunk.
                    frame = await proc.stdout.readexactly(chunk_size)
                except asyncio.IncompleteReadError:
                    break

                full_pcm.extend(frame)
                send_level(meter.level(frame))
                state, _prob = segmenter.push_frame(frame)

                if state in ("speech_start", "speech_continue"):
                    if overlay_cb and state == "speech_start":
                        overlay_cb("Listening...", "Speech detected...")

                if state == "speech_end":
                    break
        finally:
            self.recording = False
            try:
                send_level(0.0)
            except Exception:
                pass
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=0.5)
                except asyncio.TimeoutError:
                    proc.kill()

        return self._finalize_vad_wav(target_path, segmenter, full_pcm)
