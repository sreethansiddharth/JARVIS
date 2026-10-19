"""Project Builder data layer (v1.4): projects, sub-agents, agent logs and the files a build created or changed."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import connect

PROJECT_STATUSES = ("planning", "plan_review", "building", "integrating", "done", "failed", "cancelled")
ACTIVE_STATUSES = ("planning", "building", "integrating")
AGENT_STATUSES = ("planned", "building", "checking", "fixing", "done", "failed", "cancelled")
SPEEDS = ("careful", "standard")
MAX_LOG_MESSAGE = 4000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProjectStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    # ---------------- projects ----------------
    @staticmethod
    def _project(r) -> dict:
        d = dict(r)
        d["plan"] = json.loads(d["plan"]) if d.get("plan") else None
        for k in ("auto_approve", "auto_paused", "paused"):
            d[k] = bool(d[k])
        return d

    def create(self, name: str, description: str, speed: str, call_budget: int) -> dict:
        pid = uuid.uuid4().hex
        now = _now()
        with connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO projects (id, name, description, status, speed, call_budget, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)", (pid, name, description, "planning", speed, call_budget, now, now))
        return self.get(pid)  # type: ignore[return-value]

    def get(self, project_id: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return self._project(r) if r else None

    def list(self, limit: int = 100) -> list[dict]:
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._project(r) for r in rows]

    def update(self, project_id: str, *, unless_status: tuple[str, ...] = (), **fields: Any) -> bool:
        """Update fields; with ``unless_status``, skip (atomically) if the project is in one of those states."""
        if not fields:
            return False
        cols = []
        vals: list[Any] = []
        for k, v in fields.items():
            if k == "plan":
                v = json.dumps(v) if v is not None else None
            elif isinstance(v, bool):
                v = int(v)
            cols.append(f"{k} = ?")
            vals.append(v)
        cols.append("updated_at = ?")
        vals += [_now(), project_id]
        where = "id = ?"
        if unless_status:
            where += f" AND status NOT IN ({', '.join('?' * len(unless_status))})"
            vals += list(unless_status)
        with connect(self.db_path) as conn:
            return conn.execute(f"UPDATE projects SET {', '.join(cols)} WHERE {where}", vals).rowcount > 0

    def add_calls(self, project_id: str, n: int = 1) -> None:
        with connect(self.db_path) as conn:
            conn.execute("UPDATE projects SET calls_used = calls_used + ?, updated_at = ? WHERE id = ?",
                         (n, _now(), project_id))

    # ---------------- agents ----------------
    @staticmethod
    def _agent(r) -> dict:
        d = dict(r)
        d["checks"] = json.loads(d["checks"]) if d.get("checks") else []
        return d

    def add_agent(self, project_id: str, kind: str, name: str, position: int, version_id: str | None = None) -> dict:
        aid = uuid.uuid4().hex
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO project_agents (id, project_id, kind, version_id, name, position) VALUES (?,?,?,?,?,?)",
                         (aid, project_id, kind, version_id, name, position))
        return self.get_agent(aid)  # type: ignore[return-value]

    def get_agent(self, agent_id: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM project_agents WHERE id = ?", (agent_id,)).fetchone()
        return self._agent(r) if r else None

    def agents(self, project_id: str) -> list[dict]:
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM project_agents WHERE project_id = ? ORDER BY position", (project_id,)).fetchall()
        return [self._agent(r) for r in rows]

    def update_agent(self, agent_id: str, **fields: Any) -> None:
        cols, vals = [], []
        for k, v in fields.items():
            if k == "checks":
                v = json.dumps(v)
            cols.append(f"{k} = ?")
            vals.append(v)
        vals.append(agent_id)
        with connect(self.db_path) as conn:
            conn.execute(f"UPDATE project_agents SET {', '.join(cols)} WHERE id = ?", vals)

    def set_agent_status(self, agent_id: str, status: str, error: str | None = None) -> None:
        fields: dict[str, Any] = {"status": status}
        if status == "building":
            fields["started_at"] = _now()
        if status in ("done", "failed", "cancelled"):
            fields["finished_at"] = _now()
        if error is not None:
            fields["error"] = error
        self.update_agent(agent_id, **fields)

    # ---------------- logs ----------------
    def log(self, project_id: str, agent_id: str | None, message: str, level: str = "info") -> None:
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO agent_logs (project_id, agent_id, ts, level, message) VALUES (?,?,?,?,?)",
                         (project_id, agent_id, _now(), level, message[:MAX_LOG_MESSAGE]))

    def logs(self, project_id: str, agent_id: str | None = None, after: int = 0, limit: int = 500) -> list[dict]:
        sql = "SELECT id, agent_id, ts, level, message FROM agent_logs WHERE project_id = ? AND id > ?"
        args: list[Any] = [project_id, after]
        if agent_id:
            sql += " AND agent_id = ?"
            args.append(agent_id)
        sql += " ORDER BY id LIMIT ?"
        args.append(limit)
        with connect(self.db_path) as conn:
            return [dict(r) for r in conn.execute(sql, args).fetchall()]

    # ---------------- files ----------------
    def add_file(self, project_id: str, agent_id: str | None, path: str, action: str) -> None:
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO project_files (project_id, agent_id, path, action, ts) VALUES (?,?,?,?,?)",
                         (project_id, agent_id, path, action, _now()))

    def files(self, project_id: str) -> list[dict]:
        """Every file the build created or changed (latest action per path, in first-seen order)."""
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT path, action, agent_id, ts FROM project_files WHERE project_id = ? ORDER BY id",
                                (project_id,)).fetchall()
        seen: dict[str, dict] = {}
        for r in rows:
            d = dict(r)
            if d["path"] in seen:
                if seen[d["path"]]["action"] == "created":
                    d["action"] = "created"  # created then edited is still, overall, a created file
                seen[d["path"]].update(d)
            else:
                seen[d["path"]] = d
        return list(seen.values())

    # ---------------- settings ----------------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return r["value"] if r else default

    def set_setting(self, key: str, value: str) -> None:
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (key, value))
