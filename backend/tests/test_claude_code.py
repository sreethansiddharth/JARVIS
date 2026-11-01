"""v1.8 Claude Code projects: folder + VS Code + a Claude Code session whose questions and commands come back to the
dashboard. A scripted fake stands in for the Claude Agent SDK (no Claude account is used)."""
import time
from pathlib import Path

import pytest

from backend.claude_code.service import FIRST_PROMPT, decide, describe
from backend.core.llm import LLMResponse, ToolCall

from .conftest import TOKEN

H = {"Authorization": f"Bearer {TOKEN}"}


class FakeClaude:
    """Plays a script of steps through the same callbacks the real SDK runner uses.
    ("tool", name, input) asks permission and records the decision; ("text", s) is something Claude says;
    ("fail", msg) raises; the run ends with result `final`."""

    def __init__(self, *scripts, final="Built it. Run: python app.py"):
        self.scripts = list(scripts)
        self.final = final
        self.calls = []  # (prompt, cwd, resume)
        self.decisions = []  # (tool, decision dict)

    async def __call__(self, *, prompt, cwd, resume, can_use_tool, on_event, on_client, model, max_turns, system_append):
        self.calls.append((prompt, Path(cwd), resume))
        on_client(None)
        on_event("session", "", session_id="sess-123")
        script = self.scripts.pop(0) if self.scripts else []
        for step in script:
            if step[0] == "text":
                on_event("claude", step[1])
            elif step[0] == "fail":
                raise RuntimeError(step[1])
            else:
                _, name, inp = step
                d = await can_use_tool(name, inp)
                self.decisions.append((name, d))
                if d.get("interrupt"):
                    return {"session_id": "sess-123", "result": "stopped", "is_error": False, "turns": 1, "cost_usd": 0}
                if d["behavior"] == "allow" and name == "Write":
                    p = Path(inp["file_path"])
                    (p if p.is_absolute() else Path(cwd) / p).write_text(inp["content"], encoding="utf-8")
        return {"session_id": "sess-123", "result": self.final, "is_error": False, "turns": 3, "cost_usd": 0.01}


@pytest.fixture
def make(settings):
    from fastapi.testclient import TestClient

    from backend.api.main import create_app

    clients = []

    def _make(fake, llm=None, editor=None):
        opened = []
        c = TestClient(create_app(settings, llm=llm, claude_run_fn=fake,
                                  claude_open_editor=editor or (lambda p: opened.append(p) or True),
                                  claude_open_vscode=lambda folder, prompt: opened.append((folder, prompt)) or True))
        c.__enter__()
        c.app.state.claude.poll = 0.02
        c.opened = opened
        clients.append(c)
        return c

    yield _make
    for c in clients:
        svc = c.app.state.claude
        for s in svc.store.sessions():
            if s["status"] in ("running", "waiting"):
                svc.cancel(s["id"])
        svc.wait_idle(10)
        c.__exit__(None, None, None)


def wait_for(fn, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError("timed out")


def pending(c):
    return c.get("/api/approvals", headers=H).json()["approvals"]


def project(c, sid):
    return c.get(f"/api/claude/projects/{sid}", headers=H).json()["project"]


def start(c, name="habit-tracker", idea="A small app to track daily habits with streaks.", **kw):
    r = c.post("/api/claude/projects", headers=H, json={"name": name, "idea": idea, "mode": "background", **kw})
    assert r.status_code == 200, r.text
    return r.json()["project"]


# ---------------------------------------------------------------- permission rules
def test_rules(tmp_path):
    f = tmp_path / "proj"
    f.mkdir()
    assert decide("Read", {"file_path": str(f / "a.py")}, f, True) == ("allow", 0)
    assert decide("Glob", {"pattern": "**/*.py"}, f, True) == ("allow", 0)
    assert decide("Read", {"file_path": str(tmp_path / "secret.txt")}, f, True)[0] == "ask"
    assert decide("Write", {"file_path": "src/app.py", "content": "x"}, f, True) == ("allow", 0)
    assert decide("Write", {"file_path": "src/app.py", "content": "x"}, f, False) == ("ask", 2)
    assert decide("Edit", {"file_path": str(f / ".." / "other.py")}, f, True) == ("ask", 3)
    assert decide("Write", {"file_path": str(f / ".claude" / "settings.json"), "content": "{}"}, f, True) == ("ask", 3)
    assert decide("Bash", {"command": "npm install"}, f, True) == ("ask", 2)
    assert decide("WebFetch", {"url": "https://x"}, f, True)[0] == "ask"
    assert decide("mcp__x__y", {}, f, True)[0] == "ask"
    assert decide("TodoWrite", {"todos": []}, f, True) == ("allow", 0)
    assert decide("AskUserQuestion", {"questions": []}, f, True)[0] == "question"
    assert describe("Bash", {"command": "npm test", "description": "Run the tests"})[0] == "run a command: Run the tests"


# ---------------------------------------------------------------- the main flow
def test_dashboard_start_creates_folder_opens_vscode_and_builds(make, settings):
    fake = FakeClaude([("text", "Writing the requirements."),
                       ("tool", "Write", {"file_path": "REQUIREMENTS.md", "content": "# Requirements"}),
                       ("tool", "Read", {"file_path": "IDEA.md"})])
    c = make(fake)
    s = start(c)
    folder = settings.jarvis_workspace / "habit-tracker"
    assert s["folder"] == str(folder.resolve())
    assert (folder / "IDEA.md").read_text(encoding="utf-8").startswith("# habit-tracker")
    assert c.opened == [folder.resolve()]
    done = wait_for(lambda: (p := project(c, s["id"]))["status"] == "done" and p)
    assert done["result"].startswith("Built it")
    assert done["claude_session_id"] == "sess-123"
    assert (folder / "REQUIREMENTS.md").exists()  # edit inside the folder: no card
    assert fake.calls[0][0] == FIRST_PROMPT.format(name="habit-tracker") and fake.calls[0][2] is None
    assert any(e["kind"] == "claude" and "requirements" in e["text"] for e in done["log"])
    assert pending(c) == []
    chat = c.get("/api/chat/history", headers=H).json()
    assert any("Claude Code finished habit-tracker" in m["content"] for m in chat.get("messages", chat if isinstance(chat, list) else []))


def test_command_waits_for_approval_then_runs(make):
    fake = FakeClaude([("tool", "Bash", {"command": "npm install", "description": "Install packages"})])
    c = make(fake)
    s = start(c)
    card = wait_for(lambda: pending(c))[0]
    assert card["tool"] == "claude_code_permission"
    assert card["summary"] == "Claude Code (habit-tracker) wants to run a command: Install packages"
    assert card["preview"] == "npm install"
    assert card["agent_label"] == "Claude Code: habit-tracker"
    assert card["mode"] == "safe" and card["tier"] == 2
    assert project(c, s["id"])["status"] == "waiting"
    assert c.post(f"/api/approvals/{card['id']}/approve", headers=H, json={}).status_code == 200
    wait_for(lambda: project(c, s["id"])["status"] == "done")
    assert fake.decisions == [("Bash", {"behavior": "allow"})]


def test_rejected_command_is_denied_to_claude(make):
    fake = FakeClaude([("tool", "Bash", {"command": "rm -rf build"})])
    c = make(fake)
    s = start(c)
    card = wait_for(lambda: pending(c))[0]
    assert c.post(f"/api/approvals/{card['id']}/reject", headers=H).status_code == 200
    wait_for(lambda: project(c, s["id"])["status"] == "done")
    name, d = fake.decisions[0]
    assert d["behavior"] == "deny" and "rejected" in d["message"]


def test_question_is_answered_from_the_dashboard(make):
    q = {"questions": [{"question": "Which platform?", "header": "Platform", "multiSelect": False,
                        "options": [{"label": "Web", "description": ""}, {"label": "Mobile", "description": ""}]}]}
    fake = FakeClaude([("tool", "AskUserQuestion", q)])
    c = make(fake)
    s = start(c)
    qs = wait_for(lambda: c.get("/api/claude/questions", headers=H).json()["questions"])
    assert qs[0]["project"] == "habit-tracker" and qs[0]["questions"][0]["question"] == "Which platform?"
    assert project(c, s["id"])["status"] == "waiting"
    r = c.post(f"/api/claude/questions/{qs[0]['id']}/answer", headers=H, json={"answers": {}})
    assert r.status_code == 400  # every question needs an answer
    r = c.post(f"/api/claude/questions/{qs[0]['id']}/answer", headers=H, json={"answers": {"Which platform?": "Web"}})
    assert r.status_code == 200
    wait_for(lambda: project(c, s["id"])["status"] == "done")
    assert fake.decisions[0][1] == {"behavior": "allow", "updated_input": {**q, "answers": {"Which platform?": "Web"}}}
    assert c.post(f"/api/claude/questions/{qs[0]['id']}/answer", headers=H,
                  json={"answers": {"Which platform?": "Web"}}).status_code == 409


def test_stop_withdraws_cards_and_interrupts(make):
    fake = FakeClaude([("tool", "Bash", {"command": "npm run build"})])
    c = make(fake)
    s = start(c)
    wait_for(lambda: pending(c))
    assert c.post(f"/api/claude/projects/{s['id']}/cancel", headers=H).json()["project"]["status"] == "cancelled"
    assert pending(c) == []
    c.app.state.claude.wait_idle(5)
    assert fake.decisions[0][1]["behavior"] == "deny"
    assert project(c, s["id"])["status"] == "cancelled"


def test_follow_up_resumes_the_same_claude_session(make):
    fake = FakeClaude([], [("text", "Added dark mode.")], final="Done.")
    c = make(fake)
    s = start(c)
    wait_for(lambda: project(c, s["id"])["status"] == "done")
    r = c.post(f"/api/claude/projects/{s['id']}/message", headers=H, json={"text": "Add dark mode"})
    assert r.status_code == 200
    wait_for(lambda: len(fake.calls) == 2 and project(c, s["id"])["status"] == "done")
    assert fake.calls[1][0] == "Add dark mode" and fake.calls[1][2] == "sess-123"
    assert any(e["kind"] == "you" and e["text"] == "Add dark mode" for e in project(c, s["id"])["log"])


def test_error_marks_failed(make):
    c = make(FakeClaude([("fail", "Not logged in. Please run /login")]))
    s = start(c)
    p = wait_for(lambda: (p := project(c, s["id"]))["status"] == "failed" and p)
    assert "Not logged in" in p["error"]


def test_name_rules(make, settings):
    c = make(FakeClaude())
    (settings.jarvis_workspace / "taken").mkdir()
    for bad in ("../escape", "a/b", "CON", "trailing.", ""):
        r = c.post("/api/claude/projects", headers=H, json={"name": bad or " ", "idea": "Something worth building here."})
        assert r.status_code in (400, 422), bad
    assert c.post("/api/claude/projects", headers=H,
                  json={"name": "taken", "idea": "Something worth building here."}).status_code == 409
    assert list(settings.jarvis_workspace.iterdir()) == [settings.jarvis_workspace / "taken"]


def test_chat_tool_needs_the_start_card(make, settings):
    class LLM:
        def __init__(self):
            self.steps = [LLMResponse(calls=[ToolCall("build_with_claude", {"name": "todo-app",
                                                                          "idea": "A todo app with due dates.",
                                                                          "where": "background"})]),
                          LLMResponse(text="Approve the card to start.")]

        def generate(self, messages, tools, system):
            assert "build_with_claude" in [t["name"] for t in tools]
            return self.steps.pop(0)

    fake = FakeClaude()
    c = make(fake, llm=LLM())
    r = c.post("/api/chat", headers=H, json={"message": "build me a todo app in vs code"})
    assert r.status_code == 200, r.text
    assert not (settings.jarvis_workspace / "todo-app").exists()  # nothing happens before the approval
    assert fake.calls == []
    card = pending(c)[0]
    assert card["tool"] == "start_claude_project" and "todo-app" in card["summary"]
    assert c.post(f"/api/approvals/{card['id']}/approve", headers=H, json={}).status_code == 200
    s = c.get("/api/claude/projects", headers=H).json()["projects"][0]
    wait_for(lambda: project(c, s["id"])["status"] == "done")
    assert (settings.jarvis_workspace / "todo-app" / "IDEA.md").exists()


def test_rejected_start_card_cancels(make, settings):
    c = make(FakeClaude())
    svc = c.app.state.claude
    s = svc.create("notes", "A notes app with tags and search.", source="chat")
    c.post(f"/api/approvals/{s['start_action_id']}/reject", headers=H)
    assert project(c, s["id"])["status"] == "cancelled"
    assert not (settings.jarvis_workspace / "notes").exists()


def test_restart_marks_running_session_interrupted(make, settings):
    fake = FakeClaude([("tool", "Bash", {"command": "npm test"})])
    c = make(fake)
    s = start(c)
    wait_for(lambda: pending(c))
    svc = c.app.state.claude
    assert svc.recover() == 1  # what a restart does at startup
    assert project(c, s["id"])["status"] == "interrupted"
    assert pending(c) == []


# ---------------------------------------------------------------- v1.12: Claude in VS Code
def test_vscode_mode_opens_claude_panel_with_the_prompt(make, settings):
    fake = FakeClaude()
    c = make(fake)
    r = c.post("/api/claude/projects", headers=H, json={"name": "weather-app", "idea": "A weather app for my city."})
    assert r.status_code == 200, r.text
    p = r.json()["project"]
    folder = settings.jarvis_workspace / "weather-app"
    assert p["mode"] == "vscode" and p["status"] == "done" and "press Enter in VS Code" in p["result"]
    assert (folder / "IDEA.md").exists() and "REQUIREMENTS.md" in (folder / "PROMPT.md").read_text(encoding="utf-8")
    [(opened_folder, prompt)] = c.opened
    assert opened_folder == folder.resolve() and 'called "weather-app"' in prompt
    assert fake.calls == []  # JARVIS does not run Claude itself in this mode
    c.post(f"/api/claude/projects/{p['id']}/message", headers=H, json={"text": "Add a dark mode"})
    assert c.opened[-1] == (folder.resolve(), "Add a dark mode")


def test_chat_defaults_to_vscode_after_the_start_card(make, settings):
    from backend.core.llm import LLMResponse, ToolCall

    class LLM:
        steps = [LLMResponse(calls=[ToolCall("build_with_claude", {"name": "notes-app", "idea": "A notes app with tags."})]),
                 LLMResponse(text="Approve the card.")]

        def generate(self, messages, tools, system):
            return self.steps.pop(0)

    c = make(FakeClaude(), llm=LLM())
    c.post("/api/chat", headers=H, json={"message": "build a notes app with claude in vs code"})
    card = pending(c)[0]
    assert "press Enter in VS Code" in card["summary"] and not (settings.jarvis_workspace / "notes-app").exists()
    c.post(f"/api/approvals/{card['id']}/approve", headers=H, json={})
    assert (settings.jarvis_workspace / "notes-app" / "PROMPT.md").exists() and len(c.opened) == 1
