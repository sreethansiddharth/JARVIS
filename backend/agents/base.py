"""Common machinery for the Project Builder's sub-agents (v1.4).

An agent can only act through a small allow-list of tools. Every path it touches is checked by code against its scope:
it may WRITE only inside its own folder and READ only its own folder, the folders of versions it depends on, and the
plan. Writes are not performed by the agent: they are proposed through the approval gate and the agent waits.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..core.llm import LLMError, ToolCall
from ..core.project_runtime import AgentFailed, BuildCancelled, Controller, Runtime
from ..security.sandbox import SandboxError, resolve_safe_path
from ..tools import files as file_tools
from ..tools.checks import project_python, run_check
from ..tools.registry import ToolContext, ToolError

MAX_FIX_ATTEMPTS = 3
MAX_READ_BYTES = 12_000
MAX_CHECK_OUTPUT_TO_MODEL = 3000
RATE_LIMIT_WAITS = (5, 15, 30, 60)  # seconds to wait before each retry on 429 / 503


class ScopeViolation(Exception):
    """The agent tried to touch a path outside what it is allowed to."""


class Scope:
    """Paths an agent may read and write. All paths the agent gives are relative to the PROJECT root."""

    def __init__(self, workspace: Path, root: Path, write_roots: list[Path], read_roots: list[Path],
                 read_files: list[Path] | None = None, protected_files: list[Path] | None = None) -> None:
        self.ws, self.root = workspace.resolve(), root.resolve()
        self.write_roots = [p.resolve() for p in write_roots]
        self.read_roots = [p.resolve() for p in read_roots]
        self.read_files = [p.resolve() for p in (read_files or [])]
        self.protected = [p.resolve() for p in (protected_files or [])]

    def resolve(self, rel: str, write: bool) -> Path:
        if not isinstance(rel, str) or not rel.strip():
            raise ScopeViolation("A path is required.")
        r = rel.strip().replace("\\", "/")
        if r.startswith("/") or (len(r) > 1 and r[1] == ":") or ".." in r.split("/"):
            raise ScopeViolation(f"'{rel}': use a path relative to the project folder, without '..'.")
        try:
            p = resolve_safe_path(str(self.root / r), self.ws)  # sandbox: workspace only, symlinks followed
        except SandboxError as e:
            raise ScopeViolation(f"'{rel}': {e}") from None
        if write:
            if p in self.protected:
                raise ScopeViolation(f"'{rel}' is read-only for this agent.")
            if not any(p == w or w in p.parents for w in self.write_roots):
                raise ScopeViolation(f"'{rel}' is outside the folder this agent may write to.")
        else:
            ok = any(p == w or w in p.parents for w in self.read_roots) or p in self.read_files
            if not ok:
                raise ScopeViolation(f"'{rel}' is outside the folders this agent may read (its own and its dependencies').")
        return p


def tool_schema(name: str, description: str, props: dict, required: list[str]) -> dict:
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": props, "required": required, "additionalProperties": False}}


class AgentBase:
    kind = "version"
    role = "builder"  # which model routing slot to use

    def __init__(self, rt: Runtime, ctl: Controller, project: dict, agent: dict, plan: dict) -> None:
        self.rt, self.ctl, self.project, self.agent, self.plan = rt, ctl, project, agent, plan
        self.pid, self.aid = project["id"], agent["id"]
        self.root = Path(project["root"]).resolve()
        self.scope = self.build_scope()
        self.llm = rt.llms.get(self.role) or rt.llms["builder"]
        self.tool_calls = 0
        self.checks_ok = False
        self.attempts: dict[str, int] = {}
        self.last_results: list[dict] = []
        self.ever_failed = False
        self.report_extras: dict[str, Any] = {}

    # ---------------- hooks for subclasses ----------------
    def build_scope(self) -> Scope:  # pragma: no cover - abstract
        raise NotImplementedError

    def system_prompt(self) -> str:  # pragma: no cover
        raise NotImplementedError

    def initial_message(self) -> str:  # pragma: no cover
        raise NotImplementedError

    def tool_schemas(self) -> list[dict]:
        return [
            tool_schema("list_files", "List files and folders. Path is relative to the project folder.",
                        {"path": {"type": "string", "description": "Folder to list, e.g. your own folder name."}}, ["path"]),
            tool_schema("read_file", "Read a text file you are allowed to read.",
                        {"path": {"type": "string"}}, ["path"]),
            tool_schema("write_file",
                        "Propose writing a text file inside your folder. The user approves; you wait for the result. "
                        "Use overwrite=true to replace a file you already wrote.",
                        {"path": {"type": "string"}, "content": {"type": "string"}, "overwrite": {"type": "boolean"}},
                        ["path", "content"]),
            tool_schema("install_package",
                        "Propose installing ONE package at an exact version (needs a network approval). Only if essential.",
                        {"manager": {"type": "string", "enum": ["pip", "npm"]}, "name": {"type": "string"},
                         "version": {"type": "string", "description": "exact, e.g. 1.4.2"}}, ["manager", "name", "version"]),
            tool_schema("run_checks", "Run this task's checks and get the results. Call it after writing the files, and "
                        "again after every fix.", {}, []),
        ]

    # ---------------- logging helpers ----------------
    def log(self, msg: str, level: str = "info") -> None:
        self.ctl.log(self.aid, msg, level)

    def set_status(self, status: str, error: str | None = None) -> None:
        self.rt.store.set_agent_status(self.aid, status, error)
        self.agent["status"] = status
        self.rt.logger.log("agent_status", f"{self.agent['name']}: {status}", project_id=self.pid, agent_id=self.aid,
                           status=status)

    def violation(self, op: str, err: Exception) -> dict:
        self.log(f"BLOCKED {op}: {err}", "warning")
        self.rt.logger.log("scope_violation", f"{self.agent['name']} blocked: {err}", project_id=self.pid,
                           agent_id=self.aid, op=op)
        return {"ok": False, "error": f"Blocked: {err}"}

    # ---------------- model calls ----------------
    def generate(self, messages: list[dict]) -> Any:
        self.ctl.charge_call(self.aid)
        for attempt in range(len(RATE_LIMIT_WAITS) + 1):
            try:
                return self.llm.generate(messages, self.tool_schemas(), self.system_prompt())
            except LLMError as e:
                if e.status in (429, 503) and attempt < len(RATE_LIMIT_WAITS):
                    wait = RATE_LIMIT_WAITS[attempt]
                    self.log(f"Model error ({e}); waiting {wait}s and retrying.", "warning")
                    self.rt.sleep(wait)
                    self.ctl.checkpoint()
                    continue
                raise AgentFailed(str(e)) from None

    def count_tool_call(self) -> None:
        self.tool_calls += 1
        self.rt.store.update_agent(self.aid, tool_calls=self.tool_calls)
        if self.tool_calls > self.rt.settings.jarvis_agent_max_tool_calls:
            raise AgentFailed(f"Stopped: this agent used more than {self.rt.settings.jarvis_agent_max_tool_calls} tool calls.")

    # ---------------- tool implementations ----------------
    def _tool_ctx(self) -> ToolContext:
        return ToolContext(self.rt.workspace, self.rt.logger)

    def tool_list_files(self, args: dict) -> dict:
        try:
            p = self.scope.resolve(str(args.get("path", ".")) if args.get("path") not in (None, "", ".") else ".", write=False)
        except ScopeViolation as e:
            return self.violation("list", e)
        try:
            return {"ok": True, **file_tools.list_directory(self._tool_ctx(), str(p))}
        except ToolError as e:
            return {"ok": False, "error": str(e)}

    def tool_read_file(self, args: dict) -> dict:
        try:
            p = self.scope.resolve(str(args.get("path", "")), write=False)
        except ScopeViolation as e:
            return self.violation("read", e)
        try:
            return {"ok": True, **file_tools.read_file(self._tool_ctx(), str(p), MAX_READ_BYTES)}
        except ToolError as e:
            return {"ok": False, "error": str(e)}

    def propose_write(self, args: dict) -> dict:
        """Returns the propose() result; status 'awaiting_approval' means the caller must wait for the action id."""
        try:
            p = self.scope.resolve(str(args.get("path", "")), write=True)
        except ScopeViolation as e:
            return self.violation("write", e)
        res = self.rt.approvals.propose(
            "write_file", {"path": str(p), "content": args.get("content", ""), "overwrite": bool(args.get("overwrite", False))},
            project_id=self.pid, agent_id=self.aid)
        if not res.get("ok"):
            self.log(f"write refused: {res.get('error')}", "warning")
        else:
            self.log(f"proposed write: {p.relative_to(self.root).as_posix()} ({res['status']})")
        return res

    def finish_write(self, res: dict, rec: dict | None = None) -> dict:
        """Turn an approval outcome into the tool result the model sees, and record created/changed files."""
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error", "write refused")}
        status, result = (rec["status"], rec["result"]) if rec else (res["status"], res.get("result"))
        paths = (rec or {}).get("paths") or []
        rel = Path(paths[0]).relative_to(self.root).as_posix() if paths else ""
        if status == "executed":
            summary = (rec or res).get("summary", "")
            action = "modified" if str(summary).startswith("OVERWRITE") else "created"
            self.rt.store.add_file(self.pid, self.aid, rel, action)
            self.checks_ok = False  # files changed since the last check run
            self.log(f"wrote {rel} ({action})")
            return {"ok": True, "status": "executed", "path": rel}
        if status == "rejected":
            self.log(f"the user rejected the write of {rel}", "warning")
            return {"ok": False, "status": "rejected", "error": "The user rejected this file. Do not write it again unless needed."}
        if status == "expired":
            return {"ok": False, "status": "expired", "error": "The approval expired."}
        return {"ok": False, "status": status, "error": (result or {}).get("error", "The write failed.")}

    def tool_install(self, args: dict) -> dict:
        folder = self.install_dir()
        res = self.rt.approvals.propose(
            "project_install", {"path": str(folder), "manager": args.get("manager"), "name": args.get("name", ""),
                                "version": args.get("version", "")}, project_id=self.pid, agent_id=self.aid)
        if not res.get("ok"):
            self.log(f"install refused: {res.get('error')}", "warning")
            return {"ok": False, "error": res.get("error")}
        recs = self.ctl.wait_actions([res["action_id"]], self.aid) if res["status"] == "awaiting_approval" else {}
        rec = recs.get(res["action_id"])
        status = rec["status"] if rec else res["status"]
        if status == "executed":
            self.log(f"installed {args.get('manager')} package {args.get('name')}=={args.get('version')}")
            return {"ok": True, "status": "executed"}
        return {"ok": False, "status": status, "error": ((rec or {}).get("result") or {}).get("error") or f"Install {status}."}

    def install_dir(self) -> Path:
        return self.root

    # ---------------- checks ----------------
    def check_plan(self) -> list[tuple[str, Path]]:  # [(command, cwd)]
        raise NotImplementedError

    def extra_checks(self) -> list[dict]:
        return []

    def python(self) -> str:
        return project_python(self.root)

    def run_all_checks(self) -> list[dict]:
        results = []
        for command, cwd in self.check_plan():
            r = run_check(command, cwd, python=self.python(), timeout=self.rt.settings.jarvis_check_timeout_seconds,
                          runner=(lambda argv, c, t, _env=None, _f=self.rt.check_runner: _f(argv, c, t)) if self.rt.check_runner else None)
            results.append(r)
            self.log(f"check '{command}': {'ok' if r['ok'] else 'FAILED'} (exit {r['exit_code']})", "info" if r["ok"] else "warning")
            if r["refused"]:
                self.log(f"check '{command}' is not on the whitelist and was refused", "error")
        results.extend(self.extra_checks())
        return results

    def tool_run_checks(self, _args: dict | None = None) -> dict:
        self.set_status("checking")
        had_failure_before = self.ever_failed
        results = self.run_all_checks()
        self.last_results = results
        self.rt.store.update_agent(self.aid, checks=[{k: r[k] for k in ("command", "ok", "exit_code", "refused", "seconds")} |
                                                      {"output": r["output"][-1500:]} for r in results])
        refused = [r for r in results if r["refused"]]
        if refused:
            raise AgentFailed(f"A check command is not on the whitelist and was refused: {refused[0]['command']}")
        failing = [r for r in results if not r["ok"]]
        if had_failure_before:
            for r in failing:  # a fix attempt was made and this check still fails
                self.attempts[r["command"]] = self.attempts.get(r["command"], 0) + 1
            self.rt.store.update_agent(self.aid, fix_attempts=max(self.attempts.values(), default=0))
        if failing:
            self.ever_failed = True
            self.checks_ok = False
            worst = max((self.attempts.get(r["command"], 0) for r in failing), default=0)
            if worst >= MAX_FIX_ATTEMPTS:
                names = ", ".join(r["command"] for r in failing)
                raise AgentFailed(f"Still failing after {MAX_FIX_ATTEMPTS} fix attempts: {names}")
            self.set_status("fixing")
            self.log(f"{len(failing)} check(s) failing; fix attempt {worst + 1} of {MAX_FIX_ATTEMPTS} next", "warning")
        else:
            self.checks_ok = True
            self.log("all checks pass")
        return {
            "ok": not failing,
            "results": [{"command": r["command"], "ok": r["ok"], "exit_code": r["exit_code"],
                         "output": r["output"][-MAX_CHECK_OUTPUT_TO_MODEL:]} for r in results],
            "fix_attempts_left": max(0, MAX_FIX_ATTEMPTS - max(self.attempts.values(), default=0)) if failing else MAX_FIX_ATTEMPTS,
        }

    # ---------------- executing one model turn's tool calls ----------------
    def extra_tools(self) -> dict:
        return {}

    def execute(self, calls: list[ToolCall]) -> list[dict]:
        results: list[dict | None] = [None] * len(calls)
        pending: dict[int, dict] = {}
        extra = self.extra_tools()
        for i, call in enumerate(calls):
            self.ctl.checkpoint()
            self.count_tool_call()
            args = call.args if isinstance(call.args, dict) else {}
            if call.name == "write_file":
                res = self.propose_write(args)
                if res.get("ok") and res.get("status") == "awaiting_approval":
                    pending[i] = res
                elif res.get("ok") and res.get("action_id"):  # auto-approved: already executed
                    rec = self.rt.approvals.get(res["action_id"])
                    results[i] = self.finish_write(res, rec)
                else:
                    results[i] = res if not res.get("ok") and "Blocked" in str(res.get("error", "")) else self.finish_write(res)
            elif call.name == "list_files":
                results[i] = self.tool_list_files(args)
            elif call.name == "read_file":
                results[i] = self.tool_read_file(args)
            elif call.name == "install_package":
                results[i] = self.tool_install(args)
            elif call.name == "run_checks":
                results[i] = self.tool_run_checks(args)
            elif call.name in extra:
                results[i] = extra[call.name](args)
            else:
                results[i] = {"ok": False, "error": f"Unknown tool '{call.name}'. You may only use: " +
                              ", ".join(t["name"] for t in self.tool_schemas())}
        if pending:
            recs = self.ctl.wait_actions([r["action_id"] for r in pending.values()], self.aid)
            for i, res in pending.items():
                results[i] = self.finish_write(res, recs[res["action_id"]])
        return [r or {"ok": False, "error": "no result"} for r in results]

    # ---------------- the conversation loop ----------------
    def converse(self) -> None:
        """Run until a checks run passes. Raises AgentFailed / BuildCancelled."""
        self.set_status("building")
        messages: list[dict] = [{"role": "user", "text": self.initial_message()}]
        nudges = 0
        while True:
            resp = self.generate(messages)
            messages.append({"role": "model", "text": resp.text, "calls": resp.calls, "raw": resp.raw})
            if resp.calls:
                results = self.execute(resp.calls)
                for call, res in zip(resp.calls, results):
                    messages.append({"role": "tool", "name": call.name, "result": json.loads(json.dumps(res, default=str))})
                if self.checks_ok and self.finished():
                    return
                continue
            # the model answered in words without calling a tool
            if self.checks_ok and self.finished():
                return
            self.ctl.checkpoint()
            outcome = self.tool_run_checks({}) if not self.checks_ok else {"ok": True, "results": []}
            if self.checks_ok and self.finished():
                return
            nudges += 1
            if nudges > 3:
                raise AgentFailed("The agent stopped without producing passing checks.")
            messages.append({"role": "user", "text": self.nudge_text(outcome)})

    def finished(self) -> bool:
        """Subclasses may require more than passing checks (the integration agent also needs its report)."""
        return True

    def nudge_text(self, outcome: dict) -> str:
        fails = [r for r in outcome.get("results", []) if not r.get("ok")]
        if fails:
            return "The checks FAILED:\n" + "\n".join(f"- {r['command']}: {r['output']}" for r in fails) + \
                "\nFix the problem with write_file (overwrite=true), then call run_checks again."
        return "Continue: call run_checks to verify your work."
