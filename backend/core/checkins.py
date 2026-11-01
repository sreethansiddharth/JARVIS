"""Check-ins (v1.14): JARVIS remembers to ask how things went, like a person would.

When you mention something coming up ("quiz tomorrow", "interview on Friday"), JARVIS notes a check-in with
`plan_checkin`. The next time you open JARVIS (or wake it) after that time, it asks: "Hey sir, how did the DBMS quiz
go?" - posted in chat (so your answer has context) and spoken like the briefing.

It is JARVIS's own short note (no file, message or setting changes), so it needs no approval; you can see and cancel
check-ins next to your reminders. Each one is asked once.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..tools.registry import Tool, ToolContext, ToolError
from .db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS checkins (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    about TEXT NOT NULL,
    question TEXT NOT NULL,
    ask_after TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('planned','asked','cancelled'))
);
"""
MAX_OPEN = 20
AFTER_EVENT = timedelta(hours=3)  # ask a little after the event has happened


def _now() -> datetime:
    return datetime.now().astimezone()


class Checkins:
    def __init__(self, db_path: Path, logger, clock=_now) -> None:
        self.db_path, self.logger, self.clock = db_path, logger, clock
        with connect(db_path) as conn:
            conn.executescript(SCHEMA)

    def plan(self, about: str, question: str, event_time: str) -> dict:
        """The check-in is asked from `event_time` + 3 hours: never before the thing has happened."""
        now = self.clock()
        try:
            event = datetime.fromisoformat(str(event_time).strip())
        except ValueError:
            raise ToolError("event_time must be local time YYYY-MM-DDTHH:MM.") from None
        if event.tzinfo is None:
            event = event.replace(tzinfo=now.tzinfo)
        if event < now - timedelta(hours=12) or event > now + timedelta(days=60):
            raise ToolError("event_time must be from today up to 60 days ahead.")
        when = max(event + AFTER_EVENT, now)
        about, question = " ".join(about.split())[:120], " ".join(question.split())[:200]
        if not about or not question:
            raise ToolError("Give what it is about and the question to ask.")
        if len(self.planned()) >= MAX_OPEN:
            raise ToolError("Too many open check-ins already.")
        for c in self.planned():  # the same event twice: just move it
            if c["about"].lower() == about.lower():
                with connect(self.db_path) as conn:
                    conn.execute("UPDATE checkins SET question=?, ask_after=? WHERE id=?", (question, when.isoformat(), c["id"]))
                return {**c, "question": question, "ask_after": when.isoformat()}
        cid = uuid.uuid4().hex[:12]
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO checkins (id, created_at, about, question, ask_after, status) VALUES (?,?,?,?,?,'planned')",
                         (cid, datetime.now(timezone.utc).isoformat(), about, question, when.isoformat()))
        self.logger.log("checkin_planned", f"Check-in planned: {about}", checkin_id=cid)
        return self.get(cid)  # type: ignore[return-value]

    def get(self, cid: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM checkins WHERE id = ?", (cid,)).fetchone()
        return dict(r) if r else None

    def planned(self) -> list[dict]:
        with connect(self.db_path) as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM checkins WHERE status='planned' ORDER BY ask_after")]

    def cancel(self, cid: str) -> dict:
        with connect(self.db_path) as conn:
            if not conn.execute("UPDATE checkins SET status='cancelled' WHERE id=? AND status='planned'", (cid,)).rowcount:
                raise ToolError("No such planned check-in.")
        return self.get(cid)  # type: ignore[return-value]

    def take_due(self) -> list[dict]:
        """Check-ins whose time has come, marked as asked (each is asked once)."""
        now = self.clock()
        due = []
        for c in self.planned():
            if datetime.fromisoformat(c["ask_after"]) <= now:
                with connect(self.db_path) as conn:
                    if conn.execute("UPDATE checkins SET status='asked' WHERE id=? AND status='planned'", (c["id"],)).rowcount:
                        due.append(c)
        if due:
            self.logger.log("checkin_asked", f"Asked {len(due)} check-in(s)", count=len(due))
        return due


def make_tools(ch: Checkins) -> list[Tool]:
    def plan(ctx: ToolContext, about: str, question: str, event_time: str) -> dict:
        c = ch.plan(about, question, event_time)
        return {"planned": True, "about": c["about"], "ask_after": c["ask_after"],
                "note": "Noted silently. Don't announce it unless the user asks; just keep the conversation going."}

    return [Tool(
        name="plan_checkin",
        description="Remember to check in later, like a friend would: when the user mentions something upcoming "
                    "(quiz, exam, interview, match, trip, doctor visit...), note it so next time they open JARVIS "
                    "after it you ask how it went. `event_time` = WHEN THE EVENT HAPPENS, local time YYYY-MM-DDTHH:MM "
                    "(use the dates given above; 'tomorrow morning' = tomorrow's date at 09:00 if no time was said). "
                    "JARVIS asks a few hours after that. `question` = what you'll ask, warm and specific ('How did the "
                    "DBMS quiz go? Did normalization come up?'). No approval needed.",
        parameters={"type": "object", "properties": {
            "about": {"type": "string", "minLength": 2, "maxLength": 120},
            "question": {"type": "string", "minLength": 5, "maxLength": 200},
            "event_time": {"type": "string", "minLength": 16, "maxLength": 25}},
            "required": ["about", "question", "event_time"], "additionalProperties": False},
        risk="read", handler=plan)]
