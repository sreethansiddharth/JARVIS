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
CREATE TABLE IF NOT EXISTS laptop_queue (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued','proposed','failed','expired')),
    action_id TEXT,
    error TEXT
);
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
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL,
    speed TEXT NOT NULL DEFAULT 'standard',
    auto_approve INTEGER NOT NULL DEFAULT 0,
    auto_paused INTEGER NOT NULL DEFAULT 0,
    paused INTEGER NOT NULL DEFAULT 0,
    waiting TEXT,
    call_budget INTEGER NOT NULL,
    calls_used INTEGER NOT NULL DEFAULT 0,
    plan TEXT,
    root TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_agents (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    version_id TEXT,
    name TEXT NOT NULL,
    position INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned',
    tool_calls INTEGER NOT NULL DEFAULT 0,
    fix_attempts INTEGER NOT NULL DEFAULT 0,
    checks TEXT,
    error TEXT,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_agents_project ON project_agents(project_id, position);
CREATE TABLE IF NOT EXISTS agent_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    agent_id TEXT,
    ts TEXT NOT NULL,
    level TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_logs ON agent_logs(project_id, agent_id, id);
CREATE TABLE IF NOT EXISTS project_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    agent_id TEXT,
    path TEXT NOT NULL,
    action TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_project_files ON project_files(project_id, id);
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    message_id INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    reply TEXT NOT NULL,
    rating INTEGER NOT NULL,
    comment TEXT NOT NULL DEFAULT ''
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
_PENDING_EXTRA_COLUMNS = {"paths": "TEXT", "preview": "TEXT", "project": "TEXT", "risk": "TEXT", "decided_at": "TEXT",
                          "project_id": "TEXT", "agent_id": "TEXT", "auto": "INTEGER DEFAULT 0",
                          "conversation_id": "TEXT",  # v1.15: the chat whose AI proposed it
                          "influenced": "INTEGER DEFAULT 0"}  # v1.17: proposed after untrusted content was read


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)
        have = {r["name"] for r in conn.execute("PRAGMA table_info(pending_actions)")}
        for col, typ in _PENDING_EXTRA_COLUMNS.items():
            if col not in have:
                conn.execute(f"ALTER TABLE pending_actions ADD COLUMN {col} {typ}")
        # v1.15 multiple chats: every message belongs to a conversation; older messages (and anything JARVIS posts by
        # itself) go to "main" (General).
        if "conversation_id" not in {r["name"] for r in conn.execute("PRAGMA table_info(chat_messages)")}:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN conversation_id TEXT NOT NULL DEFAULT 'main'")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_conv ON chat_messages(conversation_id, id)")
