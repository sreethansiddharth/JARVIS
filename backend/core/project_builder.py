"""Project Builder manager (v1.4): planning, the single plan approval, running the sub-agents, and the controls
(pause / resume / cancel / budget / auto-approval).

Nothing is written to disk before the user approves the plan. Agents run one at a time, in dependency order, in
background threads; every file, commit and merge they make goes through the approval gate."""
from __future__ import annotations

import json
import threading
from pathlib import Path

from ..agents.integration_agent import IntegrationAgent
from ..agents.version_agent import VersionAgent
from ..tools.git_tools import identity_config, run_git
from ..tools.projects import _project_root
from ..tools.registry import ToolError
from .llm import LLMError
from .planner import PlanError, Planner, check_project_name, validate_plan
from .project_runtime import AgentFailed, BuildCancelled, Controller, Runtime
from .projects import SPEEDS

GITIGNORE = "__pycache__/\n*.pyc\n.pytest_cache/\n.venv/\nnode_modules/\ndist/\n.env\n*.log\n"
MIN_BUDGET, MAX_BUDGET = 10, 5000


class RetryingLLM:
    """Wraps a model client: waits and retries on rate-limit / overload errors (429, 503) instead of failing the plan."""

    def __init__(self, llm, sleep, delays=(5, 15, 30, 60)) -> None:
        self.llm, self.sleep, self.delays = llm, sleep, delays

    def generate(self, messages, tools, system):
        for i in range(len(self.delays) + 1):
            try:
                return self.llm.generate(messages, tools, system)
            except LLMError as e:
                if e.status not in (429, 503) or i == len(self.delays):
                    raise
                self.sleep(self.delays[i])


class BuilderError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message, self.status = message, status


class ProjectBuilder:
    def __init__(self, rt: Runtime) -> None:
        self.rt = rt
        self.store = rt.store
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()

    # ---------------- helpers ----------------
    def _get(self, pid: str) -> dict:
        p = self.store.get(pid)
        if not p:
            raise BuilderError("No such project.", 404)
        return p

    def _alive(self, pid: str) -> bool:
        t = self._threads.get(pid)
        return bool(t and t.is_alive())

    def _spawn(self, pid: str, target, *args) -> None:
        with self._lock:
            if self._alive(pid):
                return
            t = threading.Thread(target=target, args=(pid, *args), name=f"project-{pid[:8]}", daemon=True)
            self._threads[pid] = t
            t.start()

    def join(self, pid: str, timeout: float = 30) -> None:  # tests
        t = self._threads.get(pid)
        if t:
            t.join(timeout)

    def _fail(self, pid: str, message: str) -> None:
        if not self.store.update(pid, unless_status=("cancelled",), status="failed", error=message[:1000], waiting=None):
            self._mark_cancelled(pid)  # the user cancelled; the failure is just the fallout of that
            return
        self.store.log(pid, None, f"Build stopped: {message}", "error")
        self.rt.logger.log("project_failed", f"{self._get(pid)['name']}: {message[:200]}", project_id=pid)

    # ---------------- creating + planning ----------------
    def create(self, description: str, name: str | None = None, speed: str = "standard", call_budget: int | None = None) -> dict:
        desc = (description or "").strip()
        if len(desc) < 10:
            raise BuilderError("Describe the project in a little more detail.")
        if len(desc) > 4000:
            raise BuilderError("The description is too long (4000 characters max).")
        if speed not in SPEEDS:
            raise BuilderError("Speed must be 'careful' or 'standard'.")
        budget = call_budget if call_budget is not None else self.rt.settings.jarvis_project_call_budget
        if not isinstance(budget, int) or isinstance(budget, bool) or not MIN_BUDGET <= budget <= MAX_BUDGET:
            raise BuilderError(f"The call budget must be between {MIN_BUDGET} and {MAX_BUDGET}.")
        hint = None
        if name:
            try:
                hint = check_project_name(name)
                _project_root(self.rt.ctx, hint)
            except (PlanError, ToolError) as e:
                raise BuilderError(str(e)) from None
        p = self.store.create(hint or "(planning)", desc, speed, budget)
        self.rt.logger.log("project_created", f"Project requested: {desc[:80]}", project_id=p["id"])
        self._spawn(p["id"], self._plan_thread, hint)
        return p

    def _plan_thread(self, pid: str, hint: str | None) -> None:
        p = self._get(pid)
        try:
            planner = Planner(RetryingLLM(self.rt.llms["planner"], self.rt.sleep), charge=lambda: self.store.add_calls(pid, 1))
            plan = planner.make_plan(p["description"], hint)
            _project_root(self.rt.ctx, plan["name"])  # the folder must be free
        except PlanError as e:
            return self._fail(pid, "; ".join(e.errors))
        except ToolError as e:
            return self._fail(pid, str(e))
        except Exception as e:  # noqa: BLE001 - model/network errors
            return self._fail(pid, f"Planning failed ({type(e).__name__}: {str(e)[:200]})")
        if not self.store.update(pid, unless_status=("cancelled",), name=plan["name"], plan=plan, status="plan_review"):
            return
        self.store.log(pid, None, f"Plan ready: {len(plan['versions'])} version(s). Review and approve it to start.")
        self.rt.logger.log("project_plan_ready", f"{plan['name']}: plan ready for review", project_id=pid)

    def update_plan(self, pid: str, raw: dict) -> dict:
        p = self._get(pid)
        if p["status"] != "plan_review":
            raise BuilderError("The plan can only be edited while it is waiting for your review.", 409)
        try:
            plan = validate_plan(raw)
            _project_root(self.rt.ctx, plan["name"])
        except PlanError as e:
            raise BuilderError("; ".join(e.errors)) from None
        except ToolError as e:
            raise BuilderError(str(e)) from None
        self.store.update(pid, name=plan["name"], plan=plan)
        self.rt.logger.log("project_plan_edited", f"{plan['name']}: plan edited", project_id=pid)
        return self._get(pid)

    # ---------------- the plan approval (the one batch approval) ----------------
    def approve_plan(self, pid: str) -> dict:
        p = self._get(pid)
        if p["status"] != "plan_review" or not p["plan"]:
            raise BuilderError("There is no plan waiting for approval.", 409)
        try:
            plan = validate_plan(p["plan"])  # re-validate what is stored, never trust it
        except PlanError as e:
            raise BuilderError("The stored plan is invalid: " + "; ".join(e.errors)) from None
        try:
            root = _project_root(self.rt.ctx, plan["name"])
        except ToolError as e:
            raise BuilderError(str(e)) from None
        if root.exists():
            raise BuilderError(f"'{root.name}' already exists in the workspace.")
        folders = [v["folder"] for v in plan["versions"]]
        self.rt.logger.log("project_plan_approved", f"Plan approved: create {root} with PLAN.json, .gitignore, git repo "
                           f"and {len(folders)} version folder(s) to be filled", project_id=pid, paths=[str(root)])
        try:
            root.mkdir(parents=False, exist_ok=False)
            (root / "PLAN.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
            (root / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
            ws = self.rt.workspace
            run_git(ws, root, ["init", "-b", "main"])
            run_git(ws, root, ["add", "--", "PLAN.json", ".gitignore"])
            run_git(ws, root, ["commit", "-m", f"Start {plan['name']}", "--no-verify", "--cleanup=strip"],
                    extra_config=identity_config(ws, root))
        except Exception as e:  # noqa: BLE001
            import shutil
            shutil.rmtree(root, ignore_errors=True)
            raise BuilderError(f"Could not set up the project ({type(e).__name__}); nothing was left behind.") from None
        for i, v in enumerate(plan["versions"]):
            self.store.add_agent(pid, "version", v["name"], i, v["id"])
        self.store.add_agent(pid, "integration", "Integration", len(plan["versions"]))
        self.store.update(pid, root=str(root), status="building", plan=plan, error=None)
        self.store.log(pid, None, f"Plan approved. Project folder created at {root}.")
        self._spawn(pid, self._build_thread)
        return self._get(pid)

    # ---------------- building ----------------
    def _build_thread(self, pid: str) -> None:
        ctl = Controller(self.rt, pid)
        try:
            self._build(pid, ctl)
        except BuildCancelled:
            self._mark_cancelled(pid)
        except AgentFailed as e:
            self._fail(pid, str(e))
        except Exception as e:  # noqa: BLE001
            self._fail(pid, f"Unexpected error ({type(e).__name__}).")

    def _build(self, pid: str, ctl: Controller) -> None:
        p = self._get(pid)
        plan = p["plan"]
        agents = self.store.agents(pid)
        for a in agents:
            if a["kind"] != "version" or a["status"] == "done":
                continue
            ctl.checkpoint()
            self.store.update_agent(a["id"], status="planned", error=None, fix_attempts=0)
            agent = VersionAgent(self.rt, ctl, self._get(pid), self.store.get_agent(a["id"]), plan)
            self._run_agent(pid, agent)
        integ = next(a for a in agents if a["kind"] == "integration")
        if integ["status"] != "done":
            if not self.store.update(pid, unless_status=("cancelled",), status="integrating"):
                raise BuildCancelled()
            self.store.update_agent(integ["id"], status="planned", error=None, fix_attempts=0)
            agent = IntegrationAgent(self.rt, ctl, self._get(pid), self.store.get_agent(integ["id"]), plan)
            self._run_agent(pid, agent)
        if not self.store.update(pid, unless_status=("cancelled",), status="done", waiting=None):
            raise BuildCancelled()
        self.store.log(pid, None, "Project complete.")
        self.rt.logger.log("project_done", f"{p['name']}: build complete", project_id=pid)

    def _run_agent(self, pid: str, agent) -> None:
        try:
            agent.run()
        except BuildCancelled:
            self.store.set_agent_status(agent.aid, "cancelled")
            raise
        except AgentFailed as e:
            agent.set_status("failed", str(e)[:500])
            agent.log(f"FAILED: {e}", "error")
            raise
        except Exception as e:  # noqa: BLE001
            agent.set_status("failed", f"Unexpected error ({type(e).__name__}).")
            agent.log(f"FAILED: unexpected error ({type(e).__name__})", "error")
            raise

    def _mark_cancelled(self, pid: str) -> None:
        for a in self.store.agents(pid):
            if a["status"] not in ("done", "failed", "cancelled"):
                self.store.set_agent_status(a["id"], "cancelled")

    # ---------------- controls ----------------
    def pause(self, pid: str) -> dict:
        p = self._get(pid)
        if p["status"] not in ("building", "integrating", "planning"):
            raise BuilderError("This project is not running.", 409)
        self.store.update(pid, paused=True)
        self.store.log(pid, None, "Paused by you.")
        self.rt.logger.log("project_paused", f"{p['name']}: paused", project_id=pid)
        return self._get(pid)

    def resume(self, pid: str) -> dict:
        p = self._get(pid)
        if p["status"] == "failed" and p["root"] and self.store.agents(pid):  # retry a stopped build from where it stopped
            self.store.update(pid, status="building", error=None, paused=False, waiting=None)
            self.store.log(pid, None, "Retrying the stopped build.")
            self._spawn(pid, self._build_thread)
            return self._get(pid)
        if p["status"] not in ("building", "integrating"):
            raise BuilderError("This project is not running.", 409)
        self.store.update(pid, paused=False, waiting=None if p["waiting"] == "paused" else p["waiting"])
        self.store.log(pid, None, "Resumed.")
        self.rt.logger.log("project_resumed", f"{p['name']}: resumed", project_id=pid)
        if not self._alive(pid):  # e.g. after a restart
            self._spawn(pid, self._build_thread)
        return self._get(pid)

    def continue_budget(self, pid: str, add_calls: int) -> dict:
        p = self._get(pid)
        if not isinstance(add_calls, int) or isinstance(add_calls, bool) or not 1 <= add_calls <= MAX_BUDGET:
            raise BuilderError(f"Add between 1 and {MAX_BUDGET} calls.")
        if p["call_budget"] + add_calls > MAX_BUDGET * 4:
            raise BuilderError("That would exceed the maximum budget.")
        self.store.update(pid, call_budget=p["call_budget"] + add_calls, waiting=None)
        self.store.log(pid, None, f"Budget raised by {add_calls} calls.")
        self.rt.logger.log("project_budget_raised", f"{p['name']}: +{add_calls} calls", project_id=pid)
        return self._get(pid)

    def cancel(self, pid: str) -> dict:
        p = self._get(pid)
        if p["status"] in ("done", "failed", "cancelled"):
            raise BuilderError("This project has already finished.", 409)
        self.store.update(pid, status="cancelled", waiting=None, paused=False)
        rejected = self.rt.approvals.cancel_project_actions(pid)
        self._mark_cancelled(pid)
        files = self.store.files(pid)
        self.store.log(pid, None, f"Cancelled. {len(files)} file(s) were created or changed and are kept; "
                       f"{rejected} pending action(s) were rejected.")
        self.rt.logger.log("project_cancelled", f"{p['name']}: cancelled; {len(files)} files kept", project_id=pid,
                           files=[f["path"] for f in files])
        return self._get(pid)

    # ---------------- auto-approval ----------------
    def set_auto(self, pid: str, enabled: bool, confirm: bool = False) -> dict:
        p = self._get(pid)
        if enabled and not confirm:
            raise BuilderError("Turning on auto-approval needs an explicit confirmation.")
        if enabled and p["status"] not in ("building", "integrating", "plan_review"):
            raise BuilderError("Auto-approval can only be turned on for a project that is about to build or building.", 409)
        self.store.update(pid, auto_approve=bool(enabled), auto_paused=False)
        self.rt.logger.log("auto_approve_" + ("on" if enabled else "off"),
                           f"{p['name']}: auto-approval {'ON' if enabled else 'OFF'} (new files/folders inside the project only)",
                           project_id=pid)
        return self._get(pid)

    def pause_auto(self, pid: str, paused: bool = True) -> dict:
        p = self._get(pid)
        self.store.update(pid, auto_paused=bool(paused))
        self.rt.logger.log("auto_approve_paused" if paused else "auto_approve_resumed",
                           f"{p['name']}: auto-approval {'paused' if paused else 'resumed'}", project_id=pid)
        return self._get(pid)

    def pause_auto_everywhere(self, paused: bool) -> None:
        self.store.set_setting("auto_approve_paused_all", "1" if paused else "0")
        self.rt.logger.log("auto_approve_paused" if paused else "auto_approve_resumed",
                           "Auto-approval " + ("paused for ALL projects" if paused else "resumed for all projects"))

    # ---------------- restart ----------------
    def recover(self) -> None:
        """After a restart nothing runs by itself: a build that was running is paused until the user resumes it."""
        for p in self.store.list(1000):
            if p["status"] in ("building", "integrating"):
                self.store.update(p["id"], paused=True, waiting="paused")
                self.store.log(p["id"], None, "JARVIS restarted. The build is paused - press Resume to continue.", "warning")
            elif p["status"] == "planning":
                self.store.update(p["id"], status="failed", error="JARVIS restarted while planning. Create the project again.")
