"""v1.14: approving/rejecting by voice or text (handled in code), "what's waiting?", check-ins, human tone."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.agent import SYSTEM_PROMPT
from backend.core.llm import LLMResponse, ToolCall
from backend.core.spoken_approval import parse
from backend.tools.registry import ToolError

from .conftest import TOKEN
from .test_agent import FakeLLM

H = {"Authorization": f"Bearer {TOKEN}"}


def chat(c, text, input="text"):
    r = c.post("/api/chat", json={"message": text, "input": input}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()["reply"]


def pending(c):
    return c.get("/api/approvals", headers=H).json()["approvals"]


@pytest.mark.parametrize("text,expected", [
    ("approve", ("approve", None)), ("Yes, approve it please.", ("approve", None)), ("approve number 2", ("approve", 2)),
    ("approve the second one", ("approve", 2)), ("ok approve #3", ("approve", 3)), ("reject", ("reject", None)),
    ("no, don't", ("reject", None)), ("reject the first one", ("reject", 1)), ("confirm", ("confirm", None)),
    ("what does approve mean", None), ("approve the folder and also email mom", None), ("yes", None),
    ("I approve of your choices in general, honestly", None), ("", None),
])
def test_parse(text, expected):
    assert parse(text) == expected


def test_approve_one_waiting_card_by_saying_it(settings):
    llm = FakeLLM([LLMResponse(text="Done, the folder's there.")])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.app.state.approvals.propose("create_folder", {"path": "spoken"})
        reply = chat(c, "approve", "conversation")
        assert reply == "Done, the folder's there."  # the AI was told the OUTCOME and answered naturally
        assert "approved and executed" in llm.seen[0][0][-1]["text"]
        assert (settings.jarvis_workspace / "spoken").is_dir() and pending(c) == []
        assert chat(c, "approve") == "There's nothing waiting for approval right now."


def test_several_waiting_asks_which_and_numbers_work(settings):
    llm = FakeLLM([LLMResponse(text="Rejected, no worries."), LLMResponse(text="Created b.")])
    with TestClient(create_app(settings, llm=llm)) as c:
        ap = c.app.state.approvals
        ap.propose("create_folder", {"path": "a"})
        ap.propose("create_folder", {"path": "b"})
        reply = chat(c, "approve")
        assert reply.startswith("There are 2 waiting. Which one?") and "1. " in reply and "2. " in reply
        assert len(pending(c)) == 2
        chat(c, "reject number 1")
        chat(c, "approve")  # now only one is left
        assert not (settings.jarvis_workspace / "a").exists() and (settings.jarvis_workspace / "b").is_dir()
        ap.propose("create_folder", {"path": "c"})
        assert "There's no number 7" in chat(c, "approve number 7")


def test_high_risk_needs_confirm_and_deletes_stay_on_screen(settings):
    llm = FakeLLM([LLMResponse(text="Saved to memory.")])
    with TestClient(create_app(settings, llm=llm)) as c:
        ap = c.app.state.approvals
        ap.propose("remember", {"category": "preference", "content": "I like dark mode in apps"})  # memory writes are Tier 3
        reply = chat(c, "approve")
        assert reply.startswith("Just to be sure, this will:") and len(pending(c)) == 1
        assert chat(c, "confirm") == "Saved to memory." and pending(c) == []
        # "do it" without a pending confirmation is ordinary chat for the AI, not a command
        (settings.jarvis_workspace / "proj").mkdir()
        (settings.jarvis_workspace / "proj" / "old.txt").write_text("x", encoding="utf-8")
        ap.propose("delete_path", {"path": "proj/old.txt"})
        assert "approved on screen" in chat(c, "approve")
        assert len(pending(c)) == 1 and (settings.jarvis_workspace / "proj" / "old.txt").exists()


def test_confirm_only_counts_right_after_approve(settings):
    llm = FakeLLM([LLMResponse(text="Sure, what should I do?")])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.app.state.approvals.propose("remember", {"category": "preference", "content": "I like tea more than coffee"})
        assert chat(c, "do it") == "Sure, what should I do?"  # went to the AI
        assert len(pending(c)) == 1


def test_model_explains_whats_waiting(settings):
    llm = FakeLLM([LLMResponse(calls=[ToolCall("list_pending_approvals", {})]), LLMResponse(text="It's a folder.")])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.app.state.approvals.propose("create_folder", {"path": "trip"})
        chat(c, "what's that approval about?")
        result = [m for m in llm.seen[1][0] if m["role"] == "tool"][0]["result"]
        assert result["pending"][0]["number"] == 1 and "trip" in result["pending"][0]["what"]


# ---------------------------------------------------------------- check-ins
def test_checkin_is_planned_silently_and_asked_once_when_due(settings):
    quiz = (datetime.now() + timedelta(hours=10)).strftime("%Y-%m-%dT%H:%M")
    llm = FakeLLM([LLMResponse(calls=[ToolCall("plan_checkin", {"about": "DBMS quiz", "question": "How did the DBMS quiz go?",
                                                                 "event_time": quiz})]),
                   LLMResponse(text="Normalization, in short: ...")])
    with TestClient(create_app(settings, llm=llm)) as c:
        chat(c, "explain normalization, quiz tomorrow")
        assert pending(c) == []  # no approval card for a check-in
        [ci] = c.get("/api/checkins", headers=H).json()["checkins"]
        assert ci["about"] == "DBMS quiz"
        assert datetime.fromisoformat(ci["ask_after"]) >= datetime.fromisoformat(quiz).astimezone() + timedelta(hours=3)
        assert c.post("/api/checkins/due", headers=H).json()["asked"] == []  # not yet: the quiz hasn't happened
        c.app.state.checkins.clock = lambda: datetime.now().astimezone() + timedelta(hours=11)
        assert c.post("/api/checkins/due", headers=H).json()["asked"] == []  # just after the quiz: still too early
        c.app.state.checkins.clock = lambda: datetime.now().astimezone() + timedelta(hours=14)
        asked = c.post("/api/checkins/due", headers=H).json()["asked"]
        assert [a["text"] for a in asked] == ["How did the DBMS quiz go?"]
        assert c.get("/api/chat/history", headers=H).json()["messages"][-1]["content"] == "How did the DBMS quiz go?"
        assert c.post("/api/checkins/due", headers=H).json()["asked"] == []  # asked once


def test_checkin_limits(settings):
    with TestClient(create_app(settings)) as c:
        ch = c.app.state.checkins
        with pytest.raises(ToolError):
            ch.plan("x", "how did it go?", "2001-01-01T10:00")  # long past
        with pytest.raises(ToolError):
            ch.plan("x", "how did it go?", "soon")
        later = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        a = ch.plan("Quiz", "How did it go?", later)
        b = ch.plan("quiz", "How did the quiz go?", later)  # same event: updated, not duplicated
        assert a["id"] == b["id"] and len(ch.planned()) == 1


def test_prompt_is_human_and_explains_spoken_approvals():
    assert "stay in character" in SYSTEM_PROMPT and "plan_checkin" in SYSTEM_PROMPT


def test_character_examples_and_cleanup():
    from backend.core.agent import humanize

    assert "How you sound" in SYSTEM_PROMPT and "NEVER use tables or headings" in SYSTEM_PROMPT
    assert humanize("Certainly! Here you go. I hope this helps!") == "Here you go."
    assert humanize("Oof, that stings.\n\n*(setting a quick check-in for tomorrow)*\n\n`plan_checkin`") == "Oof, that stings."
    assert humanize('Fine.\n\n```json\n{"action": "plan_checkin"}\n```') == "Fine."
    assert humanize("Evening, sir.") == "Evening, sir."  # in-character text is left alone


def test_chat_prompt_knows_today_and_tomorrow(settings):
    llm = FakeLLM([LLMResponse(text="hi")])
    with TestClient(create_app(settings, llm=llm)) as c:
        chat(c, "hi")
    system = llm.seen[0][2]
    assert f"Right now it is {datetime.now():%A %d %B %Y}" in system
    assert f"Tomorrow is {(datetime.now() + timedelta(days=1)):%A %d %B %Y}" in system
    assert "YOU can never approve or reject anything" in SYSTEM_PROMPT
    assert "list_pending_approvals" in SYSTEM_PROMPT
