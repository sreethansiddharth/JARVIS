"""Pending-action queue and decisions. Fails closed: anything unexpected before execution means 'not run'."""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from ..security import policy
from ..tools.registry import ToolContext, ToolRegistry
from .db import connect

DEFAULT_TTL_HOURS = 24
MAX_ARG_DISPLAY = 300


class ApprovalError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _basename(path: str) -> str:
    """Last path component for either separator: in cloud mode the paths are the laptop's Windows paths."""
    return re.split(r"[\\/]", path.rstrip("\\/"))[-1]


def _short(args: dict) -> dict:
    """Arguments for display/logging: long strings (file contents) and message text become a length marker; phone
    numbers are masked."""
    from ..tools.messaging import mask_phone

    out = {}
    for k, v in args.items():
        if k == "phone" and isinstance(v, str):
            v = mask_phone(v)
        elif isinstance(v, str) and (k in ("message", "body", "subject") or len(v) > MAX_ARG_DISPLAY):
            v = f"[{len(v)} chars]"
        out[k] = v
    return out


class ApprovalService:
    def __init__(self, db_path: Path, registry: ToolRegistry, ctx: ToolContext, protected_roots: Iterable[Path] = (),
                 ttl_hours: float = DEFAULT_TTL_HOURS, projects=None, auto_daily_cap: int = 200) -> None:
        self.db_path = db_path
        self.registry = registry
        self.ctx = ctx
        self.logger = ctx.logger
        self.protected_roots = [Path(p) for p in protected_roots]
        self.ttl = timedelta(hours=ttl_hours)
        self.projects = projects  # ProjectStore (Project Builder), or None
        self.auto_daily_cap = auto_daily_cap
        self.laptop_queue = None  # v1.5 cloud: link.cloud.LaptopQueue
        # v1.11 brain hooks (all optional):
        self.annotators: list = []  # fn(public_dict, row): add fields to what the dashboard sees
        self.approve_guards: list = []  # fn(row, confirm_content): raise ApprovalError to refuse an approval
        self.dry_run_check = None  # fn(row) -> True: record the approval but execute NOTHING
        self.decision_hooks: list = []  # fn(action_id, project_id, status): after every final decision

    # ---- sensitive folders ----
    def sensitive_folders(self) -> list[Path]:
        with connect(self.db_path) as conn:
            return [Path(r["path"]) for r in conn.execute("SELECT path FROM sensitive_folders")]

    # ---- proposing ----
    def propose(self, name: str, args: Any, project_id: str | None = None, agent_id: str | None = None,
                auto_safe: bool = False, tier_override: int | None = None, force_safe: bool = False,
                conversation_id: str | None = None, influenced: bool = False) -> dict:
        """Called by the agent for write/dangerous tools. Never executes - except Tier 1 file/folder CREATION inside a
        project that has opted in to auto-approval (see _auto_ok). Returns the result the model sees."""
        if self.registry.needs_laptop(name):  # v1.5 cloud: the laptop prepares and classifies it
            if not self.registry.laptop_online():
                return self._queue_for_laptop(name, args)
            tool, clean, prepared, err = self.registry.prepare(
                name, args, self.ctx, sensitive=[str(p) for p in self.sensitive_folders()])
            if err and err.get("laptop_offline"):
                return self._queue_for_laptop(name, args)
        else:
            tool, clean, prepared, err = self.registry.prepare(name, args, self.ctx)
        if err:
            return err
        cls = prepared.classification or policy.classify(prepared, self.ctx.workspace, self.sensitive_folders(),
                                                         self.protected_roots)
        tier, mode = cls.tier, cls.mode
        if tool.risk == "dangerous":  # dangerous actions are always Tier 3 / Safe mode
            tier, mode = 3, "safe"
        if prepared.op == "install":  # installs reach the network: always Safe mode
            mode = "safe"
        if tier_override is not None:  # v1.11 brain: the TOOL's tier, never lower than the path policy's
            tier = max(tier, tier_override)
        if force_safe:  # approved one at a time, never in a batch
            mode = "safe"
        proj = self.projects.get(project_id) if (project_id and self.projects) else None
        auto = False
        if proj:
            if proj["speed"] == "careful":  # careful: every action is approved on its own
                mode = "safe"
            auto = self._auto_ok(proj, prepared, tier)
        elif auto_safe and str(project_id or "").startswith("task:"):  # v1.7 Task Crew list that opted in
            auto = self._auto_crew_ok(prepared, tier)
        action_id = uuid.uuid4().hex
        with connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO pending_actions (id, created_at, tool, arguments, summary, tier, mode, status, paths,"
                " preview, project, risk, project_id, agent_id, auto, conversation_id, influenced)"
                " VALUES (?,?,?,?,?,?,?,'pending',?,?,?,?,?,?,?,?,?)",
                (action_id, _now().isoformat(), name, json.dumps(clean), prepared.summary, tier, mode,
                 json.dumps(prepared.paths), prepared.preview, cls.project, tool.risk, project_id, agent_id, int(auto),
                 conversation_id, int(influenced)),
            )
        self.logger.log("action_proposed", prepared.summary, id=action_id, tool=name, tier=tier, mode=mode,
                        risk=tool.risk, paths=prepared.paths, tier_reasons=cls.reasons, args=_short(clean),
                        project_id=project_id, agent_id=agent_id)
        if auto:
            rec = self._execute(action_id, auto=True)
            return {"ok": True, "status": rec["status"], "action_id": action_id, "summary": prepared.summary,
                    "tier": tier, "mode": mode, "auto_approved": True, "result": rec["result"]}
        return {"ok": True, "status": "awaiting_approval", "action_id": action_id, "summary": prepared.summary,
                "tier": tier, "mode": mode,
                "note": "NOTHING has changed yet. The user must approve this in the dashboard first."}

    def _queue_for_laptop(self, name: str, args: Any) -> dict:
        """The laptop is offline: remember the request (schema-checked) and propose it when the laptop links again."""
        if self.laptop_queue is None:
            return {"ok": False, "error": "The laptop is offline, so this can't be proposed right now."}
        _tool, clean, err = self.registry.validate(name, args)
        if err:
            return err
        target = clean.get("path") or clean.get("source") or clean.get("name") or clean.get("project") or ""
        summary = f"{name.replace('_', ' ')} {target}".strip() if not isinstance(target, (dict, list)) else name
        if name == "send_whatsapp":
            summary = "send a WhatsApp message"  # the number and text are not repeated in logs
        qid = self.laptop_queue.add(name, clean, summary)
        return {"ok": True, "status": "queued_for_laptop", "queue_id": qid, "summary": summary,
                "note": "NOTHING has changed. The laptop is offline: this was queued, and as soon as the laptop is on "
                        "it will appear in Approvals for the user to approve. Tell the user exactly that."}

    # ---- auto-approval (Tier 1 only, opt-in per project) ----
    def auto_paused_everywhere(self) -> bool:
        return bool(self.projects and self.projects.get_setting("auto_approve_paused_all") == "1")

    def auto_count_today(self, project_id: str) -> int:
        start = _now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        with connect(self.db_path) as conn:
            return conn.execute("SELECT COUNT(*) FROM pending_actions WHERE project_id = ? AND auto = 1 AND created_at >= ?",
                                (project_id, start)).fetchone()[0]

    def _auto_ok(self, proj: dict, prepared, tier: int) -> bool:
        """Auto-approval applies ONLY to: a project that turned it on, not paused, Tier 1 (so never a sensitive folder
        or sensitive content), creating a NEW file or folder, entirely inside the project folder, under the daily cap.
        Never modifications, deletes, moves, installs, git operations, or anything outside the project folder."""
        if not proj["auto_approve"] or proj["auto_paused"] or self.auto_paused_everywhere():
            return False
        if tier != 1 or prepared.op not in ("create_file", "create_folder") or not proj.get("root"):
            return False
        root = Path(proj["root"]).resolve()
        if not prepared.paths or not all(Path(x).resolve() == root or root in Path(x).resolve().parents for x in prepared.paths):
            return False
        if self.auto_count_today(proj["id"]) >= self.auto_daily_cap:
            self.logger.log("auto_approve_cap", "Daily auto-approval cap reached; back to normal approvals",
                            project_id=proj["id"], cap=self.auto_daily_cap)
            return False
        return True

    def _auto_crew_ok(self, prepared, tier: int) -> bool:
        """Task Crew auto-approval: same narrow rule as projects - Tier 1 (so never sensitive), only CREATING a new file
        or folder inside the workspace, not paused, under the daily cap for all Task Crew lists together."""
        if self.auto_paused_everywhere() or tier != 1 or prepared.op not in ("create_file", "create_folder"):
            return False
        ws = Path(self.ctx.workspace).resolve()
        if not prepared.paths or not all(ws in Path(x).resolve().parents for x in prepared.paths):
            return False
        start = _now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        with connect(self.db_path) as conn:
            n = conn.execute("SELECT COUNT(*) FROM pending_actions WHERE project_id LIKE 'task:%' AND auto = 1 AND created_at >= ?",
                             (start,)).fetchone()[0]
        if n >= self.auto_daily_cap:
            self.logger.log("auto_approve_cap", "Daily Task Crew auto-approval cap reached; back to normal approvals",
                            cap=self.auto_daily_cap)
            return False
        return True

    def cancel_project_actions(self, project_id: str) -> int:
        """Reject every still-pending action of a project (used when the build is cancelled)."""
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT id, tool, summary, tier, mode FROM pending_actions WHERE project_id = ? AND status='pending'",
                                (project_id,)).fetchall()
            for r in rows:
                conn.execute("UPDATE pending_actions SET status='rejected', decided_at=?, result=? WHERE id=? AND status='pending'",
                             (_now().isoformat(), json.dumps({"ok": False, "error": "Build cancelled."}), r["id"]))
        for r in rows:
            self.logger.log("action_rejected", f"Cancelled with the build: {r['summary']}", id=r["id"], tool=r["tool"],
                            tier=r["tier"], mode=r["mode"], project_id=project_id)
            self._decided(r["id"], project_id, "rejected")
        return len(rows)

    # ---- reading ----
    def _public(self, row) -> dict:
        out = self._public_base(row)
        for fn in self.annotators:
            try:
                fn(out, row)
            except Exception:  # noqa: BLE001 - extra info must never hide a card
                pass
        return out

    def _decided(self, action_id: str, project_id: str | None, status: str) -> None:
        for fn in self.decision_hooks:
            try:
                fn(action_id, project_id, status)
            except Exception:  # noqa: BLE001 - bookkeeping must never undo a decision
                pass

    def _public_base(self, row) -> dict:
        args = json.loads(row["arguments"])
        created = datetime.fromisoformat(row["created_at"])
        paths = json.loads(row["paths"] or "[]")
        dangerous = row["risk"] == "dangerous"
        return {
            "id": row["id"], "created_at": row["created_at"], "expires_at": (created + self.ttl).isoformat(),
            "tool": row["tool"], "risk": row["risk"], "arguments": _short(args), "summary": row["summary"],
            "paths": paths, "preview": row["preview"], "tier": row["tier"], "mode": row["mode"],
            "project": row["project"], "status": row["status"],
            "result": json.loads(row["result"]) if row["result"] else None,
            "requires_confirmation": dangerous, "confirm_target": _basename(paths[0]) if dangerous and paths else None,
            "project_id": row["project_id"], "agent_id": row["agent_id"], "auto_approved": bool(row["auto"]),
            "agent_label": self._agent_label(row["agent_id"], row["project_id"]),
            "conversation_id": row["conversation_id"] if "conversation_id" in row.keys() else None,
            # v1.17 lethal trifecta: proposed after untrusted content was read, and it would send data out
            "influenced": bool(row["influenced"]) if "influenced" in row.keys() else False,
        }

    def _agent_label(self, agent_id: str | None, project_id: str | None = None) -> str | None:
        if not agent_id:
            return None
        factory = str(project_id or "").startswith("factory:")  # v1.6: proposed by an Agent Factory run
        crew = str(project_id or "").startswith("task:")  # v1.7: proposed by a Task Crew agent
        claude = str(project_id or "").startswith("claude:")  # v1.8: asked for by a Claude Code session
        if str(project_id or "").startswith("upgrade:"):  # v1.19: an AI Radar upgrade of JARVIS itself
            return "AI Radar: JARVIS upgrade"
        if str(project_id or "").startswith("mcp:"):  # v1.17: asked for by an outside agent over MCP
            return f"MCP: {agent_id}"
        sql = ("SELECT name FROM factory_agents WHERE id = ?" if factory else
               "SELECT title AS name FROM crew_tasks WHERE id = ?" if crew else
               "SELECT name FROM claude_sessions WHERE id = ?" if claude else
               "SELECT name FROM project_agents WHERE id = ?")
        with connect(self.db_path) as conn:
            try:
                r = conn.execute(sql, (agent_id,)).fetchone()
            except sqlite3.OperationalError:  # those tables don't exist in this database
                r = None
        if not r:
            return None
        if claude:
            return f"Claude Code: {r['name']}"
        if crew:
            return "Task: " + (r["name"] if len(r["name"]) <= 60 else r["name"][:57] + "...")
        return f"Factory agent: {r['name']}" if factory else r["name"]

    def expire_stale(self) -> int:
        cutoff = (_now() - self.ttl).isoformat()
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT id, tool, project_id FROM pending_actions WHERE status='pending' AND created_at < ?",
                                (cutoff,)).fetchall()
            for r in rows:
                conn.execute("UPDATE pending_actions SET status='expired', decided_at=? WHERE id=? AND status='pending'",
                             (_now().isoformat(), r["id"]))
        for r in rows:
            self.logger.log("action_expired", f"Pending action expired: {r['tool']}", id=r["id"])
            self._decided(r["id"], r["project_id"], "expired")
        return len(rows)

    def list(self, status: str | None = "pending", limit: int = 100) -> list[dict]:
        self.expire_stale()
        sql, args = "SELECT * FROM pending_actions", []
        if status:
            sql += " WHERE status = ?"
            args.append(status)
        sql += " ORDER BY created_at ASC LIMIT ?" if status == "pending" else " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        with connect(self.db_path) as conn:
            return [self._public(r) for r in conn.execute(sql, args).fetchall()]

    def _row(self, action_id: str):
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM pending_actions WHERE id = ?", (action_id,)).fetchone()
        if row is None:
            raise ApprovalError("No such action.", 404)
        return row

    def get(self, action_id: str) -> dict:
        self.expire_stale()
        return self._public(self._row(action_id))

    # ---- deciding ----
    def reject(self, action_id: str) -> dict:
        self.expire_stale()
        row = self._row(action_id)
        if row["status"] != "pending":
            raise ApprovalError(f"Action is already {row['status']}.", 409)
        with connect(self.db_path) as conn:
            cur = conn.execute("UPDATE pending_actions SET status='rejected', decided_at=? WHERE id=? AND status='pending'",
                               (_now().isoformat(), action_id))
        if cur.rowcount != 1:
            raise ApprovalError("Action is no longer pending.", 409)
        self.logger.log("action_rejected", f"Rejected: {row['summary']}", id=action_id, tool=row["tool"],
                        tier=row["tier"], mode=row["mode"])
        self._decided(action_id, row["project_id"], "rejected")
        return self.get(action_id)

    def approve(self, action_id: str, confirm_name: str | None = None, confirm_content: bool = False) -> dict:
        self.expire_stale()
        row = self._row(action_id)
        if row["status"] == "pending":
            if "influenced" in row.keys() and row["influenced"] and not confirm_content:
                # v1.17: possibly steered by an email/message/web page and it sends data out: only an on-screen
                # approval with "I've read the exact content" counts (never a spoken or typed "approve")
                raise ApprovalError("This was proposed after reading outside content and it sends data out: check the "
                                    "exact content on its card, tick \"I've read the exact content\" and approve "
                                    "there.", 400)
            for guard in self.approve_guards:  # e.g. the brain's "I've read the exact content" rule
                guard(row, confirm_content)
        if row["status"] == "expired":
            raise ApprovalError("This action expired; ask JARVIS to propose it again.", 410)
        if row["status"] != "pending":
            raise ApprovalError(f"Action is already {row['status']}.", 409)
        if self.registry.needs_laptop(row["tool"]) and not self.registry.laptop_online():
            raise ApprovalError("The laptop is offline. This stays pending: approve it once the laptop is on.", 503)
        if row["risk"] == "dangerous":
            paths = json.loads(row["paths"] or "[]")
            expected = _basename(paths[0]) if paths else None
            if not expected or confirm_name != expected:
                self.logger.log("approval_refused", "Delete confirmation name did not match", id=action_id,
                                tool=row["tool"], tier=row["tier"], mode=row["mode"])
                raise ApprovalError("To approve a delete you must type the exact name of the target.", 400)
        return self._execute(action_id)

    def _execute(self, action_id: str, auto: bool = False) -> dict:
        """Claim a pending action atomically (so it can never run twice), then run its STORED arguments."""
        row = self._row(action_id)
        tag = {"tag": "auto-approved"} if auto else {}
        prefix = "Auto-approved: " if auto else "Approved: "
        with connect(self.db_path) as conn:
            cur = conn.execute("UPDATE pending_actions SET status='approved', decided_at=? WHERE id=? AND status='pending'",
                               (_now().isoformat(), action_id))
        if cur.rowcount != 1:
            raise ApprovalError("Action is no longer pending.", 409)
        self.logger.log("action_approved", f"{prefix}{row['summary']}", id=action_id, tool=row["tool"],
                        tier=row["tier"], mode=row["mode"], project_id=row["project_id"], **tag)

        if self.dry_run_check is not None and self.dry_run_check(row):  # v1.11 brain dry run: decide, run nothing
            result = {"ok": True, "dry_run": True, "note": "Dry run: approved, but nothing was executed."}
            with connect(self.db_path) as conn:
                conn.execute("UPDATE pending_actions SET result=? WHERE id=?", (json.dumps(result), action_id))
            self.logger.log("action_dry_run", f"Dry run (not executed): {row['summary']}", id=action_id,
                            tool=row["tool"], project_id=row["project_id"])
            self._decided(action_id, row["project_id"], "approved")
            return self.get(action_id)
        try:  # execute the STORED arguments, re-validated against the sandbox right now
            result = self.registry.run_approved(row["tool"], json.loads(row["arguments"]),
                                                json.loads(row["paths"] or "[]"), self.ctx)
        except Exception as e:  # noqa: BLE001
            result = {"ok": False, "error": f"Execution failed ({type(e).__name__})."}
        status = "executed" if result.get("ok") else "failed"
        with connect(self.db_path) as conn:
            conn.execute("UPDATE pending_actions SET status=?, result=? WHERE id=?",
                         (status, json.dumps(result, default=str), action_id))
        self.logger.log(f"action_{status}", f"{status.capitalize()}: {row['summary']}", id=action_id, tool=row["tool"],
                        tier=row["tier"], mode=row["mode"], ok=bool(result.get("ok")), error=result.get("error"),
                        project_id=row["project_id"], **tag)
        self._decided(action_id, row["project_id"], status)
        return self.get(action_id)

    def approve_batch(self, ids: list[str]) -> list[dict]:
        """One approval for a group: batch-mode actions only, one project folder, at most 50 actions."""
        if not ids or len(set(ids)) != len(ids):
            raise ApprovalError("Provide a non-empty list of distinct action ids.")
        if len(ids) > policy.MAX_BATCH_ACTIONS:
            raise ApprovalError(f"A batch can contain at most {policy.MAX_BATCH_ACTIONS} actions.")
        self.expire_stale()
        rows = [self._row(i) for i in ids]
        for r in rows:
            if r["status"] != "pending":
                raise ApprovalError(f"Action {r['id']} is already {r['status']}.", 409)
            if r["mode"] != "batch":
                raise ApprovalError(f"Action {r['id']} is Tier {r['tier']} and must be approved on its own.", 400)
        if len({r["project"] for r in rows}) != 1:
            raise ApprovalError("A batch can only contain actions from one project folder.", 400)
        if any(self.registry.needs_laptop(r["tool"]) for r in rows) and not self.registry.laptop_online():
            raise ApprovalError("The laptop is offline. These stay pending: approve them once the laptop is on.", 503)
        self.logger.log("batch_approved", f"Batch of {len(rows)} approved", ids=ids, project=rows[0]["project"])
        # Folders first, then files in proposal order.
        rows.sort(key=lambda r: (r["tool"] != "create_folder", r["created_at"]))
        return [self.approve(r["id"]) for r in rows]
