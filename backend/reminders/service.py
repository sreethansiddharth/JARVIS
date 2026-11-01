"""Reminders (v1.13). JARVIS can only PROPOSE a reminder (an approval card: "Remind you: DSA viva - Thu 30 Oct, 09:00");
it exists once you approve it. When it is due, JARVIS tells you: a message in chat, a spoken alert in any open
dashboard, and the PC speakers if no dashboard is open on this PC.
"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from ..core.db import connect
from ..security.policy import Classification
from ..tools.registry import Prepared, Tool, ToolContext, ToolError

SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    text TEXT NOT NULL,
    source TEXT,
    status TEXT NOT NULL CHECK (status IN ('scheduled','done','cancelled'))
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(status, due_at);
"""
MAX_TEXT = 300
MAX_AHEAD_DAYS = 730


def _now() -> datetime:
    return datetime.now().astimezone()


def parse_when(raw: str, now: datetime | None = None) -> datetime:
    """'2026-10-30T09:00' (local time) or '2026-10-30' (09:00 that day). Must be in the future, within 2 years."""
    now = now or _now()
    raw = str(raw or "").strip()
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        raise ToolError("Give the time as YYYY-MM-DDTHH:MM (local time), e.g. 2026-10-30T09:00.") from None
    if len(raw) == 10:  # a date only: remind at 09:00
        dt = dt.replace(hour=9, minute=0)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=now.tzinfo)
    if dt <= now:
        raise ToolError("That time is already past. Pick a time in the future.")
    if dt > now + timedelta(days=MAX_AHEAD_DAYS):
        raise ToolError("Reminders can be at most 2 years ahead.")
    return dt


def nice(dt: datetime) -> str:
    return dt.strftime("%a %d %b %Y, %H:%M")


class Reminders:
    def __init__(self, db_path: Path, logger, hub=None, on_due: Callable[[dict], None] | None = None,
                 clock: Callable[[], datetime] = _now) -> None:
        self.db_path, self.logger, self.hub, self.on_due, self.clock = db_path, logger, hub, on_due, clock
        self._stop = threading.Event()
        with connect(db_path) as conn:
            conn.executescript(SCHEMA)

    def add(self, text: str, due: datetime, source: str = "") -> dict:
        rid = uuid.uuid4().hex[:12]
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO reminders (id, created_at, due_at, text, source, status) VALUES (?,?,?,?,?,'scheduled')",
                         (rid, datetime.now(timezone.utc).isoformat(), due.isoformat(), text, source[:200]))
        self.logger.log("reminder_added", f"Reminder set for {nice(due)}", reminder_id=rid)
        return self.get(rid)  # type: ignore[return-value]

    def get(self, rid: str) -> dict | None:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM reminders WHERE id = ?", (rid,)).fetchone()
        return dict(r) if r else None

    def list(self, include_done: bool = False) -> list[dict]:
        sql = "SELECT * FROM reminders" + ("" if include_done else " WHERE status = 'scheduled'") + " ORDER BY due_at"
        with connect(self.db_path) as conn:
            return [dict(r) for r in conn.execute(sql)]

    def cancel(self, rid: str) -> dict:
        with connect(self.db_path) as conn:
            n = conn.execute("UPDATE reminders SET status='cancelled' WHERE id=? AND status='scheduled'", (rid,)).rowcount
        if not n:
            raise ToolError("No such scheduled reminder.")
        self.logger.log("reminder_cancelled", "Reminder cancelled", reminder_id=rid)
        return self.get(rid)  # type: ignore[return-value]

    def due_today(self) -> list[dict]:
        end = self.clock().replace(hour=23, minute=59, second=59)
        return [r for r in self.list() if datetime.fromisoformat(r["due_at"]) <= end]

    # ---- firing ----
    def tick(self) -> int:
        now = self.clock()
        fired = 0
        for r in self.list():
            if datetime.fromisoformat(r["due_at"]) > now:
                continue
            with connect(self.db_path) as conn:
                if not conn.execute("UPDATE reminders SET status='done' WHERE id=? AND status='scheduled'", (r["id"],)).rowcount:
                    continue
            fired += 1
            self.logger.log("reminder_due", f"Reminder: {r['text'][:120]}", reminder_id=r["id"])
            if self.on_due:
                try:
                    self.on_due(r)
                except Exception:  # noqa: BLE001 - one failed alert must not stop the others
                    pass
        return fired

    def start(self, every: float = 20) -> None:
        def loop():
            while not self._stop.wait(every):
                try:
                    self.tick()
                except Exception:  # noqa: BLE001
                    pass

        threading.Thread(target=loop, daemon=True, name="reminders").start()

    def stop(self) -> None:
        self._stop.set()


def make_tools(rem: Reminders) -> list[Tool]:
    def prepare_add(ctx: ToolContext, text: str, when: str, source: str = "") -> Prepared:
        due = parse_when(when)
        text = " ".join(text.split())[:MAX_TEXT]
        if not text:
            raise ToolError("Say what the reminder is about.")
        src = f" (from {' '.join(source.split())[:80]})" if source.strip() else ""
        return Prepared(op="add_reminder", summary=f"Remind you: \"{text}\" on {nice(due)}{src}", paths=[],
                        preview=None, classification=Classification(1, "safe", None, ["adds a reminder"]))

    def add(ctx: ToolContext, text: str, when: str, source: str = "") -> dict:
        r = rem.add(" ".join(text.split())[:MAX_TEXT], parse_when(when), source)
        return {"reminder_id": r["id"], "due": nice(datetime.fromisoformat(r["due_at"]))}

    def list_reminders(ctx: ToolContext) -> dict:
        return {"reminders": [{"id": r["id"], "text": r["text"], "due": nice(datetime.fromisoformat(r["due_at"]))}
                              for r in rem.list()], "now": nice(_now())}

    def prepare_cancel(ctx: ToolContext, reminder_id: str) -> Prepared:
        r = rem.get(reminder_id)
        if r is None or r["status"] != "scheduled":
            raise ToolError("No such scheduled reminder.")
        return Prepared(op="cancel_reminder", summary=f"Cancel the reminder \"{r['text'][:100]}\" "
                        f"({nice(datetime.fromisoformat(r['due_at']))})", paths=[],
                        classification=Classification(1, "safe", None, ["cancels a reminder"]))

    def cancel(ctx: ToolContext, reminder_id: str) -> dict:
        rem.cancel(reminder_id)
        return {"cancelled": reminder_id}

    return [
        Tool(name="add_reminder",
             description="Propose a reminder (an approval card; it exists only after the user approves). `when` is "
                         "LOCAL time as YYYY-MM-DDTHH:MM (or YYYY-MM-DD for 09:00). For an event, a reminder the day "
                         "before or a few hours before is usually most useful. One call per reminder. `source` = where "
                         "the date came from (e.g. 'WhatsApp: CSE 2nd year').",
             parameters={"type": "object", "properties": {
                 "text": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT},
                 "when": {"type": "string", "minLength": 10, "maxLength": 25},
                 "source": {"type": "string", "maxLength": 200}},
                 "required": ["text", "when"], "additionalProperties": False},
             risk="write", handler=add, prepare=prepare_add),
        Tool(name="list_reminders", description="List the user's scheduled reminders.",
             parameters={"type": "object", "properties": {}, "additionalProperties": False},
             risk="read", handler=list_reminders),
        Tool(name="cancel_reminder", description="Propose cancelling a scheduled reminder (approval card).",
             parameters={"type": "object", "properties": {"reminder_id": {"type": "string", "pattern": "^[0-9a-f]{12}$"}},
                         "required": ["reminder_id"], "additionalProperties": False},
             risk="write", handler=cancel, prepare=prepare_cancel),
    ]
