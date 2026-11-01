"""Claude Code projects data layer: sessions (one project folder each), their live log, and Claude's questions."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS claude_sessions (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('chat','dashboard')),
    name TEXT NOT NULL,
    idea TEXT NOT NULL,
    folder TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('awaiting_start','running','waiting','done','failed','cancelled','interrupted')),
    auto_edits INTEGER NOT NULL DEFAULT 1,
    start_action_id TEXT,
    claude_session_id TEXT,
    result TEXT,
    error TEXT,
    turns INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    log TEXT,
    started_at TEXT,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS claude_questions (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    questions TEXT NOT NULL,
    answers TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending','answered','cancelled')),
    answered_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_claude_questions_session ON claude_questions(session_id, created_at);
"""
TERMINAL = ("done", "failed", "cancelled", "interrupted")
LIVE = ("running", "waiting")
MAX_LOG = 400


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _session(r) -> dict:
    d = dict(r)
    d["auto_edits"] = bool(d["auto_edits"])
    d["log"] = json.loads(d["log"]) if d.get("log") else []
    return d


def _question(r) -> dict:
    d = dict(r)
    d["questions"] = json.loads(d["questions"])
    d["answers"] = json.loads(d["answers"]) if d.get("answers") else None
    return d


class ClaudeStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        with connect(db_path) as conn:
            conn.executescript(SCHEMA)
            try:  # v1.12: where Claude works - "background" (JARVIS runs it) or "vscode" (Claude's panel in VS Code)
                conn.execute("ALTER TABLE claude_sessions ADD COLUMN mode TEXT NOT NULL DEFAULT 'background'")
            except Exception:  # noqa: BLE001 - already there
                pass

    # ---- sessions ----
    def create(self, name: str, idea: str, folder: str, source: str, auto_edits: bool, mode: str = "background") -> dict:
        sid = uuid.uuid4().hex
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO claude_sessions (id, created_at, source, name, idea, folder, status, auto_edits, mode)"
                         " VALUES (?,?,?,?,?,?,'awaiting_start',?,?)",
                         (sid, now(), source, name, idea, folder, int(auto_edits), mode))
        return self.session(sid)  # type: ignore[return-value]

    def session(self, sid: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM claude_sessions WHERE id = ?", (sid,)).fetchone()
        return _session(r) if r else None

    def sessions(self, limit: int = 30) -> list[dict]:
        with connect(self.db_path) as conn:
            return [_session(r) for r in conn.execute("SELECT * FROM claude_sessions ORDER BY created_at DESC LIMIT ?",
                                                      (limit,))]

    def unfinished(self) -> list[dict]:
        with connect(self.db_path) as conn:
            return [_session(r) for r in conn.execute("SELECT * FROM claude_sessions WHERE status IN ('running','waiting')")]

    def update(self, sid: str, *, only_status: tuple[str, ...] = (), **fields: Any) -> bool:
        cols, vals = [], []
        for k, v in fields.items():
            cols.append(f"{k} = ?")
            vals.append(json.dumps(v, default=str) if k == "log" else int(v) if isinstance(v, bool) else v)
        vals.append(sid)
        where = "id = ?"
        if only_status:
            where += f" AND status IN ({', '.join('?' * len(only_status))})"
            vals += list(only_status)
        with connect(self.db_path) as conn:
            return conn.execute(f"UPDATE claude_sessions SET {', '.join(cols)} WHERE {where}", vals).rowcount > 0

    def append_log(self, sid: str, kind: str, text: str) -> None:
        """One line of the live log (Claude's text, a tool it used, your answer...). Keeps the newest MAX_LOG lines."""
        s = self.session(sid)
        if s is None:
            return
        log = (s["log"] + [{"ts": now(), "kind": kind, "text": text[:2000]}])[-MAX_LOG:]
        self.update(sid, log=log)

    # ---- questions ----
    def add_question(self, sid: str, questions: list) -> dict:
        qid = uuid.uuid4().hex
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO claude_questions (id, session_id, created_at, questions, status) VALUES (?,?,?,?,'pending')",
                         (qid, sid, now(), json.dumps(questions)))
        return self.question(qid)  # type: ignore[return-value]

    def question(self, qid: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM claude_questions WHERE id = ?", (qid,)).fetchone()
        return _question(r) if r else None

    def questions(self, status: str | None = "pending", sid: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM claude_questions WHERE 1=1", []
        if status:
            sql += " AND status = ?"
            args.append(status)
        if sid:
            sql += " AND session_id = ?"
            args.append(sid)
        with connect(self.db_path) as conn:
            return [_question(r) for r in conn.execute(sql + " ORDER BY created_at ASC", args)]

    def answer(self, qid: str, answers: dict) -> bool:
        with connect(self.db_path) as conn:
            return conn.execute("UPDATE claude_questions SET status='answered', answers=?, answered_at=? WHERE id=? AND status='pending'",
                                (json.dumps(answers), now(), qid)).rowcount > 0

    def cancel_questions(self, sid: str) -> int:
        with connect(self.db_path) as conn:
            return conn.execute("UPDATE claude_questions SET status='cancelled', answered_at=? WHERE session_id=? AND status='pending'",
                                (now(), sid)).rowcount
