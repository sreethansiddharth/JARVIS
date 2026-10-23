"""Task Crew: run several personal tasks at once, one agent per task, on this PC (or via the laptop link in cloud mode).

You give a list. From chat it becomes ONE approval card ("Run 3 tasks in parallel"), unless you switched on
"start lists without asking"; from the Crew page, pressing Start is the approval. Each task then gets its own agent
with JARVIS's normal tools. Read tools run at once. Every change is proposed as a normal approval card tagged with
the task, and the agent WAITS for your decision before it continues, so it can finish multi-step jobs. Optionally a
list may auto-approve only the narrowest kind of step (Tier 1: creating a new file/folder in the workspace). When
every task has finished, JARVIS posts a summary in chat.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from ..core.agent import MAX_RESULT_CHARS, Agent, draft_links, loggable_args, strip_model_draft_links
from ..core.db import connect
from ..core.llm import LLMError
from ..tools.registry import Prepared, Tool, ToolContext, ToolError
from .store import TERMINAL, CrewStore

MAX_TASKS = 10
MAX_TITLE = 1000
MAX_MODEL_CALLS = 20  # per task
MAX_TOOL_CALLS = 25  # per task
RATE_LIMIT_WAITS = (5, 15, 30, 60, 60)
AUTOSTART_KEY = "crew_autostart"
AUTO_SAFE_KEY = "crew_auto_safe"
TOOL_NAMES = {"run_tasks"}
INTERNAL_START = "start_task_batch"
NOT_FOR_TASK_AGENTS = {"run_tasks"}
DRAFT_LINK = re.compile(r"\[Open in [^\]\n]+\]\([^)\s]+\)")  # the code-built draft buttons (core.agent.draft_links)
LIST_MARKER = re.compile(r"^(?:[-*•]|\d{1,2}[.)]|\[\s?\])\s+")  # "- ", "1. ", "2) ", "[ ] " (not "3 emails")

TASK_RULES = """

TASK MODE (this overrides anything above that conflicts):
- You are one of several JARVIS task agents working at the same time. You have ONE task, given below. Do only that
  task, completely, using your tools. There is no live chat: do not ask the user questions. If something essential is
  missing, do what you safely can and say what is missing in your final report.
- When you call a tool that changes things, the user decides on an approval card and you receive the OUTCOME in the
  tool result ("decision": executed / rejected / expired / failed). Continue from there. Never retry a rejected action.
- Git steps and other dependent changes: one at a time, waiting for each outcome.
- Finish with a short plain report (no tool call): what you did, what was approved or rejected, and anything left."""


class CrewError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message, self.status = message, status


def clean_titles(tasks: Any) -> list[str]:
    if not isinstance(tasks, list):
        raise CrewError("Give the tasks as a list.")
    out = []
    for t in tasks:
        t = LIST_MARKER.sub("", " ".join(str(t).split())).strip() if t is not None else ""
        if t:
            out.append(t[:MAX_TITLE])
    if not out:
        raise CrewError("The list has no tasks.")
    if len(out) > MAX_TASKS:
        raise CrewError(f"At most {MAX_TASKS} tasks at a time.")
    if any(len(t) < 3 for t in out):
        raise CrewError("Each task needs a few words describing it.")
    return out


class TaskCancelled(Exception):
    pass


class Crew:
    def __init__(self, store: CrewStore, llm, registry, ctx: ToolContext, approvals, logger, hub=None, db_path=None,
                 parallel: int = 2, poll: float = 1.0, sleep: Callable[[float], None] = time.sleep) -> None:
        self.store, self.llm, self.registry, self.ctx = store, llm, registry, ctx
        self.approvals, self.logger, self.hub = approvals, logger, hub
        self.db_path = db_path or store.db_path
        self.poll, self.sleep = poll, sleep
        self._model_slots = threading.Semaphore(max(1, parallel))  # free model tiers allow only a few calls at once
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()

    # ================================================================ settings
    def settings(self) -> dict:
        return {"autostart": self.store.get_setting(AUTOSTART_KEY) == "1",
                "auto_safe": self.store.get_setting(AUTO_SAFE_KEY) == "1",
                "max_tasks": MAX_TASKS, "llm_configured": self.llm is not None}

    def set_settings(self, autostart: bool | None = None, auto_safe: bool | None = None) -> dict:
        if autostart is not None:
            self.store.set_setting(AUTOSTART_KEY, "1" if autostart else "0")
        if auto_safe is not None:
            self.store.set_setting(AUTO_SAFE_KEY, "1" if auto_safe else "0")
        self.logger.log("crew_settings", "Task Crew settings changed", **self.settings())
        return self.settings()

    # ================================================================ lists
    def _need_llm(self) -> None:
        if self.llm is None:
            raise CrewError("Task Crew needs an AI model: set the model keys in .env.", 503)

    def get(self, bid: str) -> dict:
        b = self.store.batch(bid)
        if b is None:
            raise CrewError("No such task list.", 404)
        if b["status"] == "awaiting_start" and b["start_action_id"] and self.approvals:
            try:
                st = self.approvals.get(b["start_action_id"])["status"]
            except Exception:  # noqa: BLE001
                st = None
            if st in ("rejected", "expired", "failed"):  # the start card was turned down: the list never runs
                self._cancel_batch_rows(bid, f"The start card was {st}.")
                b = self.store.batch(bid)
        return b  # type: ignore[return-value]

    def list(self) -> list[dict]:
        return [self.get(b["id"]) for b in self.store.batches()]

    def create(self, tasks: Any, source: str = "dashboard", auto_safe: bool | None = None, start: bool = False) -> dict:
        """source='dashboard' + start=True: the user's own Start tap. From chat the list waits for its approval card
        unless 'start lists without asking' is on."""
        self._need_llm()
        titles = clean_titles(tasks)
        auto = self.settings()["auto_safe"] if auto_safe is None else bool(auto_safe)
        b = self.store.create(titles, source, auto)
        self.logger.log("crew_list_created", f"Task Crew: list of {len(titles)} task(s) from {source}", batch_id=b["id"],
                        tasks=len(titles), auto_safe=auto)
        if start or (source == "chat" and self.settings()["autostart"]):
            return self.start(b["id"])
        if source == "chat":
            res = self.approvals.propose(INTERNAL_START, {"batch_id": b["id"]})
            if not res.get("ok"):
                self._cancel_batch_rows(b["id"], res.get("error", "Could not create the start card."))
                raise CrewError(res.get("error", "Could not create the start card."), 500)
            self.store.update_batch(b["id"], start_action_id=res["action_id"])
        return self.get(b["id"])

    def start(self, bid: str) -> dict:
        self._need_llm()
        if not self.store.update_batch(bid, status="running", only_status=("awaiting_start",)):
            b = self.get(bid)
            raise CrewError(f"This list is already {b['status'].replace('_', ' ')}.", 409)
        b = self.get(bid)
        if b["start_action_id"] and self.approvals:  # started from the Crew page while its card was still open
            try:
                if self.approvals.get(b["start_action_id"])["status"] == "pending":
                    self.approvals.reject(b["start_action_id"])
            except Exception:  # noqa: BLE001
                pass
        self.logger.log("crew_list_started", f"Task Crew: {len(b['tasks'])} agent(s) started", batch_id=bid)
        for t in b["tasks"]:
            self._spawn(t["id"])
        return self.get(bid)

    def _spawn(self, tid: str) -> None:
        th = threading.Thread(target=self._run_task, args=(tid,), daemon=True, name=f"crew-{tid[:6]}")
        with self._lock:
            self._threads[tid] = th
        th.start()

    def _cancel_batch_rows(self, bid: str, why: str) -> None:
        for t in self.store.tasks(bid):
            if t["status"] not in TERMINAL:
                self.store.update_task(t["id"], status="cancelled", error=why, finished_at=_now())
        self.store.update_batch(bid, status="cancelled", finished_at=_now(), only_status=("awaiting_start", "running"))

    def cancel(self, bid: str) -> dict:
        b = self.get(bid)
        if b["status"] in ("done", "cancelled"):
            raise CrewError(f"This list is already {b['status']}.", 409)
        if b["start_action_id"] and b["status"] == "awaiting_start":
            try:
                self.approvals.reject(b["start_action_id"])
            except Exception:  # noqa: BLE001 - already decided
                pass
        for t in b["tasks"]:
            if t["status"] not in TERMINAL:
                self._stop_task(t["id"], "Cancelled by you.")
        self.store.update_batch(bid, status="cancelled", finished_at=_now(), only_status=("awaiting_start", "running"))
        self.logger.log("crew_list_cancelled", "Task Crew: list cancelled", batch_id=bid)
        return self.get(bid)

    def _stop_task(self, tid: str, why: str) -> None:
        self.store.update_task(tid, status="cancelled", error=why, finished_at=_now(),
                               only_status=("queued", "running", "waiting"))
        if self.approvals:
            self.approvals.cancel_project_actions(f"task:{tid}")

    def cancel_task(self, tid: str) -> dict:
        t = self.store.task(tid)
        if t is None:
            raise CrewError("No such task.", 404)
        if t["status"] in TERMINAL:
            raise CrewError(f"This task is already {t['status']}.", 409)
        self._stop_task(tid, "Cancelled by you.")
        self.logger.log("crew_task_cancelled", f"Task cancelled: {t['title'][:80]}", task_id=tid)
        self._maybe_finish(t["batch_id"])
        return self.get(t["batch_id"])

    def retry_task(self, tid: str) -> dict:
        self._need_llm()
        t = self.store.task(tid)
        if t is None:
            raise CrewError("No such task.", 404)
        if t["status"] not in ("failed", "cancelled", "interrupted"):
            raise CrewError("Only a failed, cancelled or interrupted task can be retried.", 409)
        b = self.get(t["batch_id"])
        if b["status"] == "awaiting_start":
            raise CrewError("Start the list first.", 409)
        self.store.update_task(tid, status="queued", error=None, result=None, trace=[], model_calls=0, tool_calls=0,
                               started_at=None, finished_at=None)
        self.store.update_batch(b["id"], status="running", summary=None, finished_at=None)
        self.logger.log("crew_task_retried", f"Task retried: {t['title'][:80]}", task_id=tid)
        self._spawn(tid)
        return self.get(b["id"])

    def recover(self) -> int:
        """At startup: a task that was mid-way is marked interrupted (its open cards are withdrawn); queued ones start."""
        n = 0
        for t in self.store.unfinished_tasks():
            if t["status"] == "queued" and self.llm is not None:
                self._spawn(t["id"])
                n += 1
            else:
                self.store.update_task(t["id"], status="interrupted", error="Interrupted by a restart. Retry it.",
                                       finished_at=_now())
                if self.approvals:
                    self.approvals.cancel_project_actions(f"task:{t['id']}")
                self._maybe_finish(t["batch_id"])
        if n:
            self.logger.log("crew_recovered", f"Task Crew resumed {n} queued task(s) after a restart", tasks=n)
        return n

    def wait_idle(self, timeout: float = 30) -> bool:
        """Tests: wait until every task thread has ended."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                alive = [t for t in self._threads.values() if t.is_alive()]
            if not alive:
                return True
            alive[0].join(0.05)
        return False

    # ================================================================ one task = one agent
    def _system(self) -> str:
        base = Agent(self.llm, self.registry, self.ctx, self.db_path, self.approvals)._system_prompt()
        return base + TASK_RULES

    def _tools(self) -> list[dict]:
        return [{"name": t.name, "description": t.description, "parameters": t.parameters}
                for t in self.registry.all() if not t.internal and t.name not in NOT_FOR_TASK_AGENTS]

    def _check(self, tid: str) -> dict:
        t = self.store.task(tid)
        if t is None or t["status"] == "cancelled":
            raise TaskCancelled()
        return t

    def _generate(self, tid: str, messages, tools, system):
        for attempt in range(len(RATE_LIMIT_WAITS) + 1):
            self._check(tid)
            try:
                with self._model_slots:
                    return self.llm.generate(messages, tools, system)
            except LLMError as e:
                if not e.retryable or attempt == len(RATE_LIMIT_WAITS):
                    raise
                wait = max(RATE_LIMIT_WAITS[attempt], e.retry_after or 0)
                if wait > 120:
                    raise
                self.logger.log("llm_rate_limited", f"Task agent waiting {wait:.0f}s for the model", task_id=tid)
                self.sleep(wait)
        raise AssertionError("unreachable")

    def _wait_decision(self, tid: str, action_id: str) -> dict:
        self.store.update_task(tid, status="waiting", only_status=("running",))
        try:
            while True:
                rec = self.approvals.get(action_id)
                if rec["status"] in ("executed", "failed", "rejected", "expired"):
                    return rec
                self._check(tid)
                self.sleep(self.poll)
        finally:
            self.store.update_task(tid, status="running", only_status=("waiting",))

    def _act(self, tid: str, auto_safe: bool, name: str, args: Any) -> dict:
        tool = self.registry.get(name)
        if tool is None or tool.internal or name in NOT_FOR_TASK_AGENTS:
            return {"ok": False, "error": f"Unknown tool '{name}'."}
        if tool.risk == "read":
            return self.registry.execute(name, args, self.ctx)
        res = self.approvals.propose(name, args, project_id=f"task:{tid}", agent_id=tid, auto_safe=auto_safe)
        if not res.get("ok") or res.get("status") != "awaiting_approval":
            return res  # refused, auto-approved (already ran), or queued for the laptop
        rec = self._wait_decision(tid, res["action_id"])
        out = {"ok": rec["status"] == "executed", "decision": rec["status"], "summary": rec["summary"],
               "action_id": rec["id"]}
        if rec.get("result"):
            out["result"] = rec["result"]
        if rec["status"] == "rejected":
            out["note"] = "The user REJECTED this. Nothing changed. Do not propose it again."
        return out

    def _run_task(self, tid: str) -> None:
        try:
            t = self._check(tid)
            b = self.store.batch(t["batch_id"])
            if not self.store.update_task(tid, status="running", started_at=_now(), only_status=("queued",)):
                return
            self._converse(tid, t["title"], bool(b and b["auto_safe"]))
        except TaskCancelled:
            pass
        except LLMError as e:
            self._fail(tid, str(e))
        except Exception as e:  # noqa: BLE001 - a task failure must never take JARVIS down
            self.logger.log("crew_task_error", "Task agent failed unexpectedly", task_id=tid, error=type(e).__name__)
            self._fail(tid, f"Unexpected error ({type(e).__name__}).")
        finally:
            t = self.store.task(tid)
            if t:
                self._maybe_finish(t["batch_id"])

    def _fail(self, tid: str, error: str) -> None:
        self.store.update_task(tid, status="failed", error=error[:1000], finished_at=_now(),
                               only_status=("running", "waiting", "queued"))
        if self.approvals:
            self.approvals.cancel_project_actions(f"task:{tid}")
        self.logger.log("crew_task_failed", f"Task failed: {error[:200]}", task_id=tid)

    def _converse(self, tid: str, title: str, auto_safe: bool) -> None:
        system, tools = self._system(), self._tools()
        messages: list[dict] = [{"role": "user", "text": f"Your task: {title}"}]
        trace: list[dict] = []
        drafts: list[dict] = []
        model_calls = tool_calls = 0
        while True:
            if model_calls >= MAX_MODEL_CALLS:
                raise LLMError(f"Stopped after {MAX_MODEL_CALLS} model calls without finishing.", 500, retryable=False)
            resp = self._generate(tid, messages, tools, system)
            model_calls += 1
            self.store.update_task(tid, model_calls=model_calls)
            if not resp.calls:
                result = resp.text.strip() or "(The agent finished without a report.)"
                if drafts:  # same as chat: draft buttons are built by code, never typed by the model
                    result = (strip_model_draft_links(result) + "\n\n" + draft_links(drafts)).strip()
                self._check(tid)
                self.store.update_task(tid, status="done", result=result[:8000], trace=trace, finished_at=_now(),
                                       only_status=("running",))
                self.logger.log("crew_task_done", f"Task done: {title[:80]}", task_id=tid, model_calls=model_calls,
                                tool_calls=tool_calls)
                return
            messages.append({"role": "model", "text": resp.text, "calls": resp.calls, "raw": resp.raw})
            for call in resp.calls:
                self._check(tid)
                tool_calls += 1
                if tool_calls > MAX_TOOL_CALLS:
                    raise LLMError(f"Stopped: the task needed more than {MAX_TOOL_CALLS} tool calls.", 500, retryable=False)
                self.logger.log("tool_call", f"Task tool call: {call.name}", tool=call.name, task_id=tid,
                                args=loggable_args(call.args))
                result = self._act(tid, auto_safe, call.name, call.args)
                trace.append({"tool": call.name, "args": loggable_args(call.args), "ok": bool(result.get("ok")),
                              "decision": result.get("decision") or result.get("status"), "error": result.get("error"),
                              "auto_approved": bool(result.get("auto_approved")), "ts": _now()})
                self.store.update_task(tid, tool_calls=tool_calls, trace=trace)
                if result.get("draft"):
                    drafts.append(result)
                if len(json.dumps(result, default=str)) > MAX_RESULT_CHARS:
                    result = {"ok": False, "error": "Result too large to return; request less data."}
                messages.append({"role": "tool", "name": call.name, "result": json.loads(json.dumps(result, default=str))})

    # ================================================================ the summary in chat
    def _maybe_finish(self, bid: str) -> None:
        tasks = self.store.tasks(bid)
        if not tasks or any(t["status"] not in TERMINAL for t in tasks):
            return
        if not self.store.update_batch(bid, status="done", finished_at=_now(), only_status=("running",)):
            return
        lines = [f"**Task Crew finished ({sum(t['status'] == 'done' for t in tasks)}/{len(tasks)} done)**", ""]
        for i, t in enumerate(tasks, 1):
            text = t["result"] or t["error"] or ""
            links = DRAFT_LINK.findall(text)  # kept whole, so a draft's button still works from the summary
            body = " ".join(DRAFT_LINK.sub("", text).split())
            lines.append(f"{i}. **{t['title'][:120]}** - {t['status']}" + (f": {body[:400]}" if body else ""))
            lines += [f"   {link}" for link in links]
        summary = "\n".join(lines)
        self.store.update_batch(bid, summary=summary)
        self.logger.log("crew_list_finished", f"Task Crew: list finished ({len(tasks)} task(s))", batch_id=bid)
        self._post_chat(summary)

    def _post_chat(self, text: str) -> None:
        try:
            with connect(self.db_path) as conn:
                conn.execute("INSERT INTO chat_messages (created_at, role, content) VALUES (?,?,?)", (_now(), "assistant", text))
            if self.hub:
                self.hub.publish({"type": "chat", "role": "assistant", "id": uuid.uuid4().hex, "content": text, "origin": "crew"})
        except Exception as e:  # noqa: BLE001 - a summary must never break a task
            self.logger.log("crew_summary_error", "Could not post the Task Crew summary", error=type(e).__name__)


# ================================================================ tools
def make_tools(crew: Crew) -> list[Tool]:
    def run_tasks(ctx: ToolContext, tasks: list) -> dict:
        try:
            b = crew.create(tasks, source="chat")
        except CrewError as e:
            raise ToolError(e.message) from None
        titles = [t["title"] for t in b["tasks"]]
        if b["status"] == "running":
            return {"status": "started", "batch_id": b["id"], "tasks": titles,
                    "note": "Started: one agent per task, working now. Changes they want still need the user's approval; "
                            "a summary arrives in chat when all are finished. Tell the user that."}
        return {"status": "awaiting_approval", "action_id": b["start_action_id"], "batch_id": b["id"], "tasks": titles,
                "note": "NOTHING is running yet. The user must tap Approve on the 'Run N tasks' card. Then one agent per "
                        "task starts, each change still needs approval, and a summary arrives in chat at the end."}

    def prepare_start(ctx: ToolContext, batch_id: str) -> Prepared:
        b = crew.store.batch(batch_id)
        if b is None or b["status"] != "awaiting_start":
            raise ToolError("That task list is no longer waiting to start.")
        items = "\n".join(f"{i}. {t['title']}" for i, t in enumerate(b["tasks"], 1))
        safe = " Small safe steps (new files/folders) will be auto-approved." if b["auto_safe"] else ""
        return Prepared(op="start_tasks", summary=f"Run {len(b['tasks'])} task(s) in parallel, one agent each.{safe}",
                        paths=[], preview=items)

    def start(ctx: ToolContext, batch_id: str) -> dict:
        try:
            b = crew.start(batch_id)
        except CrewError as e:
            raise ToolError(e.message) from None
        return {"started": len(b["tasks"])}

    return [
        Tool(name="run_tasks",
             description="Start a Task Crew: several SEPARATE tasks done at the same time, one JARVIS agent each, with "
                         "the same tools you have. Use it when the user lists multiple things to do (or asks for them "
                         "in parallel). Each item must be a complete, self-contained instruction (who/what/where).",
             parameters={"type": "object", "properties": {"tasks": {
                 "type": "array", "minItems": 1, "maxItems": MAX_TASKS,
                 "items": {"type": "string", "minLength": 3, "maxLength": MAX_TITLE}}},
                 "required": ["tasks"], "additionalProperties": False},
             risk="read", handler=run_tasks),
        Tool(name=INTERNAL_START, description="Start an approved Task Crew list (internal: via its approval card).",
             parameters={"type": "object", "properties": {"batch_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"}},
                         "required": ["batch_id"], "additionalProperties": False},
             risk="write", handler=start, prepare=prepare_start, internal=True),
    ]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
