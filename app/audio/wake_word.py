"""Optional local wake word listener ("Hey KAZ") using openwakeword."""
from __future__ import annotations

import asyncio
import inspect
import logging
import math
import time
from typing import Any, Callable, Optional

import numpy as np

logger = logging.getLogger(__name__)


class WakeWordListener:
    """Listen for a local wake word and invoke a callback with cooldown debouncing."""

    def __init__(
        self,
        on_wake: Callable[..., Any],
        model_name: str = "hey_jarvis",
        threshold: float = 0.5,
        cooldown_seconds: float = 2.5,
        sample_rate: int = 16000,
        chunk_samples: int = 1280,
        detector: Optional[Callable[[np.ndarray], dict[str, float] | float]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.on_wake = on_wake
        self.model_name = model_name
        self.threshold = threshold
        self.cooldown_seconds = cooldown_seconds
        self.sample_rate = sample_rate
        self.chunk_samples = chunk_samples
        self._detector = detector
        self._clock = clock

        self._last_trigger_at: float = -math.inf
        self._running: bool = False
        self._stream: Any = None
        self._oww_model: Any = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    @staticmethod
    def is_available() -> bool:
        """Return True if openwakeword and sounddevice are installed."""
        try:
            import openwakeword  # noqa: F401
            import sounddevice  # noqa: F401
            return True
        except ImportError:
            return False

    @staticmethod
    def is_vad_fallback_available() -> bool:
        """Return True if sounddevice and Silero VAD are available for STT wake-word fallback."""
        try:
            import sounddevice  # noqa: F401
            from app.audio.vad import SileroVAD  # noqa: F401
            return True
        except Exception:
            return False

    @property
    def is_running(self) -> bool:
        return self._running

    def _build_default_detector(self) -> Optional[Callable[[np.ndarray], dict[str, float]]]:
        if self.is_available():
            try:
                from openwakeword.model import Model  # type: ignore[import-not-found]

                self._oww_model = Model(wakeword_models=[self.model_name])
                return self._oww_model.predict
            except Exception as exc:
                logger.warning("Failed to initialize openwakeword model %r: %s", self.model_name, exc)
                self._oww_model = None
        return self._build_vad_stt_detector()

    def _build_vad_stt_detector(self) -> Optional[Callable[[np.ndarray], dict[str, float]]]:
        """Fallback wake-word detector using Silero VAD + SpeechRecognizer when openwakeword is absent."""
        if not self.is_vad_fallback_available():
            return None
        try:
            import queue
            import re
            import tempfile
            import threading
            import wave
            from app.audio.vad import SileroVAD

            vad = SileroVAD(threshold=0.5, sample_rate=self.sample_rate)
            speech_buf: list[np.ndarray] = []
            in_speech = False
            silence_chunks = 0
            audio_q: queue.Queue[bytes] = queue.Queue(maxsize=4)
            wake_re = re.compile(r"\b(?:hey|hi|ok|okay)?\s*(?:kaz|cars|caz|kas)\b", re.IGNORECASE)

            def _worker() -> None:
                from app.audio.stt import SpeechRecognizer
                stt = SpeechRecognizer()
                while self._running:
                    try:
                        pcm = audio_q.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    try:
                        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
                            with wave.open(tmp.name, "wb") as wf:
                                wf.setnchannels(1)
                                wf.setsampwidth(2)
                                wf.setframerate(self.sample_rate)
                                wf.writeframes(pcm)
                            if self._loop and self._loop.is_running():
                                fut = asyncio.run_coroutine_threadsafe(stt.transcribe(tmp.name), self._loop)
                                text = (fut.result(timeout=8.0) or "").strip()
                            else:
                                text = asyncio.run(stt.transcribe(tmp.name)).strip()
                        if text and wake_re.search(text):
                            now = self._clock()
                            if (now - self._last_trigger_at) >= self.cooldown_seconds:
                                self._last_trigger_at = now
                                self._invoke_callback("hey_kaz", 1.0)
                    except Exception as exc:
                        logger.debug("Wake word STT fallback error: %s", exc)

            def _detect_vad(audio: np.ndarray) -> dict[str, float]:
                nonlocal in_speech, silence_chunks, speech_buf
                # Silero expects 512-sample windows at 16kHz
                prob = 0.0
                for start in range(0, len(audio) - 511, 512):
                    prob = max(prob, vad.process_chunk(audio[start : start + 512]))
                if prob >= 0.5:
                    in_speech = True
                    silence_chunks = 0
                    speech_buf.append(audio.copy())
                    # Cap buffered wake utterance at ~2.4s (30 * 80ms)
                    if len(speech_buf) >= 30:
                        pcm = np.concatenate(speech_buf).tobytes()
                        speech_buf.clear()
                        in_speech = False
                        try:
                            audio_q.put_nowait(pcm)
                        except queue.Full:
                            pass
                elif in_speech:
                    silence_chunks += 1
                    speech_buf.append(audio.copy())
                    if silence_chunks >= 5:
                        if len(speech_buf) >= 4:
                            pcm = np.concatenate(speech_buf).tobytes()
                            try:
                                audio_q.put_nowait(pcm)
                            except queue.Full:
                                pass
                        speech_buf.clear()
                        in_speech = False
                        silence_chunks = 0
                return {}

            t = threading.Thread(target=_worker, name="kaz-wake-stt", daemon=True)
            self._worker_thread = t
            t.start()
            logger.info("Wake word listener using built-in Silero VAD + STT fallback ('Hey KAZ').")
            return _detect_vad
        except Exception as exc:
            logger.warning("Failed to initialize VAD+STT wake word fallback: %s", exc)
            return None

    def _invoke_callback(self, label: str, score: float) -> None:
        try:
            sig = inspect.signature(self.on_wake)
            accepts_args = any(
                p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                for p in sig.parameters.values()
            )
            result = self.on_wake(label, score) if accepts_args else self.on_wake()
            if inspect.isawaitable(result):
                if self._loop and self._loop.is_running():
                    self._loop.call_soon_threadsafe(asyncio.create_task, result)
                else:
                    try:
                        loop = asyncio.get_running_loop()
                        loop.create_task(result)
                    except RuntimeError:
                        logger.warning("Async wake callback invoked without a running event loop")
        except Exception as exc:
            logger.exception("Wake word callback failed: %s", exc)

    def process_frame(self, frame: bytes | np.ndarray) -> Optional[tuple[str, float]]:
        """Score a single 16kHz mono int16 audio frame and trigger on_wake if above threshold."""
        if self._detector is None:
            return None

        if isinstance(frame, (bytes, bytearray, memoryview)):
            audio = np.frombuffer(frame, dtype=np.int16)
        else:
            audio = np.asarray(frame, dtype=np.int16).reshape(-1)

        if audio.size == 0:
            return None

        raw_scores = self._detector(audio)
        if isinstance(raw_scores, (int, float)):
            scores: dict[str, float] = {self.model_name: float(raw_scores)}
        elif isinstance(raw_scores, dict) and raw_scores:
            scores = {str(k): float(v) for k, v in raw_scores.items()}
        else:
            return None

        best_label, best_score = max(scores.items(), key=lambda item: item[1])
        if best_score < self.threshold:
            return None

        now = self._clock()
        if (now - self._last_trigger_at) < self.cooldown_seconds:
            return None

        self._last_trigger_at = now
        self._invoke_callback(best_label, best_score)
        return best_label, best_score

    def start(self) -> bool:
        """Start listening on the default microphone. Returns False if unavailable."""
        if self._running:
            return True

        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            self._loop = None

        self._running = True
        if self._detector is None:
            self._detector = self._build_default_detector()
        if self._detector is None:
            self._running = False
            logger.info("Wake word listener disabled: openwakeword/sounddevice unavailable.")
            return False

        try:
            import sounddevice as sd  # type: ignore[import-not-found]
        except ImportError:
            self._running = False
            logger.info("Wake word listener disabled: sounddevice unavailable.")
            return False

        def _audio_callback(indata: np.ndarray, _frames: int, _time_info: Any, status: Any) -> None:
            if status:
                logger.debug("Wake word audio stream status: %s", status)
            self.process_frame(indata[:, 0] if indata.ndim > 1 else indata)

        try:
            self._stream = sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="int16",
                blocksize=self.chunk_samples,
                callback=_audio_callback,
            )
            self._stream.start()
            return True
        except Exception as exc:
            logger.warning("Failed to start wake word audio stream: %s", exc)
            self.stop()
            return False

    def stop(self) -> None:
        """Stop the microphone stream if running."""
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception as exc:
                logger.debug("Error closing wake word stream: %s", exc)
            finally:
                self._stream = None
