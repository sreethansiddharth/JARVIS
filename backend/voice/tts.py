"""Natural voice (v1.18): Canopy Labs' Orpheus text-to-speech, served by Groq.

The dashboard asks for audio of a reply; if anything goes wrong it falls back to the browser's own voice, so speaking
never depends on this. Groq requires the account owner to accept Orpheus's terms once in the Groq console; until then
`status()` says so and nothing is retried on every reply.
"""
from __future__ import annotations

import threading
import time

MODEL = "canopylabs/orpheus-v1-english"
VOICES = ("daniel", "troy", "austin", "autumn", "diana", "hannah")
DEFAULT_VOICE = "daniel"
MAX_CHARS = 1200
TERMS_URL = "https://console.groq.com/playground?model=canopylabs%2Forpheus-v1-english"
RECHECK_SECONDS = 600  # after a "terms not accepted" answer, ask Groq again at most every 10 minutes


class TTSError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


class OrpheusTTS:
    def __init__(self, api_key: str, logger=None, http=None, clock=time.monotonic) -> None:
        import httpx

        self.logger, self.clock = logger, clock
        self.http = http or httpx.Client(base_url="https://api.groq.com/openai/v1", timeout=60,
                                         headers={"Authorization": f"Bearer {api_key}"})
        self._lock = threading.Lock()
        self.state = "unknown"  # unknown | ok | needs_terms | error
        self._blocked_until = 0.0

    def status(self) -> dict:
        return {"state": self.state, "voices": list(VOICES), "terms_url": TERMS_URL if self.state == "needs_terms" else None}

    def speak(self, text: str, voice: str = DEFAULT_VOICE) -> bytes:
        text = " ".join(text.split())[:MAX_CHARS]
        if not text:
            raise TTSError(400, "Nothing to say.")
        if voice not in VOICES:
            voice = DEFAULT_VOICE
        with self._lock:
            if self.state == "needs_terms" and self.clock() < self._blocked_until:
                raise TTSError(409, "The natural voice needs its terms accepted in the Groq console first.")
        try:
            r = self.http.post("/audio/speech", json={"model": MODEL, "voice": voice, "input": text,
                                                      "response_format": "wav"})
        except Exception as e:  # noqa: BLE001
            raise TTSError(503, f"Could not reach Groq ({type(e).__name__}).") from None
        if r.status_code == 200 and r.content:
            self.state = "ok"
            return r.content
        if r.status_code == 400 and "terms" in r.text.lower():
            with self._lock:
                if self.state != "needs_terms" and self.logger:
                    self.logger.log("tts_needs_terms", "Natural voice needs its terms accepted in the Groq console")
                self.state, self._blocked_until = "needs_terms", self.clock() + RECHECK_SECONDS
            raise TTSError(409, "The natural voice needs its terms accepted in the Groq console first.")
        self.state = "error"
        raise TTSError(502, f"The natural voice failed (Groq said {r.status_code}).")
