import struct
import time

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.api.ratelimit import RateLimiter
from backend.core.llm import LLMError, LLMResponse
from backend.voice.stt import MAX_AUDIO_BYTES, clean_transcript, normalise_mime
from backend.voice.wakeword import WakeWordService

from .conftest import TOKEN
from .test_agent import FakeLLM, log_text
from .test_approvals import approve, pending_ids

H = {"Authorization": f"Bearer {TOKEN}"}


def wav(n_samples=1600, rate=16000):
    data = b"\x00\x00" * n_samples
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
            + b"data" + struct.pack("<I", len(data)) + data)


class FakeSTT:
    def __init__(self, text="hello world", exc=None):
        self.text, self.exc, self.calls = text, exc, []

    def transcribe(self, audio, mime):
        self.calls.append((len(audio), mime))
        if self.exc:
            raise self.exc
        return self.text


def make(settings, stt=None, **kw):
    return TestClient(create_app(settings, llm=FakeLLM([LLMResponse(text="ok")] * 30), transcriber=stt, **kw))


def post(c, body, ctype="audio/wav", headers=H):
    return c.post("/api/voice/transcribe", content=body, headers={**headers, "Content-Type": ctype})


# ---------------- status ----------------
def test_status_reports_capabilities(settings):
    with make(settings, FakeSTT()) as c:
        s = c.get("/api/voice/status", headers=H).json()
        assert s["server_stt"] is True and s["max_seconds"] == 60
        assert s["wake_word"] == {"enabled": False, "running": False, "error": None}
        assert c.get("/api/voice/status").status_code == 401
    settings.gemini_api_key = ""
    with TestClient(create_app(settings)) as c2:
        assert c2.get("/api/voice/status", headers=H).json()["server_stt"] is False


# ---------------- transcription endpoint ----------------
def test_transcribe_requires_auth(settings):
    with make(settings, FakeSTT()) as c:
        assert post(c, wav(), headers={}).status_code == 401


def test_transcribe_returns_clean_text_only(settings):
    stt = FakeSTT("  hello \n  there   world ")
    with make(settings, stt) as c:
        r = post(c, wav())
    assert r.status_code == 200 and r.json() == {"text": "hello there world", "empty": False}
    assert stt.calls == [(len(wav()), "audio/wav")]


def test_empty_transcript_is_flagged(settings):
    with make(settings, FakeSTT("   ")) as c:
        assert post(c, wav()).json() == {"text": "", "empty": True}


@pytest.mark.parametrize("ctype,expected", [
    ("audio/wav", "audio/wav"), ("audio/x-wav", "audio/wav"), ("audio/mp4;codecs=mp4a.40.2", "audio/mp4"),
    ("audio/x-m4a", "audio/mp4"), ("AUDIO/MPEG", "audio/mp3"), ("audio/ogg; codecs=opus", "audio/ogg"),
])
def test_mime_types_are_normalised(ctype, expected):
    assert normalise_mime(ctype) == expected


@pytest.mark.parametrize("ctype", ["audio/webm", "video/mp4", "application/json", "text/plain", "", "image/png"])
def test_unsupported_content_types_are_415(settings, ctype):
    stt = FakeSTT()
    with make(settings, stt) as c:
        assert post(c, wav(), ctype=ctype or "application/x-nothing").status_code == 415
    assert stt.calls == []  # never reaches the transcriber


def test_empty_body_and_fake_wav_are_rejected(settings):
    stt = FakeSTT()
    with make(settings, stt) as c:
        assert post(c, b"").status_code == 400
        assert post(c, b"this is not a wav file at all").status_code == 415
        assert post(c, b"RIFF....XXXX" + b"\x00" * 50).status_code == 415
    assert stt.calls == []


def test_oversized_audio_is_413_and_never_transcribed(settings):
    stt = FakeSTT()
    with make(settings, stt) as c:
        r = post(c, b"RIFF" + b"\x00" * (MAX_AUDIO_BYTES + 10), ctype="audio/mpeg")
        assert r.status_code == 413
        assert post(c, wav(), ctype="audio/wav").status_code == 200  # server still healthy afterwards
    assert len(stt.calls) == 1


def test_no_transcriber_is_503_with_instructions(settings):
    settings.gemini_api_key = ""
    with TestClient(create_app(settings)) as c:
        r = post(c, wav())
    assert r.status_code == 503 and "GEMINI_API_KEY" in r.json()["detail"]


@pytest.mark.parametrize("status", [429, 502, 503])
def test_gemini_errors_become_clear_responses(settings, status):
    with make(settings, FakeSTT(exc=LLMError("clear message", status))) as c:
        r = post(c, wav())
        assert c.get("/api/health").status_code == 200
    assert r.status_code == status and r.json()["detail"] == "clear message"
    assert "llm_error" in log_text(settings)


def test_unexpected_failure_is_a_generic_500_without_details(settings):
    with make(settings, FakeSTT(exc=RuntimeError("secret internal detail"))) as c:
        r = post(c, wav())
    assert r.status_code == 500 and "secret internal detail" not in r.text
    assert "voice_error" in log_text(settings)


def test_transcription_is_rate_limited(settings):
    with make(settings, FakeSTT()) as c:
        c.app.state.voice_limiter = RateLimiter(3, 60)
        codes = [post(c, wav()).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


def test_transcript_text_is_not_written_to_the_log(settings):
    with make(settings, FakeSTT("my private spoken sentence")) as c:
        post(c, wav())
    text = log_text(settings)
    assert "voice_transcribed" in text and "my private spoken sentence" not in text and '"chars": 26' in text


def test_clean_transcript_caps_length():
    assert clean_transcript("a " * 5000).count("a") <= 1000 and len(clean_transcript("x" * 5000)) == 2000
    assert clean_transcript(None) == ""


# ---------------- voice never approves ----------------
def test_chat_records_voice_input_and_rejects_other_values(settings):
    with make(settings) as c:
        assert c.post("/api/chat", json={"message": "hello", "input": "voice"}, headers=H).status_code == 200
        assert c.post("/api/chat", json={"message": "hello", "input": "telepathy"}, headers=H).status_code == 422
    assert '"input": "voice"' in log_text(settings)


def test_only_unmistakable_spoken_commands_count(settings):
    """v1.14: saying "approve" approves (in code). Sentences that just mention it, or a bare "yes", do not."""
    with make(settings) as c:
        r = c.app.state.approvals.propose("create_folder", {"path": "voice-folder"})
        for phrase in ("yes", "go ahead, do it", "what does approve mean?", "should I approve the folder thing",
                       "Approve action " + r["action_id"]):
            assert c.post("/api/chat", json={"message": phrase, "input": "voice"}, headers=H).status_code == 200
        assert pending_ids(c) == [r["action_id"]] and not (settings.jarvis_workspace / "voice-folder").exists()
        assert c.post("/api/chat", json={"message": "Yes, approve it.", "input": "voice"}, headers=H).status_code == 200
        assert pending_ids(c) == [] and (settings.jarvis_workspace / "voice-folder").is_dir()
        assert "spoken_decision" in log_text(settings)


def test_the_model_has_no_way_to_approve_and_is_told_so(settings):
    from backend.tools.registry import build_default_registry

    names = {t.name for t in build_default_registry().all()}
    assert not any(w in n for n in names for w in ("approve", "confirm", "accept"))
    llm = FakeLLM([LLMResponse(text="hi")])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.post("/api/chat", json={"message": "hi"}, headers=H)
    system = llm.seen[0][2]
    assert "YOU can never approve or reject anything" in system and "tapping Approve" in system


# ---------------- wake word ----------------
class FakeDetector:
    def __init__(self, scores):
        self.scores, self.i = list(scores), 0

    def predict(self, chunk):
        s = self.scores[min(self.i, len(self.scores) - 1)]
        self.i += 1
        return {"hey_jarvis": s}


def test_wake_word_is_off_by_default(settings):
    with make(settings) as c:
        assert c.app.state.wake is None
        assert c.get("/api/voice/status", headers=H).json()["wake_word"]["enabled"] is False
    assert "wake_word_started" not in log_text(settings) and "wake_word_detected" not in log_text(settings)


def test_service_threshold_and_cooldown():
    t = {"now": 100.0}
    fired = []
    svc = WakeWordService(on_wake=lambda: fired.append(1), threshold=0.6, cooldown_seconds=3.0, clock=lambda: t["now"])
    det = FakeDetector([0.1])
    assert svc.handle_chunk(det, b"x") is False and fired == []
    det.scores = [0.9]
    assert svc.handle_chunk(det, b"x") is True and fired == [1]
    t["now"] += 1.0
    assert svc.handle_chunk(det, b"x") is False  # still cooling down
    t["now"] += 2.5
    assert svc.handle_chunk(det, b"x") is True and fired == [1, 1]
    det.scores = [0.59]
    t["now"] += 10
    assert svc.handle_chunk(det, b"x") is False  # just under the threshold


def test_service_thread_runs_stops_and_survives_callback_errors():
    fired = []

    def on_wake():
        fired.append(1)
        raise RuntimeError("listener blew up")

    def audio():
        for _ in range(1000):
            time.sleep(0.005)
            yield b"chunk"

    svc = WakeWordService(on_wake=on_wake, detector_factory=lambda: FakeDetector([0.9]), audio_factory=audio,
                          cooldown_seconds=0.0)
    svc.start()
    deadline = time.time() + 3
    while not fired and time.time() < deadline:
        time.sleep(0.01)
    assert fired and svc.running and svc.error is None
    svc.stop()
    assert svc.running is False


@pytest.mark.parametrize("exc,needle", [(ImportError("no module"), "Optional packages missing"),
                                        (OSError("no microphone"), "could not start")])
def test_service_reports_problems_instead_of_crashing(exc, needle):
    def broken():
        raise exc

    svc = WakeWordService(on_wake=lambda: None, detector_factory=broken, audio_factory=lambda: iter([]))
    svc.start()
    svc._thread.join(3)
    assert svc.running is False and needle in svc.error


def test_enabled_wake_word_only_tells_the_dashboard_to_start_listening(settings):
    settings.jarvis_wake_word = True
    holder = {}

    class Fake:
        def __init__(self, on_wake, logger=None, threshold=0.6):
            self.on_wake, self.started, self.stopped = on_wake, False, False
            holder["svc"] = self

        def start(self):
            self.started = True

        def stop(self):
            self.stopped = True

        def status(self):
            return {"enabled": True, "running": True, "error": None, "model": "hey_jarvis"}

    with make(settings, wake_factory=Fake) as c:
        svc = holder["svc"]
        assert svc.started and c.get("/api/voice/status", headers=H).json()["wake_word"]["running"] is True
        pend = c.app.state.approvals.propose("create_folder", {"path": "wake-test"})
        with c.websocket_connect("/ws") as s:
            s.send_json({"type": "auth", "token": TOKEN})
            assert s.receive_json() == {"type": "ready"}
            svc.on_wake()
            seen = []
            for _ in range(30):
                ev = s.receive_json()
                seen.append(ev)
                if ev["type"] == "wake":
                    break
            assert {"type": "wake"} in seen  # an empty event: no data, no action
        assert pending_ids(c) == [pend["action_id"]]  # still pending
        assert not (settings.jarvis_workspace / "wake-test").exists()
        assert "action_approved" not in log_text(settings)
    assert svc.stopped is True


# ---------------------------------------------------------------- v1.12 wake greeting
def test_time_greeting():
    from datetime import datetime

    from backend.voice.greet import time_greeting

    assert time_greeting("Sreethan", datetime(2026, 10, 28, 7)) == "Good morning, Sreethan."
    assert time_greeting("Sreethan", datetime(2026, 10, 28, 13)) == "Good afternoon, Sreethan."
    assert time_greeting("Sreethan", datetime(2026, 10, 28, 20)) == "Good evening, Sreethan."
    assert time_greeting("Sreethan", datetime(2026, 10, 28, 1)) == "Still up, Sreethan? I'm here."


def test_wake_without_a_local_dashboard_greets_on_the_pc(settings):
    from fastapi.testclient import TestClient

    from backend.api.main import create_app

    holder, spoken, opened = {}, [], []

    class FakeWake:
        def __init__(self, on_wake, **kw):
            holder["fire"] = on_wake

        def start(self):
            pass

        def stop(self):
            pass

        def status(self):
            return {"enabled": True, "running": True, "error": None}

    settings.jarvis_wake_word = True
    with TestClient(create_app(settings, wake_factory=FakeWake, pc_speak=spoken.append, open_browser=opened.append)):
        holder["fire"]()
    assert len(spoken) == 1 and spoken[0].endswith("Opening your dashboard.") and ", sir" in spoken[0]
    assert opened == ["http://127.0.0.1:5000/"]


def test_gemini_chat_still_uses_groq_whisper_for_voice_when_a_groq_key_is_set(settings):
    """Gemini audio transcription took 56-69 s for a 3 s clip (2026-12-12); Whisper on Groq took 1.8 s."""
    from backend.voice.stt import GeminiTranscriber, GroqTranscriber, make_transcriber

    settings.jarvis_llm_provider, settings.gemini_model = "gemini", "gemini-x"
    settings.groq_api_key = ""
    assert isinstance(make_transcriber(settings), GeminiTranscriber)  # no Groq key: Gemini as before
    settings.groq_api_key = "gsk_fake_key_for_tests"
    assert isinstance(make_transcriber(settings), GroqTranscriber)
