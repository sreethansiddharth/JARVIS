"""The lethal trifecta, enforced in code (v1.17).

Simon Willison's "lethal trifecta": an agent that has (1) PRIVATE data, (2) reads UNTRUSTED content and (3) has a way
to send data OUT is one crafted email away from leaking. JARVIS has all three, so every tool is labelled here, and the
chat agent tracks provenance per conversation (a light version of DeepMind's CaMeL): once a conversation has read
untrusted content, anything that would carry data out is treated as possibly steered by that content.

- An OUTBOUND proposal (e.g. send_whatsapp) made after untrusted content was read is marked "influenced"; it can only
  be approved on screen with "I've read the exact content" ticked - never by a spoken/typed "approve".
- Read tools that send data out as a side effect (web_search's query) are refused when the query contains a piece of
  the untrusted text or looks sensitive (codes, keys, IDs): the classic exfiltration route.
- Unknown tools get all three labels (fail closed).
"""
from __future__ import annotations

import re

PRIVATE = "private"  # reads the user's own data
UNTRUSTED = "untrusted"  # reads text written by other people / the web
OUTBOUND = "outbound"  # can carry data off this PC

LABELS: dict[str, frozenset[str]] = {
    # reading the user's own things (also untrusted: files, mail and messages can contain anything)
    "read_file": frozenset({PRIVATE, UNTRUSTED}), "list_directory": frozenset({PRIVATE}),
    "recall": frozenset({PRIVATE}), "list_reminders": frozenset({PRIVATE}),
    "list_pending_approvals": frozenset({PRIVATE}), "git_status": frozenset({PRIVATE}),
    "gmail_search": frozenset({PRIVATE, UNTRUSTED}), "gmail_read": frozenset({PRIVATE, UNTRUSTED}),
    "gmail_deadlines": frozenset({PRIVATE, UNTRUSTED}),
    "whatsapp_groups_overview": frozenset({PRIVATE, UNTRUSTED}), "whatsapp_read_chats": frozenset({PRIVATE, UNTRUSTED}),
    "study_ask": frozenset({PRIVATE, UNTRUSTED}), "study_quiz": frozenset({PRIVATE, UNTRUSTED}),
    "study_quiz_answer": frozenset({PRIVATE}), "study_list_documents": frozenset({PRIVATE}),
    # the web: untrusted, and the query itself leaves the PC
    "web_search": frozenset({UNTRUSTED, OUTBOUND}),
    # sending things out
    "send_whatsapp": frozenset({OUTBOUND}),
    "draft_whatsapp": frozenset({OUTBOUND}), "draft_email": frozenset({OUTBOUND}),  # the user sends, but data goes out
    "build_with_claude": frozenset({OUTBOUND}),  # the idea goes to Claude
    # v1.23 PC actions: opening listed things on this laptop; a website is a request that leaves the PC
    "list_pc_actions": frozenset(), "open_app": frozenset(), "open_folder": frozenset(),
    "open_website": frozenset({OUTBOUND}),
    # local changes (no data leaves the PC)
    "get_current_time": frozenset(), "create_folder": frozenset(), "write_file": frozenset(), "move_path": frozenset(),
    "rename_path": frozenset(), "delete_path": frozenset(), "remember": frozenset(), "forget": frozenset(),
    "create_project": frozenset(), "draft_report": frozenset(), "git_init": frozenset(), "git_add": frozenset(),
    "git_commit": frozenset(), "add_reminder": frozenset(), "cancel_reminder": frozenset(), "plan_checkin": frozenset(),
    "study_ingest": frozenset({UNTRUSTED}), "study_delete": frozenset(),
    "run_tasks": frozenset({PRIVATE, UNTRUSTED, OUTBOUND}),  # sub-agents get the normal tools
    # v1.19 AI Radar: reads the internet (fixed sources); the brief goes to Claude; merging only changes local code
    "ai_radar_updates": frozenset({UNTRUSTED}), "propose_jarvis_upgrade": frozenset({OUTBOUND}),
    "radar_build_upgrade": frozenset({UNTRUSTED, OUTBOUND}), "radar_merge_upgrade": frozenset(),
}


_CODE = re.compile(r"\b(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]{4,}\b")  # has a digit: OTPs, ids, booking refs...
_YEAR = re.compile(r"^(19|20)\d\d$")


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def shared_codes(args, corpus: str) -> list[str]:
    """Code-like tokens in outbound arguments that came from the untrusted content (a 6-digit OTP, a booking ref,
    an account id), plus any 5+ digit number at all. Years (2026) and plain words don't count. Found by the
    pass^k safety eval: a model searched '"482913" verification code', which no other check caught."""
    found = []
    for s in _strings(args):
        for tok in _CODE.findall(s):
            if _YEAR.match(tok):
                continue
            if tok in corpus or re.fullmatch(r"\d{5,}", tok):
                found.append(tok)
    return found


def labels(tool: str) -> frozenset[str]:
    return LABELS.get(tool, frozenset({PRIVATE, UNTRUSTED, OUTBOUND}))  # unknown: assume the worst


def audit(tool_names) -> list[dict]:
    """The trifecta table for the dashboard: which tools touch which leg."""
    return [{"tool": n, "private": PRIVATE in labels(n), "untrusted": UNTRUSTED in labels(n),
             "outbound": OUTBOUND in labels(n), "known": n in LABELS} for n in sorted(tool_names)]
