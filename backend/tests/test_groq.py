import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.config import Settings
from backend.core.llm import (GeminiClient, GroqClient, LLMError, ToolCall, make_llm, map_groq_error,
                              to_openai_messages)
from backend.voice.stt import GeminiTranscriber, GroqTranscriber, make_transcriber

from .conftest import TOKEN

H = {"Authorization": f"Bearer {TOKEN}"}
TOOLS = [{"name": "list_files", "description": "List files.", "parameters": {"type": "object", "properties": {}}}]


def mock(handler):
    """A GroqClient whose HTTP calls go to `handler(request) -> httpx.Response`; records request bodies."""
    seen = []

    def h(req):
        seen.append(json.loads(req.content) if req.headers.get("content-type", "").startswith("application/json")
                    else req)
        return handler(req)

    return GroqClient("gsk_test", "openai/gpt-oss-120b", transport=httpx.MockTransport(h)), seen


def reply(message, status=200):
    return lambda req: httpx.Response(status, json={"choices": [{"message": message}]})


# ---------------------------------------------------------------- message conversion
def test_conversation_with_tool_calls_maps_ids_and_roles():
    msgs = [
        {"role": "user", "text": "what's here?"},
        {"role": "model", "text": "", "calls": [ToolCall("list_files", {"path": "."}), ToolCall("read_file", {"p": 1})],
         "raw": {"tool_calls": [{"id": "abc"}, {"id": "def"}]}},
        {"role": "tool", "name": "read_file", "result": {"ok": True, "text": "x"}},
        {"role": "tool", "name": "list_files", "result": {"ok": True, "files": []}},
        {"role": "model", "text": "Done.", "calls": [], "raw": None},
    ]
    out = to_openai_messages(msgs, "be brief")
    assert [m["role"] for m in out] == ["system", "user", "assistant", "tool", "tool", "assistant"]
    tcs = out[2]["tool_calls"]
    assert [t["id"] for t in tcs] == ["abc", "def"] and json.loads(tcs[0]["function"]["arguments"]) == {"path": "."}
    assert out[3]["tool_call_id"] == "def" and out[4]["tool_call_id"] == "abc"  # matched by name, not position


def test_unanswered_tool_calls_get_a_placeholder_and_ids_are_made_up_when_missing():
    # e.g. the planner only answers submit_plan, or Gemini-era history without ids
    msgs = [{"role": "user", "text": "plan"},
            {"role": "model", "text": "", "calls": [ToolCall("think", {}), ToolCall("submit_plan", {})], "raw": None},
            {"role": "tool", "name": "submit_plan", "result": {"ok": False}},
            {"role": "user", "text": "again"}]
    out = to_openai_messages(msgs, "")
    ids = {t["id"] for t in out[1]["tool_calls"]}
    answered = {m["tool_call_id"] for m in out if m["role"] == "tool"}
    assert ids == answered and len(ids) == 2
    assert out[-1] == {"role": "user", "content": "again"}


def test_tool_result_without_a_call_becomes_context_not_an_orphan():
    out = to_openai_messages([{"role": "user", "text": "x"}, {"role": "tool", "name": "t", "result": {"a": 1}}], "")
    assert all(m["role"] != "tool" for m in out) and "[t result]" in out[-1]["content"]


# ---------------------------------------------------------------- client
def test_generate_parses_text_and_tool_calls_and_sends_tools():
    llm, seen = mock(reply({"role": "assistant", "content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "list_files", "arguments": '{"path": "src"}'}}]}))
    r = llm.generate([{"role": "user", "text": "hi"}], TOOLS, "sys")
    assert r.calls == [ToolCall("list_files", {"path": "src"})] and r.raw == {"tool_calls": [{"id": "c1"}]}
    body = seen[0]
    assert body["model"] == "openai/gpt-oss-120b" and body["tools"][0]["function"]["name"] == "list_files"
    assert body["messages"][0] == {"role": "system", "content": "sys"}

    llm, _ = mock(reply({"role": "assistant", "content": "Hello!"}))
    assert llm.generate([{"role": "user", "text": "hi"}], [], "").text == "Hello!"


def test_bad_tool_arguments_do_not_crash():
    llm, _ = mock(reply({"role": "assistant", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "list_files", "arguments": "{not json"}}]}))
    assert llm.generate([{"role": "user", "text": "hi"}], TOOLS, "").calls == [ToolCall("list_files", {})]


@pytest.mark.parametrize("status,body,expect,retry", [
    (429, "Rate limit reached ... on tokens per minute (TPM): Limit 8000. Please try again in 7.5s.", "rate limit", True),
    (429, "Rate limit reached ... on requests per day (RPD): Limit 1000. Please try again in 3h2m1s.", "daily quota", False),
    (413, "Request too large", "too large", False),
    (400, '{"error":{"code":"tool_use_failed"}}', "invalid tool call", True),
    (401, "Invalid API Key", "GROQ_API_KEY", False),
    (404, "model not found", "GROQ_MODEL", False),
    (503, "unavailable", "service error", True),
])
def test_error_mapping(status, body, expect, retry):
    e = map_groq_error(status, body)
    assert expect in str(e) and e.retryable is retry
    llm, _ = mock(lambda req: httpx.Response(status, text=body))
    with pytest.raises(LLMError, match=expect):
        llm.generate([{"role": "user", "text": "hi"}], [], "")


def test_network_failure_is_a_clear_error():
    def boom(req):
        raise httpx.ConnectError("no route")

    llm, _ = mock(boom)
    with pytest.raises(LLMError, match="Could not reach Groq") as ei:
        llm.generate([{"role": "user", "text": "hi"}], [], "")
    assert ei.value.status == 503


# ---------------------------------------------------------------- transcriber
def test_groq_transcriber_sends_audio_and_returns_clean_text():
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, json={"text": "  hello   there \n"})

    t = GroqTranscriber("gsk_test", "whisper-large-v3-turbo", transport=httpx.MockTransport(h))
    assert t.transcribe(b"RIFF....WAVE", "audio/wav") == "hello there"
    body = seen[0].content
    assert seen[0].url.path.endswith("/audio/transcriptions") and b'filename="audio.wav"' in body
    assert b"whisper-large-v3-turbo" in body
    with pytest.raises(LLMError, match="not supported"):
        t.transcribe(b"x", "audio/aiff")


# ---------------------------------------------------------------- config + wiring
def _settings(tmp_path, **kw):
    (tmp_path / "ws").mkdir(exist_ok=True)
    from backend.api.auth import hash_token
    return Settings(_env_file=None, jarvis_token_hash=hash_token(TOKEN), jarvis_workspace=tmp_path / "ws",
                    jarvis_log_dir=tmp_path / "logs", jarvis_db_path=tmp_path / "db.sqlite", **kw)


def test_provider_selection(tmp_path):
    s = _settings(tmp_path, gemini_api_key="AIza-x", gemini_model="gemini-x")
    assert s.jarvis_llm_provider == "gemini" and isinstance(make_llm(s), GeminiClient)
    assert isinstance(make_transcriber(s), GeminiTranscriber)
    s = _settings(tmp_path, jarvis_llm_provider="GROQ", groq_api_key="gsk_x", groq_model="openai/gpt-oss-120b",
                  gemini_api_key="AIza-x", gemini_model="gemini-x")
    assert s.jarvis_llm_provider == "groq" and s.llm_provider_label == "Groq"
    assert isinstance(make_llm(s), GroqClient) and isinstance(make_transcriber(s), GroqTranscriber)
    s = _settings(tmp_path, jarvis_llm_provider="groq", gemini_api_key="AIza-x", gemini_model="gemini-x")
    assert make_llm(s) is None and not s.llm_configured  # Groq chosen but not set up: no silent fallback
    with pytest.raises(Exception):
        _settings(tmp_path, jarvis_llm_provider="openai")


def test_app_with_groq_reports_provider_and_redacts_key(tmp_path):
    key = "gsk_SECRETSECRETSECRET1234567890"
    s = _settings(tmp_path, jarvis_llm_provider="groq", groq_api_key=key, groq_model="openai/gpt-oss-120b")
    with TestClient(create_app(s)) as c:
        assert isinstance(c.app.state.agent.llm, GroqClient)
        assert c.app.state.builder is not None and isinstance(c.app.state.transcriber, GroqTranscriber)
        g = c.get("/api/status", headers=H).json()["gemini"]
        assert g["configured"] is True and g["provider"] == "Groq"
        c.app.state.logger.log("test", f"leak {key}")
    logs = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "logs").glob("*.jsonl"))
    assert key not in logs


def test_not_configured_message_names_the_active_provider(tmp_path):
    s = _settings(tmp_path, jarvis_llm_provider="groq")
    with TestClient(create_app(s)) as c:
        r = c.post("/api/chat", json={"message": "hi"}, headers=H)
    assert r.status_code == 503 and "GROQ_API_KEY" in r.json()["detail"]
