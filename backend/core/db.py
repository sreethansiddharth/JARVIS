"""SQLite setup. One short-lived connection per operation keeps threading simple."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS pending_actions (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL,
    summary TEXT NOT NULL,
    tier INTEGER,
    mode TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','approved','rejected','executed','failed','expired')),
    result TEXT
);
CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    type TEXT NOT NULL,
    message TEXT NOT NULL,
    data TEXT
);
CREATE INDEX IF NOT EXISTS idx_activity_ts ON activity_log(ts);
CREATE TABLE IF NOT EXISTS sensitive_folders (
    path TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('preference','project','decision','fact')),
    content TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('user','agent')),
    active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_memories_active ON memories(active, id);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL
);
"""


@contextmanager
def connect(db_path: Path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# Columns added after v0.1; applied with ALTER TABLE so existing databases upgrade in place.
_PENDING_EXTRA_COLUMNS = {"paths": "TEXT", "preview": "TEXT", "project": "TEXT", "risk": "TEXT", "decided_at": "TEXT"}


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)
        have = {r["name"] for r in conn.execute("PRAGMA table_info(pending_actions)")}
        for col, typ in _PENDING_EXTRA_COLUMNS.items():
            if col not in have:
                conn.execute(f"ALTER TABLE pending_actions ADD COLUMN {col} {typ}")
