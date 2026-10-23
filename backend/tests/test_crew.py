"""v1.7 Task Crew: several personal tasks at once, one agent each, every change still approved."""
import re
import threading
import time

import pytest

from backend.core.llm import LLMError, LLMResponse, ToolCall
from backend.crew.service import CrewError, clean_titles

from .conftest import TOKEN

H = {"Authorization": f"Bearer {TOKEN}"}


def call(name, **args):
    return LLMResponse(calls=[ToolCall(name, args)])


def say(text):
    return LLMResponse(text=text)


class CrewLLM:
    """Chat turns use `chat`; each task agent gets the script for its task title (a list of steps)."""

    def __init__(self, chat=None, tasks=None):
        self.chat = list(chat or [])
        self.tasks = {k: list(v) for k, v in (tasks or {}).items()}
        self.seen = {}  # task title -> list of (messages, tools, system)
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    def generate(self, messages, tools, system):
        m = re.match(r"Your task: (.+)", messages[0]["text"])
        with self.lock:
            if not m:
                step = self.chat.pop(0) if self.chat else say("ok")
                return step(messages) if callable(step) else step
            title = m.group(1)
            self.seen.setdefault(title, []).append((messages, tools, system))
            steps = self.tasks.setdefault(title, [])
            step = steps.pop(0) if steps else say(f"Finished: {title}")
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(0.05)  # lets parallel tasks overlap
            if isinstance(step, Exception):
                raise step
            return step(messages) if callable(step) else step
        finally:
            with self.lock:
                self.active -= 1


def last_result(messages):
    return messages[-1]["result"]


@pytest.fixture
def make(settings):
    from fastapi.testclient import TestClient

    from backend.api.main import create_app

    clients = []

    def _make(llm):
        c = TestClient(create_app(settings, llm=llm))
        c.__enter__()
        c.app.state.crew.poll = 0.02
        c.app.state.crew.sleep = lambda s: time.sleep(min(s, 0.02))
        clients.append(c)
        return c

    yield _make
    for c in clients:
        c.app.state.crew.wait_idle(10)
        c.__exit__(None, None, None)


def wait_for(pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = pred()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


def pending(c):
    return c.get("/api/approvals", headers=H).json()["approvals"]


# ====================================================================== the list itself
def test_clean_titles():
    assert clean_titles(["- buy milk", "1. write report", "2) email Ravi", "3 emails to send", "  ", "[ ] tidy up"]) == [
        "buy milk", "write report", "email Ravi", "3 emails to send", "tidy up"]
    for bad, msg in (([], "no tasks"), (["ok"], "few words"), (["task"] * 11, "At most 10"), ("x", "a list")):
        with pytest.raises(CrewError, match=msg):
            clean_titles(bad)


# ====================================================================== from chat: one start card, then parallel agents
def test_chat_list_needs_one_approval_then_runs_in_parallel(make, settings):
    llm = CrewLLM(
        chat=[call("run_tasks", tasks=["make a notes folder", "tell me the time"]),
              say("I've set up two tasks; tap Approve on the card to start them.")],
        tasks={"make a notes folder": [call("create_folder", path="notes"),
                                       lambda m: say(f"Created notes. decision={last_result(m)['decision']}")],
               "tell me the time": [call("get_current_time"), say("It is now.")]})
    c = make(llm)
    r = c.post("/api/chat", json={"message": "do these: make a notes folder, and tell me the time"}, headers=H).json()
    assert r["tool_calls"][0]["name"] == "run_tasks" and r["tool_calls"][0]["status"] == "awaiting_approval"
    cards = pending(c)
    assert len(cards) == 1 and cards[0]["tool"] == "start_task_batch" and "Run 2 task(s)" in cards[0]["summary"]
    assert "1. make a notes folder" in cards[0]["preview"] and cards[0]["mode"] == "safe"
    lst = c.get("/api/crew/lists", headers=H).json()["lists"][0]
    assert lst["status"] == "awaiting_start" and all(t["status"] == "queued" for t in lst["tasks"])
    assert llm.seen == {}  # nothing ran before the approval
    c.post(f"/api/approvals/{cards[0]['id']}/approve", headers=H)
    # the folder task proposes a change and waits; the other one finishes on its own
    card = wait_for(lambda: next((a for a in pending(c) if a["tool"] == "create_folder"), None))
    assert card["agent_label"] == "Task: make a notes folder" and card["project_id"].startswith("task:")
    assert not (settings.jarvis_workspace / "notes").exists()
    wait_for(lambda: c.get(f"/api/crew/lists/{lst['id']}", headers=H).json()["list"]["tasks"][1]["status"] == "done")
    assert c.get(f"/api/crew/lists/{lst['id']}", headers=H).json()["list"]["tasks"][0]["status"] == "waiting"
    ok = c.post(f"/api/approvals/{card['id']}/approve", headers=H).json()
    assert ok["assistant_reply"] is None  # the task agent handles its own decisions, not the chat
    done = wait_for(lambda: (x := c.get(f"/api/crew/lists/{lst['id']}", headers=H).json()["list"])["status"] == "done" and x)
    assert (settings.jarvis_workspace / "notes").is_dir()
    assert done["tasks"][0]["result"] == "Created notes. decision=executed"
    assert done["tasks"][0]["trace"][0]["tool"] == "create_folder" and done["tasks"][0]["trace"][0]["decision"] == "executed"
    # the summary lands in chat
    hist = wait_for(lambda: (h := c.get("/api/chat/history?limit=10", headers=H).json()["messages"])
                    and "Task Crew finished" in h[-1]["content"] and h)
    assert hist[-1]["role"] == "assistant" and "Task Crew finished (2/2 done)" in hist[-1]["content"]
    # task agents get task-mode rules and cannot start more lists
    _, tools, system = llm.seen["tell me the time"][0]
    assert "TASK MODE" in system and "run_tasks" not in {t["name"] for t in tools}
    assert "start_task_batch" not in {t["name"] for t in tools}


def test_draft_buttons_are_built_by_code_and_reach_the_summary(make):
    llm = CrewLLM(tasks={"tell Ravi I'm late": [
        call("draft_whatsapp", phone="+91 98765 43210", message="I'm 10 minutes late"),
        say("Draft ready, tap [here](https://wa.me/111) below.")]})
    c = make(llm)
    lst = c.post("/api/crew/lists", json={"tasks": ["tell Ravi I'm late"]}, headers=H).json()["list"]
    c.app.state.crew.wait_idle(10)
    res = c.get(f"/api/crew/lists/{lst['id']}", headers=H).json()["list"]["tasks"][0]["result"]
    assert "https://wa.me/111" not in res  # a link the model typed itself is removed
    assert "[Open in WhatsApp: +919876543210](https://wa.me/919876543210?text=" in res
    hist = wait_for(lambda: (h := c.get("/api/chat/history?limit=5", headers=H).json()["messages"])
                    and "Task Crew finished" in h[-1]["content"] and h)
    assert "(https://wa.me/919876543210?text=" in hist[-1]["content"]


def test_rejecting_the_start_card_cancels_the_list(make):
    llm = CrewLLM(chat=[call("run_tasks", tasks=["clean my downloads", "write a todo"]), say("Proposed.")])
    c = make(llm)
    c.post("/api/chat", json={"message": "two things"}, headers=H)
    card = pending(c)[0]
    c.post(f"/api/approvals/{card['id']}/reject", headers=H)
    lst = c.get("/api/crew/lists", headers=H).json()["lists"][0]
    assert lst["status"] == "cancelled" and all(t["status"] == "cancelled" for t in lst["tasks"])
    assert llm.seen == {}
    assert c.post(f"/api/crew/lists/{lst['id']}/start", headers=H).status_code == 409


def test_start_without_asking_setting(make):
    llm = CrewLLM(chat=[call("run_tasks", tasks=["say hello", "say bye"]), say("Started.")])
    c = make(llm)
    assert c.post("/api/crew/settings", json={"autostart": True}, headers=H).json()["settings"]["autostart"] is True
    r = c.post("/api/chat", json={"message": "x"}, headers=H).json()
    assert r["tool_calls"][0]["ok"] and pending(c) == []
    c.app.state.crew.wait_idle(10)
    lst = c.get("/api/crew/lists", headers=H).json()["lists"][0]
    assert lst["status"] == "done" and [t["result"] for t in lst["tasks"]] == ["Finished: say hello", "Finished: say bye"]


# ====================================================================== from the Crew page
def test_dashboard_list_rejections_and_parallel_waiting(make, settings):
    llm = CrewLLM(tasks={
        "draft a plan file": [call("write_file", path="plans/plan.md", content="plan"),
                              lambda m: say("Rejected, so nothing written." if last_result(m)["decision"] == "rejected" else "?")],
        "make an ideas folder": [call("create_folder", path="ideas"), say("done")]})
    c = make(llm)
    assert c.post("/api/crew/lists", json={"tasks": ["draft a plan file", "make an ideas folder"]}).status_code == 401
    lst = c.post("/api/crew/lists", json={"tasks": ["draft a plan file", "make an ideas folder"]}, headers=H).json()["list"]
    assert lst["status"] == "running"
    # both agents are waiting on their own cards at the same time
    cards = wait_for(lambda: (p := pending(c)) and len(p) == 2 and p)
    assert {a["agent_label"] for a in cards} == {"Task: draft a plan file", "Task: make an ideas folder"}
    w = next(a for a in cards if a["tool"] == "write_file")
    f = next(a for a in cards if a["tool"] == "create_folder")
    c.post(f"/api/approvals/{w['id']}/reject", headers=H)
    c.post(f"/api/approvals/{f['id']}/approve", headers=H)
    c.app.state.crew.wait_idle(10)
    done = c.get(f"/api/crew/lists/{lst['id']}", headers=H).json()["list"]
    assert done["status"] == "done"
    assert done["tasks"][0]["result"] == "Rejected, so nothing written." and not (settings.jarvis_workspace / "plans").exists()
    assert (settings.jarvis_workspace / "ideas").is_dir()


def test_auto_safe_only_covers_new_files_and_folders(make, settings):
    (settings.jarvis_workspace / "old").mkdir()
    (settings.jarvis_workspace / "old" / "x.txt").write_text("x")
    llm = CrewLLM(tasks={"tidy up": [call("create_folder", path="tidy"),
                                     call("write_file", path="tidy/readme.md", content="hello"),
                                     call("delete_path", path="old/x.txt"), say("done")]})
    c = make(llm)
    lst = c.post("/api/crew/lists", json={"tasks": ["tidy up"], "auto_safe": True}, headers=H).json()["list"]
    card = wait_for(lambda: next((a for a in pending(c) if a["tool"] == "delete_path"), None))
    assert (settings.jarvis_workspace / "tidy" / "readme.md").read_text() == "hello"  # auto-approved
    assert (settings.jarvis_workspace / "old" / "x.txt").exists()  # the delete waits for you
    # cancelling the task withdraws its open card
    c.post(f"/api/crew/tasks/{lst['tasks'][0]['id']}/cancel", headers=H)
    assert c.get(f"/api/approvals/{card['id']}", headers=H).json()["status"] == "rejected"
    c.app.state.crew.wait_idle(10)
    t = c.get(f"/api/crew/lists/{lst['id']}", headers=H).json()["list"]
    assert t["tasks"][0]["status"] == "cancelled" and t["status"] == "done"
    trace = t["tasks"][0]["trace"]
    assert [x["auto_approved"] for x in trace[:2]] == [True, True]
    assert all(x["tool"] != "delete_path" or (not x["auto_approved"] and x["decision"] == "rejected") for x in trace)
    assert (settings.jarvis_workspace / "old" / "x.txt").exists()


def test_limits_errors_and_retry(make):
    llm = CrewLLM(tasks={
        "flaky task": [LLMError("rate limited", 429, retry_after=0.01), say("worked after waiting")],
        "broken task": [LLMError("bad key", 502)],
        "looping task": [call("get_current_time")] * 30,
        "sneaky task": [call("run_tasks", tasks=["more", "tasks"]), lambda m: say(last_result(m)["error"])]})
    c = make(llm)
    lst = c.post("/api/crew/lists", json={"tasks": ["flaky task", "broken task", "looping task", "sneaky task"]}, headers=H).json()["list"]
    c.app.state.crew.wait_idle(20)
    t = {x["title"]: x for x in c.get(f"/api/crew/lists/{lst['id']}", headers=H).json()["list"]["tasks"]}
    assert t["flaky task"]["status"] == "done" and t["flaky task"]["result"] == "worked after waiting"
    assert t["broken task"]["status"] == "failed" and "bad key" in t["broken task"]["error"]
    assert t["looping task"]["status"] == "failed" and "20 model calls" in t["looping task"]["error"]
    assert t["sneaky task"]["result"] == "Unknown tool 'run_tasks'."
    assert llm.max_active <= 2  # JARVIS_CREW_PARALLEL
    llm.tasks["broken task"] = [say("fixed")]
    c.post(f"/api/crew/tasks/{t['broken task']['id']}/retry", headers=H)
    c.app.state.crew.wait_idle(10)
    again = {x["title"]: x for x in c.get(f"/api/crew/lists/{lst['id']}", headers=H).json()["list"]["tasks"]}
    assert again["broken task"]["status"] == "done"
    assert c.post(f"/api/crew/tasks/{t['flaky task']['id']}/retry", headers=H).status_code == 409


def test_cancel_list_and_recovery(make, settings):
    llm = CrewLLM(tasks={"wait for me": [call("create_folder", path="w1"), say("x")]})
    c = make(llm)
    lst = c.post("/api/crew/lists", json={"tasks": ["wait for me"]}, headers=H).json()["list"]
    card = wait_for(lambda: next(iter(pending(c)), None))
    assert c.post(f"/api/crew/lists/{lst['id']}/cancel", headers=H).json()["list"]["status"] == "cancelled"
    assert c.get(f"/api/approvals/{card['id']}", headers=H).json()["status"] == "rejected"
    # restart while one task was mid-way and another still queued
    crew = c.app.state.crew
    crew.wait_idle(10)
    b = crew.store.create(["half done task", "never started task"], "dashboard", False)
    crew.store.update_batch(b["id"], status="running")
    crew.store.update_task(b["tasks"][0]["id"], status="waiting")
    assert crew.recover() == 1
    crew.wait_idle(10)
    t = crew.get(b["id"])["tasks"]
    assert t[0]["status"] == "interrupted" and "restart" in t[0]["error"]
    assert t[1]["status"] == "done"
    assert crew.get(b["id"])["status"] == "done"


def test_crew_needs_a_model(settings):
    from fastapi.testclient import TestClient

    from backend.api.main import create_app

    with TestClient(create_app(settings)) as c:
        r = c.post("/api/crew/lists", json={"tasks": ["something to do"]}, headers=H)
        assert r.status_code == 503
        assert c.get("/api/crew/lists", headers=H).json()["settings"]["llm_configured"] is False
