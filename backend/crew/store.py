"""Task Crew data layer: batches (a list you gave) and their tasks (one agent each)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS crew_batches (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('chat','dashboard')),
    status TEXT NOT NULL CHECK (status IN ('awaiting_start','running','done','cancelled')),
    auto_safe INTEGER NOT NULL DEFAULT 0,
    start_action_id TEXT,
    summary TEXT,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS crew_tasks (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued','running','waiting','done','failed','cancelled','interrupted')),
    result TEXT,
    error TEXT,
    model_calls INTEGER NOT NULL DEFAULT 0,
    tool_calls INTEGER NOT NULL DEFAULT 0,
    trace TEXT,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_crew_tasks_batch ON crew_tasks(batch_id, position);
"""
TERMINAL = ("done", "failed", "cancelled", "interrupted")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _task(r) -> dict:
    d = dict(r)
    d["trace"] = json.loads(d["trace"]) if d.get("trace") else []
    return d


class CrewStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        with connect(db_path) as conn:
            conn.executescript(SCHEMA)

    def create(self, titles: list[str], source: str, auto_safe: bool) -> dict:
        bid = uuid.uuid4().hex
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO crew_batches (id, created_at, source, status, auto_safe) VALUES (?,?,?,?,?)",
                         (bid, now(), source, "awaiting_start", int(auto_safe)))
            conn.executemany("INSERT INTO crew_tasks (id, batch_id, position, title, status) VALUES (?,?,?,?,'queued')",
                             [(uuid.uuid4().hex, bid, i, t) for i, t in enumerate(titles)])
        return self.batch(bid)  # type: ignore[return-value]

    def batch(self, bid: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM crew_batches WHERE id = ?", (bid,)).fetchone()
        if r is None:
            return None
        d = dict(r)
        d["auto_safe"] = bool(d["auto_safe"])
        d["tasks"] = self.tasks(bid)
        return d

    def batches(self, limit: int = 30) -> list[dict]:
        with connect(self.db_path) as conn:
            ids = [r["id"] for r in conn.execute("SELECT id FROM crew_batches ORDER BY created_at DESC LIMIT ?", (limit,))]
        return [self.batch(i) for i in ids]  # type: ignore[misc]

    def update_batch(self, bid: str, *, only_status: tuple[str, ...] = (), **fields: Any) -> bool:
        cols = [f"{k} = ?" for k in fields]
        vals = [int(v) if isinstance(v, bool) else v for v in fields.values()] + [bid]
        where = "id = ?"
        if only_status:
            where += f" AND status IN ({', '.join('?' * len(only_status))})"
            vals += list(only_status)
        with connect(self.db_path) as conn:
            return conn.execute(f"UPDATE crew_batches SET {', '.join(cols)} WHERE {where}", vals).rowcount > 0

    def tasks(self, bid: str) -> list[dict]:
        with connect(self.db_path) as conn:
            return [_task(r) for r in conn.execute("SELECT * FROM crew_tasks WHERE batch_id = ? ORDER BY position", (bid,))]

    def task(self, tid: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM crew_tasks WHERE id = ?", (tid,)).fetchone()
        return _task(r) if r else None

    def update_task(self, tid: str, *, only_status: tuple[str, ...] = (), **fields: Any) -> bool:
        cols, vals = [], []
        for k, v in fields.items():
            cols.append(f"{k} = ?")
            vals.append(json.dumps(v, default=str) if k == "trace" else v)
        vals.append(tid)
        where = "id = ?"
        if only_status:
            where += f" AND status IN ({', '.join('?' * len(only_status))})"
            vals += list(only_status)
        with connect(self.db_path) as conn:
            return conn.execute(f"UPDATE crew_tasks SET {', '.join(cols)} WHERE {where}", vals).rowcount > 0

    def unfinished_tasks(self) -> list[dict]:
        with connect(self.db_path) as conn:
            return [_task(r) for r in conn.execute(
                "SELECT t.* FROM crew_tasks t JOIN crew_batches b ON b.id = t.batch_id"
                " WHERE b.status = 'running' AND t.status IN ('queued','running','waiting') ORDER BY t.position")]

    def get_setting(self, key: str) -> str | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return r["value"] if r else None

    def set_setting(self, key: str, value: str) -> None:
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (key, value))
