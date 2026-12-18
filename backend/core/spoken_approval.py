"""Approve or reject by saying (or typing) it - v1.14.

This is plain CODE that looks at YOUR chat message before the AI sees it. The AI can never approve anything: it has
no approval tool, and text inside emails, WhatsApp messages, files or web pages never reaches this parser (only the
message you typed or spoke does).

Rules:
- Only short, unmistakable commands count: "approve", "yes approve it", "approve number 2", "reject", "reject the
  first one", "confirm". A sentence that merely contains the word ("what does approve mean?") is NOT a command.
- "approve" alone works only when exactly ONE card is waiting; with several, JARVIS lists them and you name one.
- High-risk cards (Tier 3: sending messages, sensitive folders, memory) need two steps: "approve" makes JARVIS read
  back exactly what will happen, then "confirm" (within 2 minutes) approves it.
- Deletes still need the name typed on screen, and brain proposals that need "I've read the exact content" still
  need that tick on screen. Batch "approve all" is not available by voice.
"""
from __future__ import annotations

import re
import time

from ..tools.pc_actions import LOCAL_ONLY_TOOLS
from .approvals import ApprovalError

CONFIRM_SECONDS = 120
ORDINALS = {"first": 1, "one": 1, "1st": 1, "second": 2, "two": 2, "2nd": 2, "third": 3, "three": 3, "3rd": 3,
            "fourth": 4, "four": 4, "4th": 4, "fifth": 5, "five": 5, "5th": 5}
_LEAD = r"(?:(?:yes|yeah|yep|ok|okay|sure|please|jarvis|go ahead|alright)[,! ]+)*"
_TAIL = r"(?:[,! ]+(?:please|jarvis|sir|thanks|thank you))*[.!]*"
_WHICH = r"(?:\s+(?:the\s+)?(?:(?:number|no\.?|#)\s*)?(?P<which>\d{1,2}|first|second|third|fourth|fifth|one|two|three|four|five|1st|2nd|3rd|4th|5th)(?:\s+one)?)?"
APPROVE = re.compile(rf"^{_LEAD}(?:approve|approved|accept|allow)(?:\s+(?:it|that|this|that one|this one))?{_WHICH}{_TAIL}$",
                     re.IGNORECASE)
REJECT = re.compile(rf"^{_LEAD}(?:reject|rejected|deny|decline|cancel|don'?t do it|no,? don'?t)(?:\s+(?:it|that|this|that one|this one))?"
                    rf"{_WHICH}{_TAIL}$", re.IGNORECASE)
CONFIRM = re.compile(rf"^{_LEAD}(?:confirm|confirmed|yes,? confirm|i confirm|confirm it|do it|send it){_TAIL}$", re.IGNORECASE)


def parse(text: str) -> tuple[str, int | None] | None:
    """('approve' | 'reject' | 'confirm', which-number or None), or None if this is not a command."""
    t = " ".join(str(text or "").split()).strip()
    if not t or len(t) > 60:
        return None
    for kind, rx in (("confirm", CONFIRM), ("approve", APPROVE), ("reject", REJECT)):
        m = rx.match(t)
        if m:
            w = m.groupdict().get("which")
            which = int(w) if w and w.isdigit() else ORDINALS.get((w or "").lower())
            return kind, which
    return None


def _describe(a: dict, n: int | None = None) -> str:
    who = f" (from {a['agent_label']})" if a.get("agent_label") else ""
    return f"{f'{n}. ' if n else ''}{a['summary']}{who}"


class SpokenApprovals:
    def __init__(self, approvals, logger) -> None:
        self.approvals, self.logger = approvals, logger
        self._awaiting: tuple[str, float] | None = None  # (action_id, deadline) for a Tier 3 "confirm"

    def handle(self, text: str, heard_while_speaking: bool = False) -> dict | None:
        """None = not a command (the AI answers normally). Otherwise {"reply": str, "records": [decided records]}.
        `heard_while_speaking`: the microphone picked this up while JARVIS's own voice was playing, so an "approve" or
        "confirm" could be JARVIS hearing itself (or a video in the room): it never counts."""
        cmd = parse(text)
        if cmd is None:
            return None
        kind, which = cmd
        if heard_while_speaking and kind in ("approve", "confirm"):
            return {"reply": "I was talking when that came in, so I won't take it as an approval. Say it again once "
                             "I've stopped, or tap Approve.", "records": []}
        if kind == "confirm" and self._awaiting is None:
            return None  # "do it" / "send it" in ordinary conversation: let the AI answer
        pending = self.approvals.list("pending")
        if kind == "confirm":
            return self._confirm(pending)
        self._awaiting = None
        if not pending:
            return {"reply": "There's nothing waiting for approval right now.", "records": []}
        if which is None and len(pending) > 1:
            items = "\n".join(_describe(a, i) for i, a in enumerate(pending, 1))
            return {"reply": f"There are {len(pending)} waiting. Which one?\n{items}\n\nSay \"{kind} number 1\", for example.",
                    "records": []}
        idx = (which or 1) - 1
        if idx < 0 or idx >= len(pending):
            return {"reply": f"There's no number {which}; {len(pending)} waiting.", "records": []}
        a = pending[idx]
        if kind == "reject":
            rec = self.approvals.reject(a["id"])
            self.logger.log("spoken_decision", "Rejected by your chat/voice command", id=a["id"], decision="rejected")
            return {"reply": None, "records": [rec]}
        # approve
        if a.get("requires_confirmation"):
            return {"reply": f"That one deletes something, so it has to be approved on screen: type "
                             f"\"{a.get('confirm_target')}\" on its card and tap Approve.", "records": []}
        if a.get("tool") in LOCAL_ONLY_TOOLS:
            return {"reply": "That one opens something on this PC, so it has to be approved on the laptop screen: "
                             "tap Approve on its card there.", "records": []}
        if a.get("influenced"):
            return {"reply": "That one was proposed after I read outside content and it would send data out, so please "
                             "check the exact content on its card and approve it there.", "records": []}
        if (a.get("brain") or {}).get("needs_content_confirm"):
            return {"reply": "That brain proposal sends data out or contains sensitive or copied text, so please check "
                             "the exact content on its card and approve it there.", "records": []}
        if a["tier"] >= 3:
            self._awaiting = (a["id"], time.monotonic() + CONFIRM_SECONDS)
            return {"reply": f"Just to be sure, this will: {a['summary']}. Say \"confirm\" to go ahead, or \"reject\".",
                    "records": []}
        return self._approve(a)

    def _confirm(self, pending: list[dict]) -> dict:
        aw, self._awaiting = self._awaiting, None
        if not aw or aw[1] < time.monotonic():
            return {"reply": "There's nothing waiting for a confirmation. Say \"approve\" first.", "records": []}
        a = next((p for p in pending if p["id"] == aw[0]), None)
        if a is None:
            return {"reply": "That approval is no longer waiting.", "records": []}
        return self._approve(a)

    def _approve(self, a: dict) -> dict:
        try:
            rec = self.approvals.approve(a["id"])
        except ApprovalError as e:
            return {"reply": f"I couldn't approve that: {e}", "records": []}
        self.logger.log("spoken_decision", "Approved by your chat/voice command", id=a["id"], decision=rec["status"])
        return {"reply": None, "records": [rec]}


def make_tools(approvals):
    """`list_pending_approvals`: so JARVIS can answer "what's that approval about?"."""
    from ..tools.registry import Tool, ToolContext

    def list_pending(ctx: ToolContext) -> dict:
        items = []
        for i, a in enumerate(approvals.list("pending"), 1):
            items.append({"number": i, "what": a["summary"], "tool": a["tool"], "tier": a["tier"],
                          "from": a.get("agent_label") or "you (chat)", "targets": a["paths"][:3],
                          "preview": (a.get("preview") or "")[:400] or None, "expires_at": a["expires_at"]})
        return {"pending": items, "how_to_decide": "The user can say 'approve' / 'reject' (or 'approve number 2' when "
                                                   "several are waiting), or tap the card."}

    return [Tool(name="list_pending_approvals",
                 description="List what is waiting for the user's approval (numbered, with what each would do). Use it "
                             "when the user asks what an approval is about or what's pending. You can't approve: the "
                             "user does that by saying 'approve' or tapping.",
                 parameters={"type": "object", "properties": {}, "additionalProperties": False},
                 risk="read", handler=list_pending)]
