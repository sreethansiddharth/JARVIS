"""v1.21 FreeLLMAPI provider: client, errors, structured-output fallback, Groq fallback, settings and wiring."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.api.main import create_app
from backend.core.config import Settings
from backend.core.llm import (FallbackLLM, FreeLLMAPIClient, GroqClient, LLMError, LLMResponse, make_check_llms,
                              make_llm)
from backend.voice.stt import GroqTranscriber, make_transcriber

from .conftest import TOKEN

H = {"Authorization": f"Bearer {TOKEN}"}
URL = "http://127.0.0.1:3001/v1"


def client(handler, model="qwen/qwen3.8-max:free"):
    return FreeLLMAPIClient("freellmapi-key", model, URL, transport=httpx.MockTransport(handler))


def ok(text="hi", **extra):
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": text, **extra}}]})


# ---------------- the client ----------------
def test_chat_and_tools_use_the_unified_key_and_the_pinned_model():
    seen = []

    def handler(req):
        seen.append((str(req.url), req.headers["authorization"], json.loads(req.content)))
        return ok("Good evening, sir.")

    c = client(handler)
    r = c.generate([{"role": "user", "text": "hello"}],
                   [{"name": "get_current_time", "description": "time", "parameters": {"type": "object", "properties": {}}}],
                   "You are JARVIS")
    assert r.text == "Good evening, sir."
    url, auth, body = seen[0]
    assert url == f"{URL}/chat/completions" and auth == "Bearer freellmapi-key"
    assert body["model"] == "qwen/qwen3.8-max:free" and body["tools"][0]["function"]["name"] == "get_current_time"
    assert "reasoning_effort" not in body  # a Groq/gpt-oss setting, never sent to the router


@pytest.mark.parametrize("status,text,expect_status,retryable", [
    (401, "bad key", 502, None), (404, "no such model", 502, None), (413, "big", 413, False),
    (429, "slow down", 429, True), (500, "oops", 503, True)])
def test_errors_are_clear_and_name_freellmapi(status, text, expect_status, retryable):
    c = client(lambda req: httpx.Response(status, text=text))
    with pytest.raises(LLMError) as e:
        c.generate([{"role": "user", "text": "x"}], [], "")
    assert e.value.status == expect_status and "FreeLLMAPI" in str(e.value) and "Groq" not in str(e.value)
    if retryable is not None:
        assert e.value.retryable is retryable
    assert "freellmapi-key" not in str(e.value)


def test_unreachable_says_to_start_it():
    def boom(req):
        raise httpx.ConnectError("refused")

    with pytest.raises(LLMError) as e:
        client(boom).generate([{"role": "user", "text": "x"}], [], "")
    assert e.value.status == 503 and "Is it running?" in str(e.value) and URL in str(e.value)


def test_structured_output_falls_back_to_plain_json_mode():
    modes = []

    def handler(req):
        body = json.loads(req.content)
        modes.append(body["response_format"]["type"])
        if body["response_format"]["type"] == "json_schema":
            return httpx.Response(400, text="response_format json_schema is not supported by this model")
        assert "JSON Schema" in body["messages"][0]["content"]  # the schema moves into the prompt
        return ok('```json\n{"section_ids": ["a"]}\n```')

    schema = {"type": "object", "properties": {"section_ids": {"type": "array", "items": {"type": "string"}}}}
    assert client(handler).generate_json("pick", schema, "sys") == {"section_ids": ["a"]}
    assert modes == ["json_schema", "json_object"]


def test_json_fallback_not_used_for_quota_bad_key_or_when_strict_works():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(429, text="rate limit")

    with pytest.raises(LLMError) as e:
        client(handler).generate_json("p", {"type": "object"})
    assert e.value.status == 429 and len(calls) == 1
    good = client(lambda req: ok('{"a": 1}'))
    assert good.generate_json("p", {"type": "object"}) == {"a": 1}
    # both modes return prose -> a clear error, after exactly two tries
    n = []
    bad = client(lambda req: n.append(1) or ok("sorry, no"))
    with pytest.raises(LLMError):
        bad.generate_json("p", {"type": "object"})
    assert len(n) == 2


# ---------------- the Groq fallback ----------------
class Fake:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, 0

    def generate(self, messages, tools, system):
        self.calls += 1
        if self.error:
            raise self.error
        return LLMResponse(text=self.result)

    def generate_json(self, prompt, schema, system=""):
        self.calls += 1
        if self.error:
            raise self.error
        return {"r": self.result}


class Log:
    def __init__(self):
        self.entries = []

    def log(self, t, m, **d):
        self.entries.append((t, m, d))


@pytest.mark.parametrize("status", [429, 502, 503])
def test_backup_answers_when_the_primary_is_down_limited_or_failing(status):
    log, backup = Log(), Fake("from groq")
    llm = FallbackLLM(Fake(error=LLMError("x", status)), backup, log, ("FreeLLMAPI", "Groq"))
    assert llm.generate([], [], "").text == "from groq" and llm.generate_json("p", {}) == {"r": "from groq"}
    assert log.entries[0][0] == "llm_fallback" and "Groq answered instead" in log.entries[0][1]


@pytest.mark.parametrize("status", [401, 403, 413])
def test_bad_key_and_oversized_requests_are_not_hidden_by_the_backup(status):
    backup = Fake("from groq")
    llm = FallbackLLM(Fake(error=LLMError("x", status)), backup)
    with pytest.raises(LLMError) as e:
        llm.generate([], [], "")
    assert e.value.status == status and backup.calls == 0
    ok_llm = FallbackLLM(Fake("primary"), backup)
    assert ok_llm.generate([], [], "").text == "primary" and backup.calls == 0


# ---------------- settings and wiring ----------------
def settings_with(settings, **kw):
    return settings.model_copy(update={"jarvis_llm_provider": "freellmapi", "freellmapi_api_key": "freellmapi-key",
                                       "groq_api_key": "", "groq_model": "", **kw})


def test_settings_validate_provider_and_url(settings):
    s = settings_with(settings)
    assert s.llm_provider_label == "FreeLLMAPI" and s.llm_model == "qwen/qwen3.8-max:free" and s.llm_configured
    assert "FREELLMAPI_API_KEY" in s.llm_env_hint
    base = settings.model_dump()
    for url, want in (("http://localhost:3001", "http://localhost:3001/v1"), ("https://llm.example.com/v1/", "https://llm.example.com/v1")):
        assert Settings(**{**base, "freellmapi_base_url": url}).freellmapi_base_url == want
    with pytest.raises(ValidationError):
        Settings(**{**base, "freellmapi_base_url": "http://192.168.1.9:3001"})  # the key would cross the network in clear
    with pytest.raises(ValidationError):
        Settings(**{**base, "jarvis_llm_provider": "nope"})
    assert not settings_with(settings, freellmapi_api_key="").llm_configured


def test_make_llm_picks_freellmapi_and_wraps_groq_only_when_configured(settings):
    plain = make_llm(settings_with(settings))
    assert isinstance(plain, FreeLLMAPIClient)
    both = make_llm(settings_with(settings, groq_api_key="gsk_x", groq_model="openai/gpt-oss-120b"))
    assert isinstance(both, FallbackLLM) and isinstance(both.backup, GroqClient)
    off = make_llm(settings_with(settings, groq_api_key="gsk_x", groq_model="m", freellmapi_fallback_to_groq=False))
    assert isinstance(off, FreeLLMAPIClient)
    pinned = make_llm(settings_with(settings, groq_api_key="gsk_x", groq_model="m"), "some-model")
    assert isinstance(pinned, FreeLLMAPIClient) and pinned._model == "some-model"  # an explicit model: no fallback


def test_check_models_prefer_groq_when_set_so_all_three_differ(settings):
    with_groq = settings_with(settings, groq_api_key="gsk_x", groq_model="openai/gpt-oss-120b")
    v, f, names = make_check_llms(with_groq)
    assert isinstance(v, GroqClient) and isinstance(f, GroqClient)
    assert names == ("qwen/qwen3.8-max:free", "qwen/qwen3.8-27b", "openai/gpt-oss-20b")
    v2, f2, names2 = make_check_llms(settings_with(settings))
    assert isinstance(v2, FreeLLMAPIClient) and names2[1:] == ("auto:smart", "auto:fast")


def test_voice_input_keeps_groq_whisper_and_the_key_is_redacted(settings, tmp_path):
    assert make_transcriber(settings_with(settings)) is None
    t = make_transcriber(settings_with(settings, groq_api_key="gsk_x"))
    assert isinstance(t, GroqTranscriber)
    # the app runs end to end on this provider; its answer shows the provider, never the key
    s = settings_with(settings)
    llm = FreeLLMAPIClient("freellmapi-key", s.freellmapi_model, URL,
                           transport=httpx.MockTransport(lambda req: ok("Online, sir.")))
    c = TestClient(create_app(s, llm=llm))
    assert c.get("/api/status", headers=H).json()["gemini"]["provider"] == "FreeLLMAPI"
    assert c.post("/api/chat", headers=H, json={"message": "hi"}).json()["reply"] == "Online, sir."
    log = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in s.jarvis_log_dir.glob("*.jsonl"))
    assert "freellmapi-key" not in log
