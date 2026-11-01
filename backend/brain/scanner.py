"""Sensitive-content scanner for the brain. An EXTRA warning only: it will miss things, so nothing relies on it alone
(every proposal still needs your approval, and anything leaving the machine needs "I've read the exact content").

`scan` names what it found; `redact` replaces the values so they never reach logs, the audit file, the dashboard
preview (until you click reveal) or the model.
"""
from __future__ import annotations

import re

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("api_key_or_token", re.compile(
        r"\b(?:sk-[A-Za-z0-9_-]{16,}|gsk_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|ghp_[A-Za-z0-9]{30,}|"
        r"github_pat_[A-Za-z0-9_]{30,}|xox[abpr]-[A-Za-z0-9-]{10,}|ya29\.[A-Za-z0-9_-]{20,}|1//[A-Za-z0-9_-]{20,}|"
        r"GOCSPX-[A-Za-z0-9_-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)")),
    ("password", re.compile(r"(?i)\b(?:password|passwd|pwd|passcode|pin)\b\s*(?:is|:|=)\s*\S+")),
    ("otp", re.compile(r"(?i)\b(?:otp|one[- ]time (?:password|code)|verification code|security code|code)\b\D{0,20}\d{4,8}\b")),
    ("card_number", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("aadhaar", re.compile(r"\b[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}\b")),
    ("pan", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("bank_account", re.compile(r"(?i)\b(?:a/c|acct|account)(?: no\.?| number)?\s*[:#]?\s*[Xx*]*\d{6,18}\b")),
    ("ifsc", re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")),
    ("cvv", re.compile(r"(?i)\bcvv2?\b\D{0,5}\d{3,4}\b")),
]


def scan(text: str) -> list[str]:
    """Names of the kinds of sensitive data found (sorted, unique)."""
    if not text:
        return []
    return sorted({name for name, rx in PATTERNS if rx.search(text)})


def redact(text: str) -> str:
    if not text:
        return text
    for name, rx in PATTERNS:
        text = rx.sub(f"[hidden: {name.replace('_', ' ')}]", text)
    return text


def scan_value(value) -> list[str]:
    """Scan any JSON-ish value (strings inside dicts/lists too)."""
    found: set[str] = set()
    if isinstance(value, str):
        found.update(scan(value))
    elif isinstance(value, dict):
        for v in value.values():
            found.update(scan_value(v))
    elif isinstance(value, list):
        for v in value:
            found.update(scan_value(v))
    return sorted(found)


def redact_value(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: redact_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(v) for v in value]
    return value
