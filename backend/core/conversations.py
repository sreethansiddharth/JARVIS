"""Multiple chats (v1.15), like ChatGPT/Claude: each conversation has its own history, and different conversations can
be answering at the same time. Messages JARVIS posts by itself (reminders, check-ins, Task Crew / Claude summaries)
go to "General", the conversation everything lived in before v1.15.
"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .db import connect

MAIN = "main"
TITLE_CHARS = 48


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def title_from(text: str) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= TITLE_CHARS else t[:TITLE_CHARS].rsplit(" ", 1)[0] + "..."


class ConversationError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message, self.status = message, status


class Conversations:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._busy: set[str] = set()  # conversations with a turn in progress
        self._lock = threading.Lock()
        with connect(db_path) as conn:
            if not conn.execute("SELECT 1 FROM conversations WHERE id = ?", (MAIN,)).fetchone():
                conn.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                             (MAIN, "General", now(), now()))

    # ---- reading ----
    def list(self) -> list[dict]:
        with connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT c.*, (SELECT content FROM chat_messages m WHERE m.conversation_id = c.id AND m.role != 'event' "
                "ORDER BY m.id DESC LIMIT 1) AS last_message, (SELECT COUNT(*) FROM chat_messages m "
                "WHERE m.conversation_id = c.id) AS messages FROM conversations c ORDER BY c.updated_at DESC").fetchall()
        with self._lock:
            busy = set(self._busy)
        return [{**dict(r), "last_message": (r["last_message"] or "")[:120], "busy": r["id"] in busy} for r in rows]

    def get(self, cid: str) -> dict:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM conversations WHERE id = ?", (cid,)).fetchone()
        if r is None:
            raise ConversationError("No such chat.", 404)
        return dict(r)

    # ---- changing ----
    def create(self, title: str = "") -> dict:
        cid = uuid.uuid4().hex[:12]
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                         (cid, title_from(title) or "New chat", now(), now()))
        return self.get(cid)

    def rename(self, cid: str, title: str) -> dict:
        t = title_from(title)
        if not t:
            raise ConversationError("Give the chat a name.")
        self.get(cid)
        with connect(self.db_path) as conn:
            conn.execute("UPDATE conversations SET title = ? WHERE id = ?", (t, cid))
        return self.get(cid)

    def delete(self, cid: str) -> None:
        if cid == MAIN:
            raise ConversationError("General can't be deleted (JARVIS posts reminders and summaries there).")
        self.get(cid)
        if self.is_busy(cid):
            raise ConversationError("That chat is still answering. Try again in a moment.", 409)
        with connect(self.db_path) as conn:
            conn.execute("DELETE FROM chat_messages WHERE conversation_id = ?", (cid,))
            conn.execute("DELETE FROM conversations WHERE id = ?", (cid,))

    def touch(self, cid: str, first_user_text: str | None = None) -> None:
        """Bump to the top of the list; a "New chat" is named after its first message."""
        with connect(self.db_path) as conn:
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), cid))
            if first_user_text:
                conn.execute("UPDATE conversations SET title = ? WHERE id = ? AND title = 'New chat'",
                             (title_from(first_user_text), cid))

    # ---- one turn at a time per chat, many chats at once ----
    def begin(self, cid: str) -> None:
        with self._lock:
            if cid in self._busy:
                raise ConversationError("JARVIS is still answering in this chat. Wait for it, or use another chat.", 409)
            self._busy.add(cid)

    def end(self, cid: str) -> None:
        with self._lock:
            self._busy.discard(cid)

    def is_busy(self, cid: str) -> bool:
        with self._lock:
            return cid in self._busy
