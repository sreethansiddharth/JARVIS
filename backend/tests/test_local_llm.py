"""v1.22 local brain: JARVIS talks to an Ollama model on this PC (native /api/chat), no API and no key."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.api.main import create_app
from backend.core.config import Settings
from backend.core.llm import REASONING_EFFORT, LLMError, ToolCall, make_check_llms, make_llm
from backend.core.local_llm import OllamaClient, to_ollama_messages

from .conftest import TOKEN

H = {"Authorization": f"Bearer {TOKEN}"}
TOOLS = [{"name": "get_current_time", "description": "time", "parameters": {"type": "object", "properties": {}}}]


def answer(content="Good evening, sir.", calls=None, **extra):
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = calls
    return httpx.Response(200, json={"message": msg, "prompt_eval_count": 900, "eval_count": 20,
                                     "prompt_eval_duration": 9_000_000_000, "eval_duration": 4_000_000_000,
                                     "total_duration": 14_000_000_000, **extra})


def client(handler, **kw):
    return OllamaClient("http://127.0.0.1:11434", "qwen3.5:4b", transport=httpx.MockTransport(handler), **kw)


def test_chat_sends_the_context_size_no_thinking_and_keeps_the_model_loaded():
    seen = []
    c = client(lambda req: seen.append((str(req.url), json.loads(req.content))) or answer())
    r = c.generate([{"role": "user", "text": "hi"}], TOOLS, "You are JARVIS")
    assert r.text == "Good evening, sir."
    url, body = seen[0]
    assert url == "http://127.0.0.1:11434/api/chat" and body["model"] == "qwen3.5:4b" and body["stream"] is False
    assert body["think"] is False  # a thinking model would burn minutes on a CPU
    assert body["options"] == {"num_ctx": 8192, "num_predict": 768, "temperature": 0.4} and body["keep_alive"] == "30m"
    assert body["messages"][0] == {"role": "system", "content": "You are JARVIS"}
    assert body["tools"][0]["function"]["name"] == "get_current_time"
    assert c.last_stats == {"prompt_tokens": 900, "output_tokens": 20, "prompt_tps": 100.0, "gen_tps": 5.0, "total_s": 14.0}


def test_thinking_only_when_the_user_asked_for_it():
    seen = []
    c = client(lambda req: seen.append(json.loads(req.content)) or answer())
    token = REASONING_EFFORT.set("high")
    try:
        c.generate([{"role": "user", "text": "think carefully"}], [], "")
    finally:
        REASONING_EFFORT.reset(token)
    c.generate([{"role": "user", "text": "hi"}], [], "")
    assert [b["think"] for b in seen] == [True, False]
    assert "tools" not in seen[0]


def test_tool_calls_round_trip_with_dict_arguments():
    c = client(lambda req: answer("", calls=[{"function": {"name": "read_file", "arguments": {"path": "a.txt"}}}]))
    r = c.generate([{"role": "user", "text": "read a.txt"}], TOOLS, "")
    assert r.calls == [ToolCall("read_file", {"path": "a.txt"})]
    msgs = to_ollama_messages([
        {"role": "user", "text": "read it"},
        {"role": "model", "text": "", "calls": [ToolCall("read_file", {"path": "a.txt"}), ToolCall("recall", {"query": "x"})]},
        {"role": "tool", "name": "read_file", "result": {"ok": True, "content": "hello"}},
        {"role": "user", "text": "thanks"},
        {"role": "tool", "name": "ghost", "result": {"ok": True}},
    ], "sys")
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool", "tool", "user", "user"]
    assert msgs[2]["tool_calls"][0] == {"function": {"name": "read_file", "arguments": {"path": "a.txt"}}}
    assert msgs[3]["tool_name"] == "read_file" and "hello" in msgs[3]["content"]
    assert msgs[4]["tool_name"] == "recall" and "not run" in msgs[4]["content"]  # an unanswered call gets a placeholder
    assert msgs[6]["content"].startswith("[ghost result]")  # a result with no call is plain context


def test_an_oversized_request_is_refused_before_it_is_sent_and_a_cut_prompt_is_not_trusted():
    calls = []
    c = client(lambda req: calls.append(1) or answer())
    with pytest.raises(LLMError) as e:
        c.generate([{"role": "user", "text": "x" * 40000}], TOOLS, "sys")
    assert e.value.status == 413 and calls == []  # nothing was sent, so no CPU minutes were wasted
    cut = client(lambda req: answer(prompt_eval_count=8192))  # Ollama reports it filled the window: the start was cut
    with pytest.raises(LLMError) as e2:
        cut.generate([{"role": "user", "text": "hi"}], [], "")
    assert e2.value.status == 413


@pytest.mark.parametrize("status,text,expect,fragment", [
    (404, "model 'x' not found", 502, "ollama pull qwen3.5:4b"),
    (500, "out of memory", 503, "out of memory"),
    (400, "bad request", 502, "LOCAL_MODEL")])
def test_errors_tell_you_what_to_do(status, text, expect, fragment):
    with pytest.raises(LLMError) as e:
        client(lambda req: httpx.Response(status, text=text)).generate([{"role": "user", "text": "x"}], [], "")
    assert e.value.status == expect and fragment in str(e.value)


def test_ollama_not_running_says_so():
    def boom(req):
        raise httpx.ConnectError("refused")

    with pytest.raises(LLMError) as e:
        client(boom).generate([{"role": "user", "text": "x"}], [], "")
    assert e.value.status == 503 and "Is it running?" in str(e.value)


def test_a_model_without_a_thinking_mode_is_asked_again_without_the_field():
    bodies = []

    def handler(req):
        b = json.loads(req.content)
        bodies.append(b)
        return httpx.Response(400, text='"x" does not support thinking') if "think" in b else answer("fine")

    assert client(handler).generate([{"role": "user", "text": "x"}], [], "").text == "fine"
    assert ["think" in b for b in bodies] == [True, False]


def test_structured_output_uses_the_schema_and_zero_temperature():
    seen = []
    schema = {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": "string"}}}}
    c = client(lambda req: seen.append(json.loads(req.content)) or answer('{"ids": ["a"]}'))
    assert c.generate_json("pick", schema, "sys") == {"ids": ["a"]}
    assert seen[0]["format"] == schema and seen[0]["options"]["temperature"] == 0 and seen[0]["think"] is False
    with pytest.raises(LLMError):
        client(lambda req: answer("not json")).generate_json("p", schema)


# ---------------- settings and wiring ----------------
def local(settings, **kw):
    return settings.model_copy(update={"jarvis_llm_provider": "local", **kw})


def test_local_needs_no_key_and_validates_its_address(settings):
    s = local(settings, gemini_api_key="", groq_api_key="")
    assert s.llm_configured and s.llm_model == "qwen3.5:4b" and s.llm_provider_label == "Local (Ollama)"
    assert "ollama pull" in s.llm_env_hint
    assert not local(settings, local_model="").llm_configured
    base = settings.model_dump()
    assert Settings(**{**base, "jarvis_llm_provider": "local"}).jarvis_llm_provider == "local"
    with pytest.raises(ValidationError):
        Settings(**{**base, "local_base_url": "http://192.168.1.5:11434"})


def test_make_llm_builds_the_local_client_and_the_app_sizes_prompts_to_it(settings):
    s = local(settings)
    llm = make_llm(s)
    assert isinstance(llm, OllamaClient) and llm.num_ctx == 8192 and llm.model == "qwen3.5:4b"
    v, f, names = make_check_llms(s)
    assert v is not None and names == ("qwen3.5:4b",) * 3
    sent = []
    c = TestClient(create_app(s, llm=OllamaClient("http://127.0.0.1:11434", s.local_model, 8192, 768,
                                                  transport=httpx.MockTransport(lambda req: sent.append(1) or answer("Online, sir.")))))
    assert c.app.state.agent.prompt_budget == int((8192 - 768) * 3 * 0.9)
    assert c.get("/api/status", headers=H).json()["gemini"]["provider"] == "Local (Ollama)"
    assert c.post("/api/chat", headers=H, json={"message": "hi"}).json()["reply"] == "Online, sir."
    assert sent  # the question really went to the (mock) local model


def test_a_too_big_chat_is_shrunk_and_retried_not_failed(settings):
    s = local(settings)
    seen = []

    def handler(req):
        body = json.loads(req.content)
        seen.append(len(body.get("tools") or []))
        return answer("Here you go, sir.")

    c = TestClient(create_app(s, llm=OllamaClient("http://127.0.0.1:11434", s.local_model, 8192, 768,
                                                  transport=httpx.MockTransport(handler))))
    r = c.post("/api/chat", headers=H, json={"message": "what's new in AI today?"})
    assert r.status_code == 200 and r.json()["reply"] == "Here you go, sir."
    assert seen and seen[-1] < 43  # offered only the tools this message is about, never all of them


def test_jarvis_fits_in_4096_tokens_and_a_tiny_memory_fails_clearly_instead_of_cutting_its_instructions(settings):
    def app_with(ctx, predict, sent):
        s = local(settings, local_num_ctx=ctx, local_num_predict=predict)
        return TestClient(create_app(s, llm=OllamaClient("http://127.0.0.1:11434", s.local_model, ctx, predict,
                                                         transport=httpx.MockTransport(lambda req: sent.append(1) or answer()))))

    sent = []
    r = app_with(4096, 512, sent).post("/api/chat", headers=H, json={"message": "hi"})
    assert r.status_code == 200 and sent  # the compact instructions fit (the full ones did not)
    sent2 = []
    r2 = app_with(2048, 256, sent2).post("/api/chat", headers=H, json={"message": "hi"})
    assert r2.status_code == 413 and "memory" in r2.json()["detail"] and sent2 == []  # refused before anything was sent


# ---------------- append-only conversations (so a CPU model re-reads only what's new) ----------------
class Spy:
    """Records what the model is sent; answers with scripted text."""

    def __init__(self, *texts):
        self.texts, self.sent = list(texts), []

    def generate(self, messages, tools, system):
        from backend.core.llm import LLMResponse

        self.sent.append(([dict(m) for m in messages], [t["name"] for t in tools], system))
        return LLMResponse(text=self.texts.pop(0) if self.texts else "ok")

    def generate_json(self, *a, **k):
        return {}


def local_agent(settings, spy):
    c = TestClient(create_app(local(settings), llm=spy))
    return c, c.app.state.agent


def test_the_fixed_prompt_holds_everything_but_the_clock_which_rides_in_the_user_turn(settings):
    c, agent = local_agent(settings, Spy("Evening, sir."))
    fixed, clock = agent._system_prompt("hello", split=True)
    assert "Right now it is" not in fixed and clock.startswith("Right now it is")
    whole = agent._system_prompt("hello")
    assert "Right now it is" in whole  # other providers still get the classic single prompt
    agent.run_turn("hello")
    messages, _, system = agent_spy_sent(c)[0]
    assert "Right now it is" not in system and "REMEMBER: you are JARVIS" in system  # the time is NOT in the fixed part
    assert messages[-1]["text"].startswith("[Right now it is") and messages[-1]["text"].endswith("]\nhello")


def agent_spy_sent(c):
    return c.app.state.agent.llm.sent


def test_each_turn_extends_the_last_one_exactly_and_the_tool_list_only_grows(settings):
    spy = Spy("Evening, sir.", "It's late, sir.", "Nothing scanned yet.")
    c, agent = local_agent(settings, spy)
    agent.run_turn("hello")
    agent.run_turn("what time is it")
    (m1, t1, s1), (m2, t2, s2) = spy.sent
    assert s1 == s2 and t1 == t2  # same fixed prompt, same tools: the model's cache stays valid
    assert m2[:len(m1) + 1] == m1 + [{"role": "model", "text": "Evening, sir.", "calls": [], "raw": None}]  # exact replay
    assert m2[-1]["text"].endswith("what time is it") and len(m2) == len(m1) + 2
    agent.run_turn("any new AI updates?")  # a new area: tools are added, never removed
    t3 = spy.sent[2][1]
    assert set(t1) < set(t3) and "ai_radar_updates" in t3
    agent.run_turn("hello again")
    assert spy.sent[3][1] == t3  # and stays that way afterwards


def test_the_kept_conversation_is_trimmed_from_the_front_and_starts_at_a_user_message(settings):
    spy = Spy()
    c, agent = local_agent(settings, spy)
    agent.prompt_budget = 3000  # tiny: keeps about 900 characters of history
    for i in range(8):
        agent.run_turn(f"message number {i} " + "word " * 40)
    kept = agent._replay["main"]
    assert kept[0]["role"] == "user" and kept[-1]["role"] == "model" and len(kept) < 16
    assert "message number 7" in kept[-2]["text"]  # the newest exchange always survives


def test_other_providers_are_untouched_by_all_this(settings):
    from backend.core.llm import LLMResponse

    spy = Spy("hi")
    c = TestClient(create_app(settings, llm=spy))  # the default test provider
    agent = c.app.state.agent
    assert agent.split_prompt is False
    agent.run_turn("hello")
    messages, _, system = spy.sent[0]
    assert messages[-1]["text"] == "hello" and "Right now it is" in system and agent._replay == {}


def test_warm_up_loads_the_model_with_the_same_context_size_as_real_requests():
    seen = []
    c = client(lambda req: seen.append(json.loads(req.content)) or httpx.Response(200, json={"done": True}))
    assert c.warm_up() is True
    assert seen[0]["messages"] == [] and seen[0]["options"] == {"num_ctx": 8192} and seen[0]["keep_alive"] == "30m"
    assert client(lambda req: httpx.Response(500)).warm_up() is False  # never raises


def test_prefill_sends_the_fixed_prompt_and_tools_and_asks_for_one_token():
    seen = []
    c = client(lambda req: seen.append(json.loads(req.content)) or answer("."))
    assert c.prefill("You are JARVIS", TOOLS) is True
    b = seen[0]
    assert b["messages"][0] == {"role": "system", "content": "You are JARVIS"} and b["options"]["num_predict"] == 1
    assert b["options"]["num_ctx"] == 8192 and b["tools"][0]["function"]["name"] == "get_current_time"
    assert client(lambda req: httpx.Response(500)).prefill("x", []) is False  # never raises


def test_the_startup_warm_up_reads_exactly_what_a_casual_first_message_is_sent(settings):
    class PrefillSpy(Spy):
        def prefill(self, system, tools):
            self.prefilled = (system, [t["name"] for t in tools])
            return True

    spy = PrefillSpy("Evening, sir.")
    c, agent = local_agent(settings, spy)
    agent.warm_up()
    assert agent._local.offered is None  # the warm-up left no state behind
    agent.run_turn("hi")
    _, sent_tools, sent_system = spy.sent[0]
    assert spy.prefilled == (sent_system, sent_tools)  # identical, so the model's reading carries over
    plain = Spy()  # a client with no prefill (an online provider): nothing happens
    local_agent(settings, plain)[1].warm_up()


def test_the_size_estimate_learns_the_real_characters_per_token_from_the_model_itself():
    # 24000 characters: refused at the cautious 3 chars/token (8000 > 7424), fine at the real ~4 (6000)
    big = [{"role": "user", "text": "x" * 24000}]
    c = client(lambda req: answer(prompt_eval_count=1500))  # a first, smaller request teaches the real ratio: 6000/1500 = 4
    with pytest.raises(LLMError):
        c.generate(big, [], "")  # nothing learned yet, so it plays safe
    c.generate([{"role": "user", "text": "y" * 6000}], [], "")
    assert c.chars_per_token > 3.2  # moved toward 4
    for _ in range(6):
        c.generate([{"role": "user", "text": "y" * 6000}], [], "")
    assert 3.8 < c.chars_per_token <= 4.0
    assert c.generate(big, [], "").text  # the same request is now accepted
