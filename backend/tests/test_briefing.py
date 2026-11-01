"""v1.10 briefing: a code-built greeting (no AI call) from approvals, Claude Code and Gmail deadlines."""
from datetime import datetime

from backend.core.agent import SYSTEM_PROMPT
from backend.core.briefing import Briefing

from .conftest import TOKEN

H = {"Authorization": f"Bearer {TOKEN}"}


class Approvals:
    def __init__(self, n):
        self.n = n

    def list(self, status):
        return [{}] * self.n


class Gmail:
    def __init__(self):
        self.calls = 0

    def status(self):
        return {"connected": True}

    def deadlines(self, days):
        self.calls += 1
        return {"emails": [{"subject": "DSA Lab 3", "lines": ["Submit Lab 3 by 30 Oct 2026."]}]}


def at(hour):
    return lambda: datetime(2026, 10, 27, hour, 0)


def test_all_quiet():
    b = Briefing("Sreethan", Approvals(0), clock=at(9)).build()
    assert b["text"] == "Good morning, Sreethan. All quiet on my end: nothing needs you right now."
    assert b["items"] == []


def test_lists_what_needs_you_and_caches_gmail():
    g = Gmail()
    br = Briefing("Sreethan", Approvals(2), gmail=g, clock=at(19))
    b = br.build()
    assert b["text"].startswith("Good evening, Sreethan. Here's where things stand: Two approvals waiting for your tap.")
    assert "One email in your inbox mentions a deadline: Submit" in b["text"] and "Submit Lab 3 by 30 Oct 2026" in b["text"]
    br.build()
    assert g.calls == 1  # cached, not fetched on every open
    assert Briefing("Sreethan", Approvals(1), clock=at(2)).build()["text"] == \
        "Burning the midnight oil, Sreethan. Heads up: one approval waiting for your tap."


def test_endpoint_needs_auth_and_uses_the_name(client):
    assert client.get("/api/briefing").status_code == 401
    b = client.get("/api/briefing", headers=H).json()
    assert ", sir." in b["text"] and b["name"] == "sir"


def test_personality_in_prompt():
    assert "Karen" in SYSTEM_PROMPT and 'address the user as "sir"' in SYSTEM_PROMPT
    assert "Character never bends the rules below" in SYSTEM_PROMPT
