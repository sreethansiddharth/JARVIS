"""Agent Factory data layer. Every method that touches organization data takes `org_id` and filters by it."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS factory_orgs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    industry TEXT NOT NULL DEFAULT '',
    size_range TEXT NOT NULL DEFAULT '',
    goals TEXT NOT NULL DEFAULT '',
    constraints TEXT NOT NULL DEFAULT '',
    monthly_call_budget INTEGER NOT NULL,
    settings TEXT,
    consent_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS factory_documents (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    ext TEXT NOT NULL,
    size INTEGER NOT NULL,
    checksum TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL CHECK (status IN ('queued','processing','ready','failed')),
    error TEXT,
    chars INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    metadata TEXT,
    created_at TEXT NOT NULL,
    processed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_fdocs_org ON factory_documents(org_id, created_at);
CREATE TABLE IF NOT EXISTS factory_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    content TEXT NOT NULL,
    location TEXT
);
CREATE INDEX IF NOT EXISTS idx_fchunks_doc ON factory_chunks(org_id, document_id, chunk_index);
CREATE TABLE IF NOT EXISTS factory_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    topic TEXT NOT NULL,
    question TEXT NOT NULL,
    origin TEXT NOT NULL CHECK (origin IN ('guided','followup')),
    answer TEXT,
    answered_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_fq_org ON factory_questions(org_id, position);
CREATE TABLE IF NOT EXISTS factory_profiles (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    profile TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft','approved')),
    created_at TEXT NOT NULL,
    approved_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_fprof_org ON factory_profiles(org_id, version);
CREATE TABLE IF NOT EXISTS factory_opportunities (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    profile_version INTEGER,
    data TEXT NOT NULL,
    ratings TEXT NOT NULL,
    score REAL NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('proposed','approved','dismissed')),
    agent_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fopp_org ON factory_opportunities(org_id, score);
CREATE TABLE IF NOT EXISTS factory_agents (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    template_id TEXT NOT NULL,
    opportunity_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('draft','testing','approved','deployed','paused','retired')),
    current_version INTEGER NOT NULL DEFAULT 1,
    deployed_version INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fagents_org ON factory_agents(org_id, created_at);
CREATE TABLE IF NOT EXISTS factory_agent_versions (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    config TEXT NOT NULL,
    locked INTEGER NOT NULL DEFAULT 0,
    eval_status TEXT NOT NULL DEFAULT 'untested' CHECK (eval_status IN ('untested','running','passed','failed')),
    last_eval_id TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    approved_at TEXT,
    UNIQUE (agent_id, version)
);
CREATE TABLE IF NOT EXISTS factory_test_cases (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('custom','security','edge')),
    mandatory INTEGER NOT NULL DEFAULT 1,
    input TEXT NOT NULL,
    checks TEXT NOT NULL,
    sandbox_documents TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ftc_agent ON factory_test_cases(org_id, agent_id);
CREATE TABLE IF NOT EXISTS factory_evals (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued','running','passed','failed','error')),
    results TEXT,
    metrics TEXT,
    evaluator_version TEXT NOT NULL,
    model TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_fevals_agent ON factory_evals(org_id, agent_id, created_at);
CREATE TABLE IF NOT EXISTS factory_runs (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('production','sandbox')),
    status TEXT NOT NULL CHECK (status IN ('queued','running','succeeded','failed','needs_review','cancelled')),
    input TEXT NOT NULL,
    output TEXT,
    trace TEXT,
    calls INTEGER NOT NULL DEFAULT 0,
    tokens_est INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    review TEXT,
    parent_run_id TEXT,
    eval_id TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_fruns_org ON factory_runs(org_id, created_at);
CREATE TABLE IF NOT EXISTS factory_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id TEXT NOT NULL,
    run_id TEXT,
    purpose TEXT NOT NULL,
    calls INTEGER NOT NULL,
    tokens_est INTEGER NOT NULL,
    occurred_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fusage_org ON factory_usage(org_id, occurred_at);
CREATE TABLE IF NOT EXISTS factory_jobs (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref_id TEXT,
    payload TEXT,
    status TEXT NOT NULL CHECK (status IN ('queued','running','done','failed')),
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fjobs_status ON factory_jobs(status, created_at);
"""

JSON_FIELDS = {"settings", "metadata", "profile", "data", "ratings", "config", "input", "checks", "sandbox_documents", "results",
               "metrics", "output", "trace", "review", "payload"}
BOOL_FIELDS = {"locked", "mandatory"}
# Columns each table may be updated through update(); anything else is a programming error.
TABLES = {
    "factory_orgs": "orgs", "factory_documents": "documents", "factory_profiles": "profiles",
    "factory_opportunities": "opportunities", "factory_agents": "agents", "factory_agent_versions": "versions",
    "factory_test_cases": "test_cases", "factory_evals": "evals", "factory_runs": "runs", "factory_jobs": "jobs",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def month_start() -> str:
    return datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()


def _row(r) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k in JSON_FIELDS & d.keys():
        d[k] = json.loads(d[k]) if d[k] else None
    for k in BOOL_FIELDS & d.keys():
        d[k] = bool(d[k])
    return d


def _enc(k: str, v: Any) -> Any:
    if k in JSON_FIELDS:
        return json.dumps(v, default=str) if v is not None else None
    if isinstance(v, bool):
        return int(v)
    return v


class FactoryStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        with connect(db_path) as conn:
            conn.executescript(SCHEMA)

    # ---------------- generic helpers (table names are constants, never user input) ----------------
    def _insert(self, table: str, **fields: Any) -> None:
        cols = list(fields)
        with connect(self.db_path) as conn:
            conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         [_enc(k, fields[k]) for k in cols])

    def _get(self, table: str, org_id: str, rid: str) -> dict | None:
        with connect(self.db_path) as conn:
            return _row(conn.execute(f"SELECT * FROM {table} WHERE id = ? AND org_id = ?", (rid, org_id)).fetchone())

    def _list(self, table: str, org_id: str, where: str = "", args: tuple = (), order: str = "created_at DESC",
              limit: int = 200) -> list[dict]:
        sql = f"SELECT * FROM {table} WHERE org_id = ?" + (f" AND {where}" if where else "") + f" ORDER BY {order} LIMIT ?"
        with connect(self.db_path) as conn:
            return [_row(r) for r in conn.execute(sql, (org_id, *args, limit)).fetchall()]  # type: ignore[misc]

    def update(self, table: str, org_id: str, rid: str, *, only_status: tuple[str, ...] = (), **fields: Any) -> bool:
        """Update a row of this organization; with `only_status`, only if it is currently in one of those states."""
        if table not in TABLES:
            raise ValueError(table)
        cols = [f"{k} = ?" for k in fields]
        vals = [_enc(k, v) for k, v in fields.items()]
        if table == "factory_orgs":
            if rid != org_id:
                return False
            where, vals = "id = ?", vals + [rid]
        else:
            where, vals = "id = ? AND org_id = ?", vals + [rid, org_id]
        if only_status:
            where += f" AND status IN ({', '.join('?' * len(only_status))})"
            vals += list(only_status)
        with connect(self.db_path) as conn:
            return conn.execute(f"UPDATE {table} SET {', '.join(cols)} WHERE {where}", vals).rowcount > 0

    # ---------------- organizations ----------------
    def create_org(self, name: str, industry: str, size_range: str, goals: str, constraints: str, budget: int) -> dict:
        oid, t = uuid.uuid4().hex, now()
        self._insert("factory_orgs", id=oid, name=name, industry=industry, size_range=size_range, goals=goals,
                     constraints=constraints, monthly_call_budget=budget, consent_at=t, created_at=t, updated_at=t)
        return self.org(oid)  # type: ignore[return-value]

    def org(self, org_id: str) -> dict | None:
        with connect(self.db_path) as conn:
            return _row(conn.execute("SELECT * FROM factory_orgs WHERE id = ?", (org_id,)).fetchone())

    def orgs(self) -> list[dict]:
        with connect(self.db_path) as conn:
            return [_row(r) for r in conn.execute("SELECT * FROM factory_orgs ORDER BY created_at DESC").fetchall()]  # type: ignore[misc]

    def update_org(self, org_id: str, **fields: Any) -> bool:
        return self.update("factory_orgs", org_id, org_id, updated_at=now(), **fields)

    def delete_org(self, org_id: str) -> None:
        """Deletes the organization and everything derived from it (chunks, profiles, agents, runs, usage, jobs)."""
        with connect(self.db_path) as conn:
            for table in ("factory_chunks", "factory_documents", "factory_questions", "factory_profiles",
                          "factory_opportunities", "factory_agent_versions", "factory_test_cases", "factory_evals",
                          "factory_runs", "factory_usage", "factory_jobs", "factory_agents"):
                conn.execute(f"DELETE FROM {table} WHERE org_id = ?", (org_id,))
            conn.execute("DELETE FROM factory_orgs WHERE id = ?", (org_id,))

    # ---------------- documents & chunks ----------------
    def add_document(self, org_id: str, filename: str, ext: str, size: int, checksum: str, version: int) -> dict:
        did = uuid.uuid4().hex
        self._insert("factory_documents", id=did, org_id=org_id, filename=filename, ext=ext, size=size,
                     checksum=checksum, version=version, status="queued", created_at=now())
        return self.document(org_id, did)  # type: ignore[return-value]

    def document(self, org_id: str, doc_id: str) -> dict | None:
        return self._get("factory_documents", org_id, doc_id)

    def documents(self, org_id: str, status: str | None = None) -> list[dict]:
        return self._list("factory_documents", org_id, "status = ?" if status else "", (status,) if status else ())

    def latest_version(self, org_id: str, filename: str) -> int:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT MAX(version) FROM factory_documents WHERE org_id = ? AND filename = ?",
                             (org_id, filename)).fetchone()
        return r[0] or 0

    def replace_chunks(self, org_id: str, doc_id: str, chunks: list[tuple[str, str]]) -> None:
        with connect(self.db_path) as conn:
            conn.execute("DELETE FROM factory_chunks WHERE org_id = ? AND document_id = ?", (org_id, doc_id))
            conn.executemany("INSERT INTO factory_chunks (org_id, document_id, chunk_index, content, location)"
                             " VALUES (?,?,?,?,?)", [(org_id, doc_id, i, c, loc) for i, (c, loc) in enumerate(chunks)])

    def chunks(self, org_id: str, doc_ids: list[str] | None = None, limit: int = 20000) -> list[dict]:
        sql = ("SELECT c.document_id, c.chunk_index, c.content, c.location, d.filename FROM factory_chunks c"
               " JOIN factory_documents d ON d.id = c.document_id AND d.org_id = c.org_id"
               " WHERE c.org_id = ? AND d.status = 'ready'")
        args: list[Any] = [org_id]
        if doc_ids is not None:
            if not doc_ids:
                return []
            sql += f" AND c.document_id IN ({', '.join('?' * len(doc_ids))})"
            args += doc_ids
        sql += " ORDER BY d.created_at, c.chunk_index LIMIT ?"
        with connect(self.db_path) as conn:
            return [dict(r) for r in conn.execute(sql, (*args, limit)).fetchall()]

    def delete_document(self, org_id: str, doc_id: str) -> bool:
        with connect(self.db_path) as conn:
            conn.execute("DELETE FROM factory_chunks WHERE org_id = ? AND document_id = ?", (org_id, doc_id))
            return conn.execute("DELETE FROM factory_documents WHERE org_id = ? AND id = ?", (org_id, doc_id)).rowcount > 0

    # ---------------- discovery questions ----------------
    def questions(self, org_id: str) -> list[dict]:
        with connect(self.db_path) as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM factory_questions WHERE org_id = ? ORDER BY position",
                                                  (org_id,)).fetchall()]

    def add_question(self, org_id: str, topic: str, question: str, origin: str) -> None:
        with connect(self.db_path) as conn:
            pos = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM factory_questions WHERE org_id = ?",
                               (org_id,)).fetchone()[0]
            conn.execute("INSERT INTO factory_questions (org_id, position, topic, question, origin) VALUES (?,?,?,?,?)",
                         (org_id, pos, topic, question, origin))

    def answer(self, org_id: str, qid: int, answer: str | None) -> bool:
        with connect(self.db_path) as conn:
            return conn.execute("UPDATE factory_questions SET answer = ?, answered_at = ? WHERE id = ? AND org_id = ?",
                                (answer, now() if answer else None, qid, org_id)).rowcount > 0

    # ---------------- business profile (versioned) ----------------
    def add_profile(self, org_id: str, profile: dict) -> dict:
        with connect(self.db_path) as conn:
            v = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM factory_profiles WHERE org_id = ?",
                             (org_id,)).fetchone()[0]
        pid = uuid.uuid4().hex
        self._insert("factory_profiles", id=pid, org_id=org_id, version=v, profile=profile, status="draft",
                     created_at=now())
        return self._get("factory_profiles", org_id, pid)  # type: ignore[return-value]

    def profile(self, org_id: str, approved_only: bool = False) -> dict | None:
        rows = self._list("factory_profiles", org_id, "status = 'approved'" if approved_only else "", order="version DESC",
                          limit=1)
        return rows[0] if rows else None

    def profiles(self, org_id: str) -> list[dict]:
        return self._list("factory_profiles", org_id, order="version DESC", limit=50)

    # ---------------- opportunities ----------------
    def add_opportunity(self, org_id: str, profile_version: int | None, data: dict, ratings: dict, score: float) -> dict:
        oid, t = uuid.uuid4().hex, now()
        self._insert("factory_opportunities", id=oid, org_id=org_id, profile_version=profile_version, data=data,
                     ratings=ratings, score=score, status="proposed", created_at=t, updated_at=t)
        return self.opportunity(org_id, oid)  # type: ignore[return-value]

    def opportunity(self, org_id: str, opp_id: str) -> dict | None:
        return self._get("factory_opportunities", org_id, opp_id)

    def opportunities(self, org_id: str) -> list[dict]:
        return self._list("factory_opportunities", org_id, order="status = 'dismissed', score DESC")

    def clear_proposed_opportunities(self, org_id: str) -> None:
        with connect(self.db_path) as conn:
            conn.execute("DELETE FROM factory_opportunities WHERE org_id = ? AND status = 'proposed'", (org_id,))

    # ---------------- agents & versions ----------------
    def create_agent(self, org_id: str, name: str, description: str, template_id: str, config: dict,
                     opportunity_id: str | None = None) -> dict:
        aid, t = uuid.uuid4().hex, now()
        self._insert("factory_agents", id=aid, org_id=org_id, name=name, description=description,
                     template_id=template_id, opportunity_id=opportunity_id, status="draft", current_version=1,
                     created_at=t, updated_at=t)
        self._insert("factory_agent_versions", id=uuid.uuid4().hex, org_id=org_id, agent_id=aid, version=1,
                     config=config, created_at=t)
        return self.agent(org_id, aid)  # type: ignore[return-value]

    def agent(self, org_id: str, agent_id: str) -> dict | None:
        return self._get("factory_agents", org_id, agent_id)

    def agents(self, org_id: str, status: str | None = None) -> list[dict]:
        return self._list("factory_agents", org_id, "status = ?" if status else "", (status,) if status else ())

    def agent_by_name(self, org_id: str | None, name: str) -> dict | None:
        with connect(self.db_path) as conn:
            sql, args = "SELECT * FROM factory_agents WHERE lower(name) = lower(?)", [name]
            if org_id:
                sql += " AND org_id = ?"
                args.append(org_id)
            return _row(conn.execute(sql + " ORDER BY created_at DESC", args).fetchone())

    def find_agent(self, agent_id: str) -> dict | None:
        """Look an agent up by id alone (used to label approval cards). Callers re-check the organization."""
        with connect(self.db_path) as conn:
            return _row(conn.execute("SELECT * FROM factory_agents WHERE id = ?", (agent_id,)).fetchone())

    def update_agent(self, org_id: str, agent_id: str, **fields: Any) -> bool:
        return self.update("factory_agents", org_id, agent_id, updated_at=now(), **fields)

    def version(self, org_id: str, agent_id: str, version: int) -> dict | None:
        with connect(self.db_path) as conn:
            return _row(conn.execute("SELECT * FROM factory_agent_versions WHERE org_id = ? AND agent_id = ? AND version = ?",
                                     (org_id, agent_id, version)).fetchone())

    def versions(self, org_id: str, agent_id: str) -> list[dict]:
        return self._list("factory_agent_versions", org_id, "agent_id = ?", (agent_id,), order="version DESC")

    def add_version(self, org_id: str, agent_id: str, config: dict, note: str | None = None) -> dict:
        with connect(self.db_path) as conn:
            v = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM factory_agent_versions WHERE org_id = ? AND agent_id = ?",
                             (org_id, agent_id)).fetchone()[0]
        self._insert("factory_agent_versions", id=uuid.uuid4().hex, org_id=org_id, agent_id=agent_id, version=v,
                     config=config, note=note, created_at=now())
        self.update_agent(org_id, agent_id, current_version=v)
        return self.version(org_id, agent_id, v)  # type: ignore[return-value]

    def update_version(self, org_id: str, agent_id: str, version: int, **fields: Any) -> bool:
        v = self.version(org_id, agent_id, version)
        return bool(v) and self.update("factory_agent_versions", org_id, v["id"], **fields)

    # ---------------- test cases ----------------
    def add_test_case(self, org_id: str, agent_id: str, name: str, kind: str, mandatory: bool, input: dict,
                      checks: list[dict], sandbox_documents: list[dict] | None = None) -> dict:
        tid = uuid.uuid4().hex
        self._insert("factory_test_cases", id=tid, org_id=org_id, agent_id=agent_id, name=name, kind=kind,
                     mandatory=mandatory, input=input, checks=checks, sandbox_documents=sandbox_documents,
                     created_at=now())
        return self._get("factory_test_cases", org_id, tid)  # type: ignore[return-value]

    def test_cases(self, org_id: str, agent_id: str) -> list[dict]:
        return self._list("factory_test_cases", org_id, "agent_id = ?", (agent_id,), order="kind, created_at")

    def delete_test_case(self, org_id: str, agent_id: str, tid: str) -> bool:
        with connect(self.db_path) as conn:
            return conn.execute("DELETE FROM factory_test_cases WHERE id = ? AND org_id = ? AND agent_id = ? AND kind != 'security'",
                                (tid, org_id, agent_id)).rowcount > 0

    # ---------------- evaluations ----------------
    def add_eval(self, org_id: str, agent_id: str, version: int, evaluator_version: str, model: str | None) -> dict:
        eid = uuid.uuid4().hex
        self._insert("factory_evals", id=eid, org_id=org_id, agent_id=agent_id, version=version, status="queued",
                     evaluator_version=evaluator_version, model=model, created_at=now())
        return self.eval(org_id, eid)  # type: ignore[return-value]

    def eval(self, org_id: str, eval_id: str) -> dict | None:
        return self._get("factory_evals", org_id, eval_id)

    def evals(self, org_id: str, agent_id: str) -> list[dict]:
        return self._list("factory_evals", org_id, "agent_id = ?", (agent_id,), limit=50)

    # ---------------- runs ----------------
    def add_run(self, org_id: str, agent_id: str, version: int, mode: str, input: dict,
                parent_run_id: str | None = None, eval_id: str | None = None, status: str = "queued") -> dict:
        rid = uuid.uuid4().hex
        self._insert("factory_runs", id=rid, org_id=org_id, agent_id=agent_id, version=version, mode=mode,
                     status=status, input=input, parent_run_id=parent_run_id, eval_id=eval_id, created_at=now())
        return self.run(org_id, rid)  # type: ignore[return-value]

    def run(self, org_id: str, run_id: str) -> dict | None:
        return self._get("factory_runs", org_id, run_id)

    def runs(self, org_id: str, agent_id: str | None = None, status: str | None = None, mode: str | None = "production",
             limit: int = 100) -> list[dict]:
        where, args = [], []
        for col, val in (("agent_id", agent_id), ("status", status), ("mode", mode)):
            if val:
                where.append(f"{col} = ?")
                args.append(val)
        return self._list("factory_runs", org_id, " AND ".join(where), tuple(args), limit=limit)

    def update_run(self, org_id: str, run_id: str, **fields: Any) -> bool:
        only = fields.pop("only_status", ())
        return self.update("factory_runs", org_id, run_id, only_status=only, **fields)

    # ---------------- usage ----------------
    def add_usage(self, org_id: str, purpose: str, calls: int, tokens_est: int, run_id: str | None = None) -> None:
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO factory_usage (org_id, run_id, purpose, calls, tokens_est, occurred_at) VALUES (?,?,?,?,?,?)",
                         (org_id, run_id, purpose, calls, tokens_est, now()))

    def usage(self, org_id: str, since: str | None = None) -> dict:
        since = since or month_start()
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT purpose, SUM(calls) AS calls, SUM(tokens_est) AS tokens FROM factory_usage"
                                " WHERE org_id = ? AND occurred_at >= ? GROUP BY purpose", (org_id, since)).fetchall()
        by = {r["purpose"]: {"calls": r["calls"], "tokens_est": r["tokens"]} for r in rows}
        return {"since": since, "calls": sum(v["calls"] for v in by.values()),
                "tokens_est": sum(v["tokens_est"] for v in by.values()), "by_purpose": by}

    # ---------------- jobs (durable background work) ----------------
    def add_job(self, org_id: str, kind: str, ref_id: str | None = None, payload: dict | None = None) -> dict:
        jid, t = uuid.uuid4().hex, now()
        self._insert("factory_jobs", id=jid, org_id=org_id, kind=kind, ref_id=ref_id, payload=payload, status="queued",
                     created_at=t, updated_at=t)
        return self.job(org_id, jid)  # type: ignore[return-value]

    def job(self, org_id: str, job_id: str) -> dict | None:
        return self._get("factory_jobs", org_id, job_id)

    def jobs(self, org_id: str, limit: int = 20) -> list[dict]:
        return self._list("factory_jobs", org_id, limit=limit)

    def unfinished_jobs(self) -> list[dict]:
        with connect(self.db_path) as conn:
            return [_row(r) for r in conn.execute("SELECT * FROM factory_jobs WHERE status IN ('queued','running')"
                                                  " ORDER BY created_at").fetchall()]  # type: ignore[misc]

    def active_job(self, org_id: str, kind: str, ref_id: str | None = None) -> dict | None:
        rows = self._list("factory_jobs", org_id, "kind = ? AND status IN ('queued','running')" +
                          (" AND ref_id = ?" if ref_id else ""), (kind, ref_id) if ref_id else (kind,), limit=1)
        return rows[0] if rows else None

    def set_job(self, org_id: str, job_id: str, status: str, error: str | None = None) -> None:
        self.update("factory_jobs", org_id, job_id, status=status, error=error, updated_at=now())
