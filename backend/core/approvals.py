"""Pending-action queue and decisions. Fails closed: anything unexpected before execution means 'not run'."""
from __future__ import annotations

import json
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


def _short(args: dict) -> dict:
    """Arguments for display/logging: long strings (file contents) become a length marker."""
    return {k: (f"[{len(v)} chars]" if isinstance(v, str) and len(v) > MAX_ARG_DISPLAY else v) for k, v in args.items()}


class ApprovalService:
    def __init__(self, db_path: Path, registry: ToolRegistry, ctx: ToolContext, protected_roots: Iterable[Path] = (),
                 ttl_hours: float = DEFAULT_TTL_HOURS) -> None:
        self.db_path = db_path
        self.registry = registry
        self.ctx = ctx
        self.logger = ctx.logger
        self.protected_roots = [Path(p) for p in protected_roots]
        self.ttl = timedelta(hours=ttl_hours)

    # ---- sensitive folders ----
    def sensitive_folders(self) -> list[Path]:
        with connect(self.db_path) as conn:
            return [Path(r["path"]) for r in conn.execute("SELECT path FROM sensitive_folders")]

    # ---- proposing ----
    def propose(self, name: str, args: Any) -> dict:
        """Called by the agent for write/dangerous tools. Never executes. Returns the result the model sees."""
        tool, clean, prepared, err = self.registry.prepare(name, args, self.ctx)
        if err:
            return err
        cls = policy.classify(prepared, self.ctx.workspace, self.sensitive_folders(), self.protected_roots)
        tier, mode = cls.tier, cls.mode
        if tool.risk == "dangerous":  # dangerous actions are always Tier 3 / Safe mode
            tier, mode = 3, "safe"
        action_id = uuid.uuid4().hex
        with connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO pending_actions (id, created_at, tool, arguments, summary, tier, mode, status, paths,"
                " preview, project, risk) VALUES (?,?,?,?,?,?,?,'pending',?,?,?,?)",
                (action_id, _now().isoformat(), name, json.dumps(clean), prepared.summary, tier, mode,
                 json.dumps(prepared.paths), prepared.preview, cls.project, tool.risk),
            )
        self.logger.log("action_proposed", prepared.summary, id=action_id, tool=name, tier=tier, mode=mode,
                        risk=tool.risk, paths=prepared.paths, tier_reasons=cls.reasons, args=_short(clean))
        return {"ok": True, "status": "awaiting_approval", "action_id": action_id, "summary": prepared.summary,
                "tier": tier, "mode": mode,
                "note": "NOTHING has changed yet. The user must approve this in the dashboard first."}

    # ---- reading ----
    def _public(self, row) -> dict:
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
            "requires_confirmation": dangerous, "confirm_target": Path(paths[0]).name if dangerous and paths else None,
        }

    def expire_stale(self) -> int:
        cutoff = (_now() - self.ttl).isoformat()
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT id, tool FROM pending_actions WHERE status='pending' AND created_at < ?",
                                (cutoff,)).fetchall()
            for r in rows:
                conn.execute("UPDATE pending_actions SET status='expired', decided_at=? WHERE id=? AND status='pending'",
                             (_now().isoformat(), r["id"]))
        for r in rows:
            self.logger.log("action_expired", f"Pending action expired: {r['tool']}", id=r["id"])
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
        return self.get(action_id)

    def approve(self, action_id: str, confirm_name: str | None = None) -> dict:
        self.expire_stale()
        row = self._row(action_id)
        if row["status"] == "expired":
            raise ApprovalError("This action expired; ask JARVIS to propose it again.", 410)
        if row["status"] != "pending":
            raise ApprovalError(f"Action is already {row['status']}.", 409)
        if row["risk"] == "dangerous":
            paths = json.loads(row["paths"] or "[]")
            expected = Path(paths[0]).name if paths else None
            if not expected or confirm_name != expected:
                self.logger.log("approval_refused", "Delete confirmation name did not match", id=action_id,
                                tool=row["tool"], tier=row["tier"], mode=row["mode"])
                raise ApprovalError("To approve a delete you must type the exact name of the target.", 400)
        # Claim atomically so a double click / retry can never execute twice.
        with connect(self.db_path) as conn:
            cur = conn.execute("UPDATE pending_actions SET status='approved', decided_at=? WHERE id=? AND status='pending'",
                               (_now().isoformat(), action_id))
        if cur.rowcount != 1:
            raise ApprovalError("Action is no longer pending.", 409)
        self.logger.log("action_approved", f"Approved: {row['summary']}", id=action_id, tool=row["tool"],
                        tier=row["tier"], mode=row["mode"])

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
                        tier=row["tier"], mode=row["mode"], ok=bool(result.get("ok")), error=result.get("error"))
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
        self.logger.log("batch_approved", f"Batch of {len(rows)} approved", ids=ids, project=rows[0]["project"])
        # Folders first, then files in proposal order.
        rows.sort(key=lambda r: (r["tool"] != "create_folder", r["created_at"]))
        return [self.approve(r["id"]) for r in rows]
