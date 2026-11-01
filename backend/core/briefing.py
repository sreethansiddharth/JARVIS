"""The spoken briefing (v1.10): "Good evening, sir. Two things need you..." - like a suit AI checking in.

Built in plain code from what JARVIS already knows (approvals, Claude Code, Task Crew, Gmail deadlines). No AI model is
called, so it is instant, free, and no email text leaves the PC for it. Gmail deadlines are cached for 30 minutes so
opening the dashboard doesn't hit Gmail every time.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

GMAIL_CACHE_SECONDS = 1800
RECENT_HOURS = 12


def _greeting(hour: int) -> str:
    if 5 <= hour < 12:
        return "Good morning"
    if 12 <= hour < 17:
        return "Good afternoon"
    if 17 <= hour < 22:
        return "Good evening"
    return "Burning the midnight oil"


def _n(count: int, one: str, many: str | None = None) -> str:
    words = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}
    return f"{words.get(count, count)} {one if count == 1 else (many or one + 's')}"


class Briefing:
    def __init__(self, name: str, approvals=None, claude=None, crew=None, gmail=None, logger=None,
                 clock=lambda: datetime.now().astimezone(), reminders=None) -> None:
        self.name, self.approvals, self.claude, self.crew, self.gmail = name, approvals, claude, crew, gmail
        self.reminders = reminders
        self.logger, self.clock = logger, clock
        self._gmail_cache: tuple[float, dict | None] | None = None

    def _deadlines(self) -> dict | None:
        if self.gmail is None or not self.gmail.status().get("connected"):
            return None
        if self._gmail_cache and time.monotonic() - self._gmail_cache[0] < GMAIL_CACHE_SECONDS:
            return self._gmail_cache[1]
        try:
            data = self.gmail.deadlines(7)
        except Exception:  # noqa: BLE001 - a Gmail problem must never break the greeting
            data = None
        self._gmail_cache = (time.monotonic(), data)
        return data

    def build(self) -> dict:
        now = self.clock()
        parts: list[str] = []
        items: list[dict] = []

        pending = self.approvals.list("pending") if self.approvals else []
        if pending:
            parts.append(f"{_n(len(pending), 'approval')} waiting for your tap")
            items.append({"kind": "approvals", "count": len(pending)})

        if self.claude is not None:
            qs = self.claude.pending_questions()
            if qs:
                projects = sorted({q["project"] for q in qs})
                parts.append(f"Claude has {_n(len(qs), 'question')} for you about {', '.join(projects)}")
                items.append({"kind": "claude_questions", "count": len(qs)})
            cutoff = (datetime.now(timezone.utc) - timedelta(hours=RECENT_HOURS)).isoformat()
            sessions = self.claude.store.sessions(20)
            done = [s["name"] for s in sessions if s["status"] == "done" and (s["finished_at"] or "") >= cutoff]
            running = [s["name"] for s in sessions if s["status"] in ("running", "waiting")]
            if done:
                parts.append(f"Claude finished {', '.join(done[:3])}")
                items.append({"kind": "claude_done", "projects": done[:3]})
            if running:
                parts.append(f"Claude is still building {', '.join(running[:3])}")
                items.append({"kind": "claude_running", "projects": running[:3]})

        if self.crew is not None:
            lists = [b for b in self.crew.store.batches(10) if b["status"] == "running"]
            if lists:
                parts.append(f"{_n(len(lists), 'task list')} still running")
                items.append({"kind": "crew_running", "count": len(lists)})

        if self.reminders is not None:
            today = self.reminders.due_today()
            if today:
                bits = [f"{r['text']} at {datetime.fromisoformat(r['due_at']).strftime('%H:%M')}" for r in today[:3]]
                parts.append(f"{_n(len(today), 'reminder')} today: " + "; ".join(bits))
                items.append({"kind": "reminders_today", "count": len(today)})

        deadlines = self._deadlines()
        if deadlines and deadlines.get("emails"):
            emails = deadlines["emails"][:3]
            lines = []
            for e in emails:
                line = e["lines"][0] if e.get("lines") else e["subject"]
                lines.append(line.rstrip(" ."))
            verb = "mentions a deadline" if len(deadlines["emails"]) == 1 else "mention deadlines"
            parts.append(f"{_n(len(deadlines['emails']), 'email')} in your inbox {verb}: " + "; ".join(lines))
            items.append({"kind": "deadlines", "count": len(deadlines["emails"]),
                          "emails": [{"subject": e["subject"], "line": (e.get("lines") or [""])[0]} for e in emails]})

        hello = f"{_greeting(now.hour)}, {self.name}."
        if not parts:
            text = f"{hello} All quiet on my end: nothing needs you right now."
        elif len(parts) == 1:
            text = f"{hello} Heads up: {parts[0]}."
        else:
            text = f"{hello} Here's where things stand: " + ". ".join(p[0].upper() + p[1:] for p in parts) + "."
        return {"name": self.name, "text": text, "items": items, "generated_at": now.isoformat()}
