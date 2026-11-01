"""Brain data: runs, the proposals each run made (and what you decided), and daily model usage."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS brain_runs (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    trigger TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running','done','stopped','failed')),
    dry_run INTEGER NOT NULL,
    stop_reason TEXT,
    report TEXT,
    read_external INTEGER NOT NULL DEFAULT 0,
    reads TEXT,
    flags TEXT,
    model_calls INTEGER NOT NULL DEFAULT 0,
    tool_calls INTEGER NOT NULL DEFAULT 0,
    est_tokens INTEGER NOT NULL DEFAULT 0,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS brain_proposals (
    action_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    tool TEXT NOT NULL,
    brain_tier INTEGER NOT NULL,
    description TEXT,
    reason TEXT,
    sensitive TEXT,
    influenced INTEGER NOT NULL,
    copied_external INTEGER NOT NULL DEFAULT 0,
    dry_run INTEGER NOT NULL,
    decision TEXT,
    decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_brain_proposals_run ON brain_proposals(run_id);
CREATE TABLE IF NOT EXISTS brain_usage (
    day TEXT PRIMARY KEY,
    calls INTEGER NOT NULL DEFAULT 0,
    tokens INTEGER NOT NULL DEFAULT 0
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run(r) -> dict:
    d = dict(r)
    d["dry_run"], d["read_external"] = bool(d["dry_run"]), bool(d["read_external"])
    d["reads"] = json.loads(d["reads"]) if d.get("reads") else []
    d["flags"] = json.loads(d["flags"]) if d.get("flags") else []
    return d


def _proposal(r) -> dict:
    d = dict(r)
    d["sensitive"] = json.loads(d["sensitive"]) if d.get("sensitive") else []
    d["influenced"], d["copied_external"], d["dry_run"] = bool(d["influenced"]), bool(d["copied_external"]), bool(d["dry_run"])
    return d


class BrainStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        with connect(db_path) as conn:
            conn.executescript(SCHEMA)

    # ---- runs ----
    def new_run(self, trigger: str, dry_run: bool) -> dict:
        rid = uuid.uuid4().hex[:12]
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO brain_runs (id, started_at, trigger, status, dry_run) VALUES (?,?,?,'running',?)",
                         (rid, now(), trigger, int(dry_run)))
        return self.run(rid)  # type: ignore[return-value]

    def run(self, rid: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM brain_runs WHERE id = ?", (rid,)).fetchone()
        return _run(r) if r else None

    def runs(self, limit: int = 20) -> list[dict]:
        with connect(self.db_path) as conn:
            return [_run(r) for r in conn.execute("SELECT * FROM brain_runs ORDER BY started_at DESC LIMIT ?", (limit,))]

    def running(self) -> list[dict]:
        with connect(self.db_path) as conn:
            return [_run(r) for r in conn.execute("SELECT * FROM brain_runs WHERE status = 'running'")]

    def update_run(self, rid: str, **fields: Any) -> None:
        cols, vals = [], []
        for k, v in fields.items():
            cols.append(f"{k} = ?")
            vals.append(json.dumps(v) if k in ("reads", "flags") else int(v) if isinstance(v, bool) else v)
        with connect(self.db_path) as conn:
            conn.execute(f"UPDATE brain_runs SET {', '.join(cols)} WHERE id = ?", [*vals, rid])

    def ran_today(self, day: str) -> bool:
        with connect(self.db_path) as conn:
            return conn.execute("SELECT 1 FROM brain_runs WHERE trigger = 'schedule' AND substr(started_at, 1, 10) = ?",
                                (day,)).fetchone() is not None

    # ---- proposals ----
    def add_proposal(self, action_id: str, run_id: str, tool: str, brain_tier: int, description: str, reason: str,
                     sensitive: list[str], influenced: bool, copied_external: bool, dry_run: bool) -> None:
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO brain_proposals (action_id, run_id, created_at, tool, brain_tier, description, reason,"
                         " sensitive, influenced, copied_external, dry_run) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (action_id, run_id, now(), tool, brain_tier, description, reason, json.dumps(sensitive),
                          int(influenced), int(copied_external), int(dry_run)))

    def proposal(self, action_id: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM brain_proposals WHERE action_id = ?", (action_id,)).fetchone()
        return _proposal(r) if r else None

    def proposals(self, run_id: str) -> list[dict]:
        with connect(self.db_path) as conn:
            return [_proposal(r) for r in conn.execute("SELECT * FROM brain_proposals WHERE run_id = ? ORDER BY created_at",
                                                       (run_id,))]

    def decide(self, action_id: str, decision: str) -> bool:
        with connect(self.db_path) as conn:
            return conn.execute("UPDATE brain_proposals SET decision = ?, decided_at = ? WHERE action_id = ? AND decision IS NULL",
                                (decision, now(), action_id)).rowcount > 0

    def patterns(self) -> list[dict]:
        """Your decisions grouped by tool and by whether outside content influenced the proposal."""
        with connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT tool, influenced, COALESCE(decision, 'pending') AS decision, COUNT(*) AS n FROM brain_proposals "
                "GROUP BY tool, influenced, COALESCE(decision, 'pending') ORDER BY tool").fetchall()
        out: dict[tuple, dict] = {}
        for r in rows:
            key = (r["tool"], bool(r["influenced"]))
            d = out.setdefault(key, {"tool": r["tool"], "influenced": bool(r["influenced"]), "approved": 0, "rejected": 0,
                                     "expired": 0, "failed": 0, "pending": 0})
            bucket = {"executed": "approved", "approved": "approved"}.get(r["decision"], r["decision"])
            d[bucket if bucket in d else "failed"] += r["n"]
        return list(out.values())

    # ---- daily usage ----
    def usage(self, day: str) -> dict:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT calls, tokens FROM brain_usage WHERE day = ?", (day,)).fetchone()
        return {"calls": r["calls"], "tokens": r["tokens"]} if r else {"calls": 0, "tokens": 0}

    def add_usage(self, day: str, calls: int, tokens: int) -> None:
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO brain_usage (day, calls, tokens) VALUES (?,?,?) ON CONFLICT(day) DO UPDATE SET "
                         "calls = calls + excluded.calls, tokens = tokens + excluded.tokens", (day, calls, tokens))

    # ---- settings ----
    def get_setting(self, key: str) -> str | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return r["value"] if r else None

    def set_setting(self, key: str, value: str) -> None:
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (key, value))
