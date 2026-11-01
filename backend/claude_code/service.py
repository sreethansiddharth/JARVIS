"""Claude Code projects (v1.8): give JARVIS a project name and an idea, and Claude Code builds it on this PC.

From chat it becomes ONE approval card ("Create project X and let Claude Code build it"); from the Claude page, pressing
Start is the approval. Then JARVIS creates the folder in the workspace, writes your idea to IDEA.md, opens the folder in
VS Code, and runs a Claude Code session there (Claude Agent SDK, signed in with your own Claude account). Claude first
asks what it needs to know, writes REQUIREMENTS.md, then builds the project.

You stay in charge from the dashboard (or the phone):
- Claude's questions appear as question cards with its options; your answer goes straight back to Claude.
- Reads and file edits INSIDE the project folder are allowed (edits can be switched to ask-each-time per project).
- Every command, web access, MCP tool, anything outside the folder and anything under the folder's .claude/ becomes a
  normal approval card tagged "Claude Code: <project>", and Claude waits for your decision. A rejection is sent back
  to Claude as "the user said no".
When it finishes, the summary is posted in chat, and you can send it follow-up instructions from the Claude page.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote

from ..core.db import connect
from ..security.policy import Classification
from ..tools.registry import Prepared, Tool, ToolContext, ToolError
from .store import LIVE, TERMINAL, ClaudeStore

TOOL_NAMES = {"build_with_claude"}
INTERNAL_START = "start_claude_project"
PERMISSION_TOOL = "claude_code_permission"
MAX_LIVE = 3  # Claude Code sessions running at the same time
MAX_IDEA = 20000
MAX_MESSAGE = 8000
MAX_ANSWER = 2000
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,59}$")
WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}

READ_TOOLS = {"Read", "Glob", "Grep", "LS", "NotebookRead"}
EDIT_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
# Claude Code's own bookkeeping: planning, to-do lists, sub-agents (whose tool calls come through here again), and
# reading/stopping the background commands you already approved.
FREE_TOOLS = {"TodoWrite", "Task", "Agent", "ToolSearch", "ExitPlanMode", "BashOutput", "TaskOutput", "KillShell", "KillBash"}

FIRST_PROMPT = """You are starting a brand-new project called "{name}" in the current folder. The user's idea is in IDEA.md.

1. Read IDEA.md. If something essential is unclear (who it is for, platform, must-have features, strong tech
   preferences), ask the user with the AskUserQuestion tool: at most 4 questions in one call, each with clear options.
   Decide everything else yourself with sensible defaults.
2. Write REQUIREMENTS.md: a complete requirements document (goal, users, features with acceptance criteria, tech
   stack, folder structure, how to run and test it, milestones).
3. Build the project according to REQUIREMENTS.md, milestone by milestone, and test it as you go.
4. Finish with a short summary: what you built, how to run it, and anything left to do."""

SYSTEM_APPEND = """
You are being run by JARVIS, the user's personal assistant. The user is NOT at this terminal: they answer your
AskUserQuestion questions and approve your commands from the JARVIS dashboard, often on their phone, so a decision
can take minutes; that is normal, just wait. If a tool call is denied, the user said no: do not retry the same thing;
find another way or explain what you need. Work only inside the current project folder. Keep commands
non-interactive (no prompts, no watchers that never exit). Never ask for or handle passwords or API keys."""


class ClaudeCodeError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message, self.status = message, status


def sdk_installed() -> bool:
    return importlib.util.find_spec("claude_agent_sdk") is not None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ================================================================ the permission rules
def _inside(raw: str, root: Path, within: Path | None = None) -> bool:
    """Is `raw` (relative paths are relative to the project `root`) inside `within` (default: the root)?"""
    within = within or root
    try:
        p = Path(raw)
        p = (p if p.is_absolute() else root / p).resolve()
    except (OSError, ValueError):
        return False
    return p == within or within in p.parents


def _targets(inp: dict) -> list[str]:
    return [str(inp[k]) for k in ("file_path", "path", "notebook_path") if isinstance(inp.get(k), str) and inp[k]]


def decide(tool: str, inp: dict, folder: Path, auto_edits: bool) -> tuple[str, int]:
    """("allow" | "ask" | "question", tier of the approval card). Unknown tools ask."""
    if tool == "AskUserQuestion":
        return "question", 0
    if tool in FREE_TOOLS:
        return "allow", 0
    root = Path(folder).resolve()
    targets = _targets(inp)
    inside = all(_inside(t, root) for t in targets)
    if tool in READ_TOOLS:
        return ("allow", 0) if inside else ("ask", 2)
    if tool in EDIT_TOOLS:
        if not targets or not inside or any(_inside(t, root, root / ".claude") for t in targets):
            return "ask", 3  # outside the project, or Claude's own settings (could grant itself permissions)
        return ("allow", 0) if auto_edits else ("ask", 2)
    return "ask", 2  # Bash, PowerShell, WebFetch, WebSearch, MCP tools, anything new


def describe(tool: str, inp: dict) -> tuple[str, str | None]:
    """(what Claude wants to do, preview for the approval card)."""
    targets = _targets(inp)
    if tool in ("Bash", "PowerShell"):
        cmd = str(inp.get("command", ""))
        what = str(inp.get("description") or "").strip() or (cmd.splitlines()[0][:100] if cmd.strip() else "")
        return (f"run a command: {what}" if what else "run a command"), cmd[:4000] or None
    if tool in EDIT_TOOLS:
        verb = "write" if tool == "Write" else "edit"
        body = inp.get("content") if tool == "Write" else inp.get("new_string") or inp.get("new_source")
        if tool == "MultiEdit" and isinstance(inp.get("edits"), list):
            body = "\n---\n".join(str(e.get("new_string", "")) for e in inp["edits"] if isinstance(e, dict))
        return f"{verb} {targets[0] if targets else 'a file'}", (str(body)[:4000] if body is not None else None)
    if tool in READ_TOOLS:
        return f"read {targets[0] if targets else 'files'}", None
    if tool == "WebFetch":
        return f"open the web page {str(inp.get('url', ''))[:200]}", str(inp.get("prompt") or "")[:2000] or None
    if tool == "WebSearch":
        return f"search the web for: {str(inp.get('query', ''))[:200]}", None
    return f"use the tool {tool}", json.dumps(inp, indent=1, default=str)[:4000]


# ================================================================ the real Claude Code runner (Claude Agent SDK)
async def sdk_run(*, prompt: str, cwd: Path, resume: str | None, can_use_tool, on_event, on_client, model: str,
                  max_turns: int, system_append: str) -> dict:
    from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, PermissionResultAllow,
                                  PermissionResultDeny, ResultMessage, SystemMessage, TextBlock, ToolUseBlock)

    async def cb(name, inp, _ctx):
        d = await can_use_tool(name, inp)
        if d["behavior"] == "allow":
            return PermissionResultAllow(updated_input=d.get("updated_input"))
        return PermissionResultDeny(message=d.get("message", ""), interrupt=bool(d.get("interrupt")))

    # setting_sources=["project"]: the user's global allow-rules must not bypass the dashboard; the project's own
    # .claude/ settings can only be written through a Tier 3 approval card.
    opts = ClaudeAgentOptions(cwd=str(cwd), can_use_tool=cb, resume=resume, model=model or None, max_turns=max_turns,
                              system_prompt={"type": "preset", "preset": "claude_code", "append": system_append},
                              setting_sources=["project"])
    out: dict = {"session_id": resume, "result": None, "is_error": False, "turns": 0, "cost_usd": 0.0}
    async with ClaudeSDKClient(opts) as client:
        on_client(client)
        await client.query(prompt)
        async for m in client.receive_response():
            if isinstance(m, SystemMessage) and isinstance(getattr(m, "data", None), dict) and m.data.get("session_id"):
                out["session_id"] = m.data["session_id"]
                on_event("session", "", session_id=m.data["session_id"])
            elif isinstance(m, AssistantMessage):
                for b in m.content:
                    if isinstance(b, TextBlock) and b.text.strip():
                        on_event("claude", b.text)
                    elif isinstance(b, ToolUseBlock) and b.name != "AskUserQuestion":  # questions get their own line
                        on_event("tool", describe(b.name, b.input or {})[0])
            elif isinstance(m, ResultMessage):
                out.update(session_id=m.session_id or out["session_id"], result=m.result, turns=m.num_turns or 0,
                           cost_usd=m.total_cost_usd or 0.0, is_error=bool(m.is_error),
                           error="; ".join(m.errors or []) or m.subtype if m.is_error else None)
    return out


def open_in_vscode(folder: Path) -> bool:
    exe = shutil.which("code")
    if not exe:
        return False
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    subprocess.Popen([exe, str(folder)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=flags)
    return True


VSCODE_PROMPT = """You are starting a brand-new project called "{name}" in this folder. My idea is in IDEA.md.

1. Read IDEA.md. If something essential is unclear (who it is for, platform, must-have features, strong tech
   preferences), ask me first: at most 4 short questions with clear options. Decide everything else yourself.
2. Write REQUIREMENTS.md: goal, users, features with acceptance criteria, tech stack, folder structure, how to run and
   test it, milestones.
3. Build the project according to REQUIREMENTS.md, milestone by milestone, and test it as you go.
4. Finish with a short summary: what you built, how to run it, and anything left to do."""


def open_claude_in_vscode(folder: Path, prompt: str, delay: float = 5.0) -> bool:
    """Open `folder` in VS Code, then Claude's panel there with `prompt` typed in (you press Enter).
    Uses the Claude extension's own link: vscode://anthropic.claude-code/open?prompt=..."""
    exe = shutil.which("code")
    if not exe:
        return False
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    subprocess.Popen([exe, str(folder)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=flags)

    def later():  # the new window must be the active one before the link arrives
        time.sleep(delay)
        url = "vscode://anthropic.claude-code/open?prompt=" + quote(prompt, safe="")
        subprocess.Popen([exe, "--open-url", url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=flags)

    threading.Thread(target=later, daemon=True, name="claude-vscode-open").start()
    return True


class Cancelled(Exception):
    pass


# ================================================================ the service
class ClaudeCodeService:
    def __init__(self, store: ClaudeStore, ctx: ToolContext, approvals, logger, hub=None, run_fn=None,
                 open_editor: Callable[[Path], bool] | None = None, model: str = "", max_turns: int = 300,
                 poll: float = 1.0, open_claude: Callable[[Path, str], bool] | None = None) -> None:
        self.store, self.ctx, self.approvals, self.logger, self.hub = store, ctx, approvals, logger, hub
        self.available = run_fn is not None or sdk_installed()
        self.run_fn: Callable[..., Awaitable[dict]] = run_fn or sdk_run
        self.open_editor = open_editor or open_in_vscode
        self.open_claude = open_claude or open_claude_in_vscode
        self.model, self.max_turns, self.poll = model, max_turns, poll
        self._requests: dict[str, dict] = {}  # approval request id -> what Claude is waiting to do
        self._runs: dict[str, dict] = {}  # session id -> {"thread", "loop", "client", "cancel", "waits"}
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- reading
    def info(self) -> dict:
        return {"available": self.available, "max_live": MAX_LIVE, "workspace": str(self.ctx.workspace)}

    def get(self, sid: str) -> dict:
        s = self.store.session(sid)
        if s is None:
            raise ClaudeCodeError("No such Claude project.", 404)
        if s["status"] == "awaiting_start" and s["start_action_id"] and self.approvals:
            try:
                st = self.approvals.get(s["start_action_id"])["status"]
            except Exception:  # noqa: BLE001
                st = None
            if st in ("rejected", "expired", "failed"):  # the start card was turned down: it never runs
                self.store.update(sid, status="cancelled", error=f"The start card was {st}.", finished_at=_now(),
                                  only_status=("awaiting_start",))
                s = self.store.session(sid)
        s["questions"] = self.store.questions(None, sid)  # type: ignore[index]
        return s  # type: ignore[return-value]

    def list(self) -> list[dict]:
        return [self.get(s["id"]) for s in self.store.sessions()]

    def pending_questions(self) -> list[dict]:
        out = []
        for q in self.store.questions("pending"):
            s = self.store.session(q["session_id"])
            out.append({**q, "project": s["name"] if s else "?"})
        return out

    # ---------------------------------------------------------------- creating / starting
    def _need_sdk(self) -> None:
        if not self.available:
            raise ClaudeCodeError("Claude Code isn't installed for JARVIS. Run: .venv\\Scripts\\python -m pip install "
                                  "-r requirements-claude.txt, then restart JARVIS.", 503)

    def _folder(self, name: str) -> Path:
        name = " ".join(str(name or "").split())
        if not NAME_RE.match(name) or name.endswith((".", " ")) or name.split(".")[0].lower() in WINDOWS_RESERVED:
            raise ClaudeCodeError("Use a project name of 1-60 letters, digits, spaces, dots, - or _ (e.g. habit-tracker).")
        ws = Path(self.ctx.workspace).resolve()
        folder = (ws / name).resolve()
        if folder.parent != ws:
            raise ClaudeCodeError("The project folder must be directly inside the workspace.")
        if folder.exists():
            raise ClaudeCodeError(f'A folder named "{name}" already exists in the workspace. Pick another name.', 409)
        for s in self.store.sessions(200):
            if s["status"] not in TERMINAL and Path(s["folder"]) == folder:
                raise ClaudeCodeError(f'A Claude project named "{name}" is already waiting or running.', 409)
        return folder

    def create(self, name: str, idea: str, source: str = "dashboard", auto_edits: bool = True, start: bool = False,
               mode: str = "vscode") -> dict:
        if mode not in ("vscode", "background"):
            raise ClaudeCodeError("mode must be 'vscode' or 'background'.")
        if mode == "background":
            self._need_sdk()
        idea = str(idea or "").strip()
        if len(idea) < 10:
            raise ClaudeCodeError("Describe the idea in at least a sentence.")
        if len(idea) > MAX_IDEA:
            raise ClaudeCodeError(f"The idea can be at most {MAX_IDEA} characters.")
        folder = self._folder(name)
        s = self.store.create(folder.name, idea, str(folder), source, auto_edits, mode)
        self.logger.log("claude_project_created", f"Claude Code project '{folder.name}' from {source}", session_id=s["id"],
                        folder=str(folder), auto_edits=auto_edits, mode=mode)
        if start:
            return self.start(s["id"])
        if source == "chat":
            res = self.approvals.propose(INTERNAL_START, {"session_id": s["id"]})
            if not res.get("ok"):
                self.store.update(s["id"], status="cancelled", error=res.get("error"), finished_at=_now())
                raise ClaudeCodeError(res.get("error", "Could not create the start card."), 500)
            self.store.update(s["id"], start_action_id=res["action_id"])
        return self.get(s["id"])

    def _live_count(self) -> int:
        with self._lock:
            return sum(1 for r in self._runs.values() if r["thread"].is_alive())

    def start(self, sid: str) -> dict:
        if (self.store.session(sid) or {}).get("mode") == "vscode":
            return self._start_vscode(sid)
        self._need_sdk()
        if self._live_count() >= MAX_LIVE:
            raise ClaudeCodeError(f"At most {MAX_LIVE} Claude projects can run at once. Wait for one to finish.", 409)
        if not self.store.update(sid, status="running", started_at=_now(), only_status=("awaiting_start",)):
            raise ClaudeCodeError(f"This project is already {self.get(sid)['status'].replace('_', ' ')}.", 409)
        s = self.get(sid)
        if s["start_action_id"]:  # started from the Claude page while its card was still open
            try:
                if self.approvals.get(s["start_action_id"])["status"] == "pending":
                    self.approvals.reject(s["start_action_id"])
            except Exception:  # noqa: BLE001
                pass
        folder = Path(s["folder"])
        try:
            folder.mkdir(parents=False, exist_ok=False)
            (folder / "IDEA.md").write_text(f"# {s['name']}\n\n{s['idea']}\n", encoding="utf-8")
        except OSError as e:
            self.store.update(sid, status="failed", error=f"Could not create the folder ({type(e).__name__}).",
                              finished_at=_now())
            raise ClaudeCodeError(f"Could not create the project folder ({type(e).__name__}).", 500) from None
        self.logger.log("claude_project_started", f"Claude Code started on '{s['name']}'", session_id=sid,
                        folder=str(folder))
        self.store.append_log(sid, "jarvis", f"Created {folder} with IDEA.md.")
        try:
            opened = self.open_editor(folder)
        except Exception:  # noqa: BLE001 - VS Code is a convenience; the build goes on without it
            opened = False
        self.store.append_log(sid, "jarvis", "Opened the folder in VS Code." if opened else
                              "Could not open VS Code (the `code` command was not found); the build goes on.")
        self._spawn(sid, FIRST_PROMPT.format(name=s["name"]), None)
        return self.get(sid)

    def _start_vscode(self, sid: str) -> dict:
        """Claude in VS Code: create the folder + IDEA.md + PROMPT.md, open it in VS Code, and open Claude's panel
        there with the build prompt typed in. You press Enter, answer Claude's questions and approve its steps in VS
        Code itself (JARVIS can't see or approve inside that panel)."""
        if not self.store.update(sid, status="running", started_at=_now(), only_status=("awaiting_start",)):
            raise ClaudeCodeError(f"This project is already {self.get(sid)['status'].replace('_', ' ')}.", 409)
        s = self.get(sid)
        if s["start_action_id"]:
            try:
                if self.approvals.get(s["start_action_id"])["status"] == "pending":
                    self.approvals.reject(s["start_action_id"])
            except Exception:  # noqa: BLE001
                pass
        folder = Path(s["folder"])
        prompt = VSCODE_PROMPT.format(name=s["name"])
        try:
            folder.mkdir(parents=False, exist_ok=False)
            (folder / "IDEA.md").write_text(f"# {s['name']}\n\n{s['idea']}\n", encoding="utf-8")
            (folder / "PROMPT.md").write_text(prompt + "\n", encoding="utf-8")
        except OSError as e:
            self.store.update(sid, status="failed", error=f"Could not create the folder ({type(e).__name__}).",
                              finished_at=_now())
            raise ClaudeCodeError(f"Could not create the project folder ({type(e).__name__}).", 500) from None
        self.store.append_log(sid, "jarvis", f"Created {folder} with IDEA.md and PROMPT.md.")
        try:
            opened = self.open_claude(folder, prompt)
        except Exception:  # noqa: BLE001
            opened = False
        if not opened:
            self.store.update(sid, status="failed", finished_at=_now(),
                              error="VS Code's `code` command was not found. Open the folder yourself and paste PROMPT.md "
                                    "into Claude.")
            return self.get(sid)
        result = ("Opened in VS Code. Claude's panel there has the build prompt typed in: **press Enter in VS Code to "
                  "start**. Answer its questions and approve its steps in VS Code. The prompt is also saved as PROMPT.md.")
        self.store.append_log(sid, "jarvis", "Opened VS Code and Claude's panel with the prompt.")
        self.store.update(sid, status="done", result=result, finished_at=_now(), only_status=("running",))
        self.logger.log("claude_project_vscode", f"Opened '{s['name']}' in VS Code with Claude's prompt ready",
                        session_id=sid, folder=str(folder))
        return self.get(sid)

    def send(self, sid: str, text: str) -> dict:
        """A follow-up instruction. Background projects: Claude continues the same conversation. VS Code projects:
        Claude's panel opens again in that folder with your text typed in."""
        text = str(text or "").strip()
        if not text or len(text) > MAX_MESSAGE:
            raise ClaudeCodeError(f"Write a message of 1-{MAX_MESSAGE} characters.")
        s = self.get(sid)
        if s.get("mode") == "vscode":
            if not Path(s["folder"]).is_dir():
                raise ClaudeCodeError("The project folder no longer exists.", 409)
            if not self.open_claude(Path(s["folder"]), text):
                raise ClaudeCodeError("VS Code's `code` command was not found.", 503)
            self.store.append_log(s["id"], "you", text)
            self.store.append_log(s["id"], "jarvis", "Opened Claude's panel in VS Code with your message typed in.")
            return self.get(sid)
        self._need_sdk()
        if s["status"] not in TERMINAL:
            raise ClaudeCodeError("Claude is still working on this project; wait until it finishes.", 409)
        if not Path(s["folder"]).is_dir():
            raise ClaudeCodeError("The project folder no longer exists.", 409)
        if self._live_count() >= MAX_LIVE:
            raise ClaudeCodeError(f"At most {MAX_LIVE} Claude projects can run at once. Wait for one to finish.", 409)
        if not self.store.update(sid, status="running", error=None, finished_at=None, only_status=TERMINAL):
            raise ClaudeCodeError("This project just changed; try again.", 409)
        self.store.append_log(sid, "you", text)
        self.logger.log("claude_project_message", f"Follow-up sent to Claude Code on '{s['name']}'", session_id=sid)
        prompt = text if s["claude_session_id"] else FIRST_PROMPT.format(name=s["name"]) + "\n\nAlso: " + text
        self._spawn(sid, prompt, s["claude_session_id"])
        return self.get(sid)

    # ---------------------------------------------------------------- stopping
    def cancel(self, sid: str) -> dict:
        s = self.get(sid)
        if s["status"] in TERMINAL:
            raise ClaudeCodeError(f"This project is already {s['status']}.", 409)
        if s["status"] == "awaiting_start" and s["start_action_id"]:
            try:
                self.approvals.reject(s["start_action_id"])
            except Exception:  # noqa: BLE001 - already decided
                pass
        self.store.update(sid, status="cancelled", error="Stopped by you.", finished_at=_now(),
                          only_status=("awaiting_start", *LIVE))
        self._withdraw(sid)
        with self._lock:
            run = self._runs.get(sid)
        if run:
            run["cancel"] = True
            loop, client = run.get("loop"), run.get("client")
            if loop is not None and client is not None and not loop.is_closed():
                try:
                    asyncio.run_coroutine_threadsafe(client.interrupt(), loop)
                except RuntimeError:
                    pass
        self.store.append_log(sid, "jarvis", "Stopped by you.")
        self.logger.log("claude_project_cancelled", f"Claude Code stopped on '{s['name']}'", session_id=sid)
        return self.get(sid)

    def _withdraw(self, sid: str) -> None:
        """Take back this project's open approval cards and questions."""
        if self.approvals:
            self.approvals.cancel_project_actions(f"claude:{sid}")
        self.store.cancel_questions(sid)

    def recover(self) -> int:
        """At startup: a session that was mid-way is marked interrupted; Continue picks it up again."""
        n = 0
        for s in self.store.unfinished():
            self.store.update(s["id"], status="interrupted", error="Interrupted by a restart. Send a message to continue.",
                              finished_at=_now())
            self._withdraw(s["id"])
            n += 1
        if n:
            self.logger.log("claude_recovered", f"{n} Claude Code project(s) were interrupted by a restart", sessions=n)
        return n

    def wait_idle(self, timeout: float = 30) -> bool:
        """Tests: wait until every session thread has ended."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                alive = [r["thread"] for r in self._runs.values() if r["thread"].is_alive()]
            if not alive:
                return True
            alive[0].join(0.05)
        return False

    # ---------------------------------------------------------------- answering questions
    def answer(self, qid: str, answers: Any) -> dict:
        q = self.store.question(qid)
        if q is None:
            raise ClaudeCodeError("No such question.", 404)
        if q["status"] != "pending":
            raise ClaudeCodeError(f"This question was already {q['status']}.", 409)
        if not isinstance(answers, dict):
            raise ClaudeCodeError("Answer every question.")
        clean = {}
        for item in q["questions"]:
            text = str(item.get("question", ""))
            a = answers.get(text)
            a = " ".join(str(a).split()) if a is not None else ""
            if not a:
                raise ClaudeCodeError(f'Answer: "{text[:120]}"')
            clean[text] = a[:MAX_ANSWER]
        if not self.store.answer(qid, clean):
            raise ClaudeCodeError("This question was just answered or withdrawn.", 409)
        self.store.append_log(q["session_id"], "you", "\n".join(f"{k} -> {v}" for k, v in clean.items()))
        self.logger.log("claude_question_answered", "You answered Claude Code's question", session_id=q["session_id"],
                        question_id=qid)
        return self.store.question(qid)  # type: ignore[return-value]

    # ---------------------------------------------------------------- one session run
    def _spawn(self, sid: str, prompt: str, resume: str | None) -> None:
        run = {"cancel": False, "loop": None, "client": None, "waits": 0}
        run["thread"] = threading.Thread(target=self._thread, args=(sid, prompt, resume, run), daemon=True,
                                         name=f"claude-{sid[:6]}")
        with self._lock:
            self._runs[sid] = run
        run["thread"].start()

    def _event(self, sid: str, kind: str, text: str, session_id: str | None = None) -> None:
        if session_id:
            self.store.update(sid, claude_session_id=session_id)
            return
        self.store.append_log(sid, kind, text)
        if self.hub:
            self.hub.publish({"type": "claude", "session_id": sid})

    def _set_waiting(self, sid: str, run: dict, delta: int) -> None:
        with self._lock:
            run["waits"] = max(0, run["waits"] + delta)
            waiting = run["waits"] > 0
        if waiting:
            self.store.update(sid, status="waiting", only_status=("running",))
        else:
            self.store.update(sid, status="running", only_status=("waiting",))

    def _thread(self, sid: str, prompt: str, resume: str | None, run: dict) -> None:
        s = self.store.session(sid)
        if s is None:
            return
        loop = asyncio.new_event_loop()
        run["loop"] = loop
        folder, auto_edits = Path(s["folder"]), s["auto_edits"]

        async def can_use_tool(name: str, inp: dict) -> dict:
            if run["cancel"]:
                return {"behavior": "deny", "message": "The user stopped this project.", "interrupt": True}
            verdict, tier = decide(name, inp or {}, folder, auto_edits)
            if verdict == "allow":
                return {"behavior": "allow"}
            if verdict == "question" and not (isinstance(inp.get("questions"), list) and inp["questions"]):
                return {"behavior": "deny", "message": "AskUserQuestion needs a non-empty 'questions' list."}
            try:
                if verdict == "question":
                    answers = await self._ask(sid, run, inp)
                    return {"behavior": "allow", "updated_input": {**inp, "answers": answers}}
                status, why = await self._approve(sid, run, name, inp, tier)
            except Cancelled:
                return {"behavior": "deny", "message": "The user stopped this project.", "interrupt": True}
            if status == "executed":
                return {"behavior": "allow"}
            return {"behavior": "deny", "message": why}

        try:
            out = loop.run_until_complete(self.run_fn(
                prompt=prompt, cwd=folder, resume=resume, can_use_tool=can_use_tool,
                on_event=lambda kind, text, session_id=None: self._event(sid, kind, text, session_id),
                on_client=lambda c: run.__setitem__("client", c), model=self.model, max_turns=self.max_turns,
                system_append=SYSTEM_APPEND))
            self._finish(sid, out)
        except Exception as e:  # noqa: BLE001 - a session failure must never take JARVIS down
            if not run["cancel"]:
                msg = str(e).strip().splitlines()[0][:300] if str(e).strip() else type(e).__name__
                self.store.update(sid, status="failed", error=f"Claude Code stopped with an error: {msg}",
                                  finished_at=_now(), only_status=LIVE)
                self._withdraw(sid)
                self.logger.log("claude_project_failed", f"Claude Code failed on '{s['name']}'", session_id=sid,
                                error=type(e).__name__)
        finally:
            loop.close()
            if self.hub:
                self.hub.publish({"type": "claude", "session_id": sid})

    def _finish(self, sid: str, out: dict) -> None:
        s = self.store.session(sid)
        if s is None:
            return
        fields: dict = {"turns": s["turns"] + int(out.get("turns") or 0),
                        "cost_usd": round(s["cost_usd"] + float(out.get("cost_usd") or 0), 4)}
        if out.get("session_id"):
            fields["claude_session_id"] = out["session_id"]
        self.store.update(sid, **fields)
        if s["status"] == "cancelled":
            return
        result = str(out.get("result") or "").strip()
        if out.get("is_error"):
            err = str(out.get("error") or "Claude Code stopped with an error.")[:1000]
            self.store.update(sid, status="failed", error=err, result=result[:8000] or None, finished_at=_now(),
                              only_status=LIVE)
            self._withdraw(sid)
            self.logger.log("claude_project_failed", f"Claude Code failed on '{s['name']}': {err[:200]}", session_id=sid)
            self._post_chat(f"**Claude Code stopped on {s['name']}** with an error: {err[:400]}\n\nSend it a message "
                            "from the Claude page to continue.")
            return
        self.store.update(sid, status="done", result=result[:8000] or "(Finished without a summary.)", finished_at=_now(),
                          only_status=LIVE)
        self.logger.log("claude_project_done", f"Claude Code finished '{s['name']}'", session_id=sid, turns=fields["turns"])
        self._post_chat(f"**Claude Code finished {s['name']}** ({s['folder']})\n\n{result[:3000]}")

    def _post_chat(self, text: str) -> None:
        try:
            with connect(self.store.db_path) as conn:
                conn.execute("INSERT INTO chat_messages (created_at, role, content) VALUES (?,?,?)", (_now(), "assistant", text))
            if self.hub:
                self.hub.publish({"type": "chat", "role": "assistant", "id": uuid.uuid4().hex, "content": text,
                                  "origin": "claude"})
        except Exception as e:  # noqa: BLE001 - a summary must never break a session
            self.logger.log("claude_summary_error", "Could not post the Claude Code summary", error=type(e).__name__)

    async def _ask(self, sid: str, run: dict, inp: dict) -> dict:
        questions = inp["questions"]
        self._set_waiting(sid, run, +1)  # before the question is visible, so "waiting" is never behind it
        try:
            self._event(sid, "question", "\n".join(str(x.get("question", "")) for x in questions if isinstance(x, dict)))
            q = self.store.add_question(sid, questions)
            s = self.store.session(sid)
            self.logger.log("claude_question", f"Claude Code ({s['name'] if s else '?'}) has {len(questions)} question(s) "
                            "for you", session_id=sid, question_id=q["id"])
            while True:
                cur = self.store.question(q["id"])
                if cur is None or cur["status"] == "cancelled" or run["cancel"]:
                    raise Cancelled()
                if cur["status"] == "answered":
                    return cur["answers"]
                await asyncio.sleep(self.poll)
        finally:
            self._set_waiting(sid, run, -1)

    async def _approve(self, sid: str, run: dict, tool: str, inp: dict, tier: int) -> tuple[str, str]:
        s = self.store.session(sid)
        rid = uuid.uuid4().hex
        self._requests[rid] = {"session_id": sid, "project": s["name"] if s else "?", "folder": s["folder"] if s else "",
                               "tool": tool, "input": inp, "tier": tier}
        try:
            self._set_waiting(sid, run, +1)  # before the card is visible
            try:
                res = self.approvals.propose(PERMISSION_TOOL, {"request_id": rid}, project_id=f"claude:{sid}", agent_id=sid)
                if not res.get("ok") or res.get("status") != "awaiting_approval":
                    return "failed", f"JARVIS could not ask the user about this: {res.get('error', 'unknown error')}"
                while True:
                    rec = self.approvals.get(res["action_id"])
                    if rec["status"] in ("executed", "failed", "rejected", "expired"):
                        break
                    if run["cancel"]:
                        raise Cancelled()
                    await asyncio.sleep(self.poll)
            finally:
                self._set_waiting(sid, run, -1)
        finally:
            self._requests.pop(rid, None)
        if rec["status"] == "executed":
            self._event(sid, "jarvis", f"You approved: {rec['summary']}")
            return "executed", ""
        self._event(sid, "jarvis", f"You {rec['status']}: {rec['summary']}" if rec["status"] != "failed" else
                    f"Approval failed: {rec['summary']}")
        why = {"rejected": "The user rejected this on the JARVIS dashboard.",
               "expired": "The user did not decide in time (the approval expired)."}.get(rec["status"], "The approval failed.")
        return rec["status"], why

    # ---------------------------------------------------------------- approval-card plumbing
    def prepare_permission(self, request_id: str) -> Prepared:
        r = self._requests.get(request_id)
        if r is None:
            raise ToolError("Claude Code is no longer waiting for this.")
        what, preview = describe(r["tool"], r["input"])
        targets = [str((Path(r["folder"]) / t).resolve()) if not Path(t).is_absolute() else str(Path(t).resolve())
                   for t in _targets(r["input"])] or [r["folder"]]
        return Prepared(op="claude_tool", summary=f"Claude Code ({r['project']}) wants to {what}", paths=targets,
                        preview=preview, classification=Classification(
                            tier=r["tier"], mode="safe", project=r["project"],
                            reasons=[f"Claude Code tool {r['tool']}"]))


# ================================================================ tools
def make_tools(svc: ClaudeCodeService) -> list[Tool]:
    def build_with_claude(ctx: ToolContext, name: str, idea: str, where: str = "vscode") -> dict:
        try:
            s = svc.create(name, idea, source="chat", mode=where)
        except ClaudeCodeError as e:
            raise ToolError(e.message) from None
        if where == "vscode":
            return {"status": "awaiting_approval", "action_id": s["start_action_id"], "project": s["name"],
                    "folder": s["folder"],
                    "note": "NOTHING has started yet. The user must tap Approve on the card. Then JARVIS creates the "
                            "folder, opens it in VS Code and opens Claude's panel there with the build prompt typed in; "
                            "the user presses Enter in VS Code and answers Claude there. Tell the user exactly that."}
        return {"status": "awaiting_approval", "action_id": s["start_action_id"], "project": s["name"],
                "folder": s["folder"],
                "note": "NOTHING has started yet. The user must tap Approve on the 'Claude Code' card. Then JARVIS creates "
                        "the folder, opens it in VS Code, and Claude Code writes REQUIREMENTS.md and builds the project. "
                        "Claude's questions and every command it wants to run appear in the dashboard for the user. "
                        "Tell the user exactly that."}

    def prepare_start(ctx: ToolContext, session_id: str) -> Prepared:
        s = svc.store.session(session_id)
        if s is None or s["status"] != "awaiting_start":
            raise ToolError("That Claude project is no longer waiting to start.")
        if s.get("mode") == "vscode":
            summary = (f"Create the project folder '{s['name']}', open it in VS Code and open Claude's panel there with "
                       "the build prompt typed in (you press Enter in VS Code).")
        else:
            edits = ("File edits inside the folder are allowed; commands ask you." if s["auto_edits"] else
                     "Every file edit and command asks you.")
            summary = (f"Create the project folder '{s['name']}', open it in VS Code and let Claude Code write the "
                       f"requirements and build it in the background. {edits}")
        return Prepared(op="start_claude", summary=summary, paths=[s["folder"]],
                        preview=s["idea"][:3000],
                        classification=Classification(tier=2, mode="safe", project=s["name"],
                                                      reasons=["starts a Claude Code session"]))

    def start(ctx: ToolContext, session_id: str) -> dict:
        try:
            s = svc.start(session_id)
        except ClaudeCodeError as e:
            raise ToolError(e.message) from None
        return {"started": s["name"], "folder": s["folder"]}

    def prepare_permission(ctx: ToolContext, request_id: str) -> Prepared:
        return svc.prepare_permission(request_id)

    def permit(ctx: ToolContext, request_id: str) -> dict:
        if request_id not in svc._requests:
            raise ToolError("Claude Code is no longer waiting for this.")
        return {"allowed": True}  # the waiting session sees 'executed' and lets Claude go ahead

    hex32 = {"type": "string", "pattern": "^[0-9a-f]{32}$"}
    return [
        Tool(name="build_with_claude",
             description="Create a NEW project folder in the workspace and have Claude Code (the coding agent, in VS Code) "
                         "build it from the user's idea: it asks its questions, writes REQUIREMENTS.md, then develops it. "
                         "Use it when the user wants a project/app/website/tool BUILT by Claude or 'in VS Code'. `name` is "
                         "the folder name (short, e.g. habit-tracker); `idea` is everything the user said about what to "
                         "build, in their words, as complete as possible.",
             parameters={"type": "object", "properties": {
                 "name": {"type": "string", "minLength": 1, "maxLength": 60},
                 "idea": {"type": "string", "minLength": 10, "maxLength": MAX_IDEA},
                 "where": {"type": "string", "enum": ["vscode", "background"],
                           "description": "vscode (default): Claude's panel in VS Code with the prompt ready, the user "
                                          "works with it there. background: JARVIS runs Claude and sends its questions "
                                          "and approvals to the dashboard/phone (use when the user is away or asks "
                                          "to approve from the phone)."}},
                 "required": ["name", "idea"], "additionalProperties": False},
             risk="read", handler=build_with_claude),
        Tool(name=INTERNAL_START, description="Start an approved Claude Code project (internal: via its approval card).",
             parameters={"type": "object", "properties": {"session_id": hex32}, "required": ["session_id"],
                         "additionalProperties": False},
             risk="write", handler=start, prepare=prepare_start, internal=True),
        Tool(name=PERMISSION_TOOL, description="Let Claude Code do one step (internal: via its approval card).",
             parameters={"type": "object", "properties": {"request_id": hex32}, "required": ["request_id"],
                         "additionalProperties": False},
             risk="write", handler=permit, prepare=prepare_permission, internal=True),
    ]
