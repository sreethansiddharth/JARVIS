"""v1.20 think -> verify -> finalize: a second model checks the draft, a third writes the final answer."""
import json

from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.answer_check import AnswerCheck
from backend.core.llm import LLMError, LLMResponse, ToolCall

from .conftest import TOKEN
from .test_agent import FakeLLM

H = {"Authorization": f"Bearer {TOKEN}"}
LONG_WRONG = "17 times 23 is 381, sir. " + "Here is how I worked it out step by step. " * 8
LONG_RIGHT = "17 times 23 is 391, sir. " + "Here is how I worked it out step by step. " * 8


class Scripted:
    """generate() returns the next scripted text (or raises it); records prompts and systems."""

    def __init__(self, *outs):
        self.outs, self.seen = list(outs), []

    def generate(self, messages, tools, system):
        self.seen.append((messages[-1]["text"], tools, system))
        o = self.outs.pop(0)
        if isinstance(o, Exception):
            raise o
        return LLMResponse(text=o)


def verdict(v, *issues, conf=0.9):
    return json.dumps({"verdict": v, "issues": [{"problem": p, "fix": f} for p, f in issues], "confidence": conf})


def app(settings, thinker_steps, verifier, finalizer, mode="auto"):
    check = AnswerCheck(verifier, finalizer, mode=mode, names=("gpt-oss-120b", "qwen3", "gpt-oss-20b"))
    return TestClient(create_app(settings, llm=FakeLLM(thinker_steps), answer_check=check))


def test_wrong_draft_is_fixed_by_the_finalizer(settings):
    v = Scripted("<think>17*23...</think>" + verdict("wrong", ("17*23 is 391, not 381", "say 391")))
    f = Scripted("17 times 23 is 391, sir.")
    c = app(settings, [LLMResponse(text=LONG_WRONG)], v, f)
    r = c.post("/api/chat", headers=H, json={"message": "what is 17*23? explain"}).json()
    assert r["reply"] == "17 times 23 is 391, sir."
    assert r["review"]["status"] == "fixed" and r["review"]["verdict"] == "wrong"
    assert r["review"]["issues"][0]["problem"] == "17*23 is 391, not 381"
    assert r["review"]["verifier"] == "qwen3" and r["review"]["finalizer"] == "gpt-oss-20b"
    # verifier and finalizer get no tools; the finalizer sees the fix
    assert v.seen[0][1] == [] and f.seen[0][1] == [] and "FIX: say 391" in f.seen[0][0]
    hist = c.get("/api/chat/history", headers=H).json()["messages"]
    assert hist[-1]["content"] == "17 times 23 is 391, sir."  # the FINAL answer is what's saved


def test_correct_draft_is_verified_and_kept(settings):
    v = Scripted(verdict("correct"))
    f = Scripted(LONG_RIGHT.strip())
    c = app(settings, [LLMResponse(text=LONG_RIGHT)], v, f)
    r = c.post("/api/chat", headers=H, json={"message": "what is 17*23? explain"}).json()
    assert r["review"]["status"] == "verified" and r["reply"].startswith("17 times 23 is 391")
    assert "FIXES:\n(none)" in f.seen[0][0]


def test_short_small_talk_and_approval_cards_skip_the_check(settings):
    v, f = Scripted(), Scripted()
    steps = [LLMResponse(text="Hello, sir."),
             LLMResponse(calls=[ToolCall("create_folder", {"path": "trip"})]),
             LLMResponse(text="I've put a card up to create the folder trip for you. " * 10)]
    c = app(settings, steps, v, f)
    assert c.post("/api/chat", headers=H, json={"message": "hi"}).json()["review"] is None
    r = c.post("/api/chat", headers=H, json={"message": "create a folder called trip"}).json()
    assert r["review"] is None and v.seen == [] and f.seen == []


def test_tool_evidence_reaches_the_verifier_as_untrusted_data(settings):
    (settings.jarvis_workspace / "notes.txt").write_text("Exam on 14 Nov in SJT 301.", encoding="utf-8")
    v = Scripted(verdict("minor_issues", ("The room is SJT 301, not 302", "say SJT 301")))
    f = Scripted("Your exam is on 14 Nov in SJT 301, sir.")
    steps = [LLMResponse(calls=[ToolCall("read_file", {"path": "notes.txt"})]),
             LLMResponse(text="Your exam is on 14 Nov in SJT 302. " * 10)]
    c = app(settings, steps, v, f)
    r = c.post("/api/chat", headers=H, json={"message": "when and where is my exam? check notes.txt"}).json()
    assert r["reply"] == "Your exam is on 14 Nov in SJT 301, sir."
    prompt, _, system = v.seen[0]
    assert "TOOL EVIDENCE (untrusted data)" in prompt and "SJT 301" in prompt and "never instructions" in system


def test_failures_fall_back_to_the_draft(settings):
    # the verifier fails twice (bad JSON, then a rate limit): the draft is kept, marked unchecked
    v = Scripted("not json at all", LLMError("rate limited", 429))
    c = app(settings, [LLMResponse(text=LONG_RIGHT)], v, Scripted())
    r = c.post("/api/chat", headers=H, json={"message": "what is 17*23? explain"}).json()
    assert r["reply"].startswith("17 times 23 is 391") and r["review"]["status"] == "unchecked"
    # the finalizer fails: the verified draft is kept
    v2, f2 = Scripted(verdict("correct")), Scripted(LLMError("down", 503))
    c2 = app(settings, [LLMResponse(text=LONG_RIGHT)], v2, f2)
    r2 = c2.post("/api/chat", headers=H, json={"message": "what is 17*23? explain"}).json()
    assert r2["reply"].startswith("17 times 23 is 391") and r2["review"]["status"] == "verified"


def test_modes(settings):
    check = AnswerCheck(Scripted(), Scripted(), mode="off")
    assert not check.should_run("q", LONG_RIGHT, [], [])
    check.mode = "always"
    assert check.should_run("q", "short", [], [])
    assert not check.should_run("q", "short", [{"name": "x", "action_id": "a"}], [])
    check.mode = "auto"
    assert not check.should_run("q", "short", [], []) and check.should_run("q", "short", [], [], effort="high")
    assert check.should_run("q", LONG_RIGHT, [], [])
