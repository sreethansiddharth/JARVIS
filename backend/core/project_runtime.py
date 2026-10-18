"""Shared runtime for the Project Builder's agents (v1.4): pause / resume / cancel, the model-call budget, and waiting
for approvals. Everything an agent needs from the outside world is in `Runtime`, so tests can swap the pieces."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .projects import ProjectStore

TERMINAL_ACTION = ("executed", "failed", "rejected", "expired")


class BuildCancelled(Exception):
    """The user cancelled the project."""


class AgentFailed(Exception):
    """A sub-agent could not finish. The message is shown to the user."""


@dataclass
class Runtime:
    store: ProjectStore
    approvals: Any  # ApprovalService
    ctx: Any  # ToolContext (workspace + logger)
    logger: Any  # ActivityLogger
    settings: Any
    llms: dict[str, Any]  # "planner" | "builder" | "integration" -> LLMClient
    data_dir: Path  # where screenshots live (data/projects/<id>/...)
    check_runner: Callable | None = None  # tests: fake check execution
    screenshot_fn: Callable | None = None  # tests: fake screenshots
    poll: float = 0.2
    sleep: Callable[[float], None] = field(default=time.sleep)

    @property
    def workspace(self) -> Path:
        return Path(self.ctx.workspace).resolve()


class Controller:
    """Per-project control point. Agents call checkpoint() between steps; it blocks while paused or out of budget and
    raises BuildCancelled once the project is cancelled."""

    def __init__(self, rt: Runtime, project_id: str) -> None:
        self.rt = rt
        self.pid = project_id
        self._waiting: str | None = None

    def project(self) -> dict:
        p = self.rt.store.get(self.pid)
        if p is None:
            raise BuildCancelled()
        return p

    def log(self, agent_id: str | None, message: str, level: str = "info") -> None:
        self.rt.store.log(self.pid, agent_id, message, level)

    def _set_waiting(self, value: str | None) -> None:
        if value != self._waiting:
            self._waiting = value
            self.rt.store.update(self.pid, waiting=value)

    def checkpoint(self) -> None:
        while True:
            p = self.project()
            if p["status"] == "cancelled":
                raise BuildCancelled()
            if p["paused"]:
                self._set_waiting("paused")
                self.rt.sleep(self.rt.poll)
                continue
            if p["waiting"] == "budget":
                self.rt.sleep(self.rt.poll)  # cleared by 'continue' (more calls added) or by cancelling
                continue
            if self._waiting in ("paused", "budget"):
                self._set_waiting(None)
            return

    def charge_call(self, agent_id: str | None = None) -> None:
        """Count one model call against the project budget; when the budget is used up, wait for the user to continue."""
        self.checkpoint()
        p = self.project()
        if p["calls_used"] >= p["call_budget"]:
            self.rt.store.update(self.pid, waiting="budget")
            self._waiting = "budget"
            self.log(agent_id, f"Call budget of {p['call_budget']} used up. Paused - continue in the dashboard to add more calls.",
                     "warning")
            self.rt.logger.log("project_budget", f"{p['name']}: call budget used up; paused", project_id=self.pid,
                               budget=p["call_budget"])
            while True:
                self.rt.sleep(self.rt.poll)
                p = self.project()
                if p["status"] == "cancelled":
                    raise BuildCancelled()
                if p["waiting"] != "budget" and p["calls_used"] < p["call_budget"]:
                    break
            self._waiting = None
            self.checkpoint()
        self.rt.store.add_calls(self.pid, 1)

    def wait_actions(self, action_ids: list[str], agent_id: str | None = None) -> dict[str, dict]:
        """Block until every action is decided (executed / failed / rejected / expired). Cancel-aware."""
        done: dict[str, dict] = {}
        remaining = list(action_ids)
        try:
            while remaining:
                for aid in list(remaining):
                    rec = self.rt.approvals.get(aid)
                    if rec["status"] in TERMINAL_ACTION:
                        done[aid] = rec
                        remaining.remove(aid)
                if not remaining:
                    break
                if self.project()["status"] == "cancelled":
                    raise BuildCancelled()
                self._set_waiting("approval")
                self.rt.sleep(self.rt.poll)
        finally:
            if self._waiting == "approval":
                self._set_waiting(None)
        return done
