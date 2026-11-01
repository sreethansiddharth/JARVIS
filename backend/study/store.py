"""Study Retrieval data (v1.16): documents and their sections, in JARVIS's own SQLite database."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..core.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS study_documents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    toc_source TEXT NOT NULL CHECK (toc_source IN ('pdf','headings','generated','pages')),
    pages INTEGER NOT NULL,
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS study_sections (
    id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    level INTEGER NOT NULL,
    path_str TEXT NOT NULL,
    title TEXT NOT NULL,
    page_start INTEGER NOT NULL,
    page_end INTEGER NOT NULL,
    text TEXT NOT NULL,
    is_leaf INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_study_sections_doc ON study_sections(doc_id, position);
"""


class StudyStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        with connect(db_path) as conn:
            conn.executescript(SCHEMA)

    def save(self, name: str, path: str, toc_source: str, pages: int, sections: list[dict]) -> dict:
        """Insert a document, or REPLACE an existing one with the same path (its id is kept, old sections go)."""
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT id FROM study_documents WHERE path = ?", (path,)).fetchone()
            doc_id = row["id"] if row else uuid.uuid4().hex[:8]
            conn.execute("DELETE FROM study_sections WHERE doc_id = ?", (doc_id,))
            conn.execute("INSERT INTO study_documents (id, name, path, toc_source, pages, added_at) VALUES (?,?,?,?,?,?) "
                         "ON CONFLICT(path) DO UPDATE SET name=excluded.name, toc_source=excluded.toc_source, "
                         "pages=excluded.pages, added_at=excluded.added_at",
                         (doc_id, name, path, toc_source, pages, datetime.now(timezone.utc).isoformat()))
            conn.executemany(
                "INSERT INTO study_sections (id, doc_id, position, level, path_str, title, page_start, page_end, text, is_leaf)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                [(f"{doc_id}-{i:03d}", doc_id, i, s["level"], s["path_str"], s["title"], s["page_start"], s["page_end"],
                  s["text"], int(s["is_leaf"])) for i, s in enumerate(sections)])
        return self.document(doc_id)  # type: ignore[return-value]

    def document(self, doc_id: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT d.*, (SELECT COUNT(*) FROM study_sections s WHERE s.doc_id = d.id AND s.is_leaf = 1) "
                             "AS leaves FROM study_documents d WHERE d.id = ?", (doc_id,)).fetchone()
        return dict(r) if r else None

    def documents(self) -> list[dict]:
        with connect(self.db_path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT d.*, (SELECT COUNT(*) FROM study_sections s WHERE s.doc_id = d.id AND s.is_leaf = 1) AS leaves "
                "FROM study_documents d ORDER BY d.added_at DESC")]

    def sections(self, doc_id: str, leaves_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM study_sections WHERE doc_id = ?" + (" AND is_leaf = 1" if leaves_only else "") + " ORDER BY position"
        with connect(self.db_path) as conn:
            return [dict(r) for r in conn.execute(sql, (doc_id,))]

    def section(self, section_id: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM study_sections WHERE id = ?", (section_id,)).fetchone()
        return dict(r) if r else None

    def delete(self, doc_id: str) -> bool:
        with connect(self.db_path) as conn:
            conn.execute("DELETE FROM study_sections WHERE doc_id = ?", (doc_id,))
            return conn.execute("DELETE FROM study_documents WHERE id = ?", (doc_id,)).rowcount > 0
