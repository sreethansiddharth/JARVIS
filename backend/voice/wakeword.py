"""Optional local wake word ("Hey Jarvis"), v0.8. OFF by default (JARVIS_WAKE_WORD=false).

- Runs entirely on this PC with openWakeWord; no audio leaves the machine and none is stored.
- A detection only publishes {"type": "wake"} to the dashboard, which may then START A LISTENING SESSION. The event carries
  no data and nothing in the backend reacts to it: it can never approve, reject or run anything.
- The heavy optional packages (openwakeword, sounddevice) are imported lazily; if they are missing the service reports
  an error and JARVIS runs normally.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Iterable

SAMPLE_RATE = 16000
CHUNK = 1280  # 80 ms of audio, what openWakeWord expects
DEFAULT_MODEL = "hey_jarvis"


class WakeWordService:
    def __init__(self, on_wake: Callable[[], None], logger: Any = None, threshold: float = 0.6,
                 cooldown_seconds: float = 3.0, detector_factory: Callable[[], Any] | None = None,
                 audio_factory: Callable[[], Iterable[Any]] | None = None, clock: Callable[[], float] = time.monotonic):
        self.on_wake = on_wake
        self.logger = logger
        self.threshold = threshold
        self.cooldown = cooldown_seconds
        self._detector_factory = detector_factory or self._default_detector
        self._audio_factory = audio_factory or self._default_audio
        self._clock = clock
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._last_wake = float("-inf")
        self.running = False
        self.error: str | None = None
        self.detections = 0

    # ---- default (real) backends, imported lazily ----
    @staticmethod
    def _default_detector():
        import openwakeword
        from openwakeword.model import Model

        try:
            return Model(wakeword_models=[DEFAULT_MODEL], inference_framework="onnx")
        except Exception:  # model files not downloaded yet
            openwakeword.utils.download_models([DEFAULT_MODEL])
            return Model(wakeword_models=[DEFAULT_MODEL], inference_framework="onnx")

    @staticmethod
    def _default_audio():
        import sounddevice as sd

        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=CHUNK) as stream:
            while True:
                data, _overflow = stream.read(CHUNK)
                yield data[:, 0].copy()

    # ---- lifecycle ----
    def status(self) -> dict:
        return {"enabled": True, "running": self.running, "error": self.error, "model": DEFAULT_MODEL}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wake-word", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
        self.running = False

    def _log(self, type: str, message: str, **data: Any) -> None:
        if self.logger:
            self.logger.log(type, message, **data)

    def _run(self) -> None:
        try:
            detector = self._detector_factory()
            audio = iter(self._audio_factory())
        except ImportError:
            self.error = "Optional packages missing: pip install openwakeword sounddevice (see README)."
            self._log("wake_word_error", self.error)
            return
        except Exception as e:  # noqa: BLE001 - no microphone, model download failed, ...
            self.error = f"Wake word could not start ({type(e).__name__})."
            self._log("wake_word_error", self.error)
            return
        self.running = True
        self._log("wake_word_started", "Wake word listening (local only)", model=DEFAULT_MODEL)
        try:
            for chunk in audio:
                if self._stop.is_set():
                    break
                if self.handle_chunk(detector, chunk):
                    continue
        except Exception as e:  # noqa: BLE001
            self.error = f"Wake word stopped ({type(e).__name__})."
            self._log("wake_word_error", self.error)
        finally:
            self.running = False
            close = getattr(audio, "close", None)
            if close:
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass

    def handle_chunk(self, detector: Any, chunk: Any) -> bool:
        """Score one audio chunk; fires on_wake (once per cooldown) when it passes the threshold."""
        scores = detector.predict(chunk)
        best = max(scores.values(), default=0.0) if isinstance(scores, dict) else float(scores or 0.0)
        now = self._clock()
        if best >= self.threshold and now - self._last_wake >= self.cooldown:
            self._last_wake = now
            self.detections += 1
            self._log("wake_word_detected", "Wake word heard: starting a listening session (does not approve anything)")
            try:
                self.on_wake()
            except Exception:  # noqa: BLE001
                pass
            return True
        return False
