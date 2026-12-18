"""Risk tiers and approval modes (spec section 5.5). Assigned by code only - never by the model.

Tier 1  new folder / new file inside a project folder          -> batch
Tier 2  modify an existing file inside a project folder        -> batch (with diff)
Tier 3  everything else: delete, move, rename, outside project folders, protected locations,
        sensitive folders, sensitive content, anything unclear -> safe (one approval each)

A "project folder" is a top-level folder of the workspace. Anything directly in the workspace root
(other than creating a new top-level folder) is outside a project folder.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

MAX_BATCH_ACTIONS = 50
MEMORY_OPS = ('remember', 'forget')
TASK_OPS = ('start_tasks',)  # v1.7: starting a Task Crew list (each change its agents make is approved on its own)
PC_OPS = ('open_app', 'open_website', 'open_folder')  # opening things on this laptop: always Tier 3, one approval each
MESSAGE_OPS = ('send_message',)  # sending to another person: always Tier 3 / Safe mode, never auto-approved
# Project-scoped operations that need no per-file depth rule. git_init/create_project are Tier 1 (new things in
# a project); git add/commit are Tier 2 (changes inside a project repo).
PROJECT_OPS = {'create_project': 1, 'git_init': 1, 'git_add': 2, 'git_commit': 2, 'install': 2}

# ---- sensitive content -----------------------------------------------------------------------

_CONTENT_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("api key", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
    ("api key", re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}")),
    ("api key", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("api key", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("api key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("token", re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=\-]{16,}")),
    ("token", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("credential", re.compile(
        r"(?i)\b(api[_-]?key|secret|token|password|passwd|pwd)\b[\"']?\s*[:=]\s*[\"']?[^\s\"',;]{4,}")),
    ("credential", re.compile(r"(?i)\b(password|passcode|passwd|pin|secret|otp)(?:\s*[:=]|\s+(?:is|was)\b)\s*[\"']?\S{3,}")),
    ("government id", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),                       # US SSN
    ("government id", re.compile(r"(?<!\d)(?<!\d\s)\d{4}\s\d{4}\s\d{4}(?!\d)(?!\s\d{4})")),             # Aadhaar
    ("government id", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),                       # Indian PAN
    ("email address", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("phone number", re.compile(r"(?<![\d.])\+\d{1,3}(?:[\s.-]?\(?\d\)?){8,12}(?!\d)")),
    ("phone number", re.compile(r"(?<![\d.])\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)")),
    ("phone number", re.compile(r"(?<![\d.])[6-9]\d{9}(?!\d)")),                     # Indian mobile
    ("medical or financial detail", re.compile(
        r"(?i)\b(diagnosis|prescription|medical record|patient id|bank account|account number|routing number|"
        r"ifsc|cvv|card number|salary slip|iban)\b")),
]
_CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def find_sensitive(text: str | None) -> list[str]:
    """Labels of sensitive patterns found in text (labels only - never the matched values)."""
    if not text:
        return []
    found: list[str] = []
    for label, pat in _CONTENT_PATTERNS:
        if pat.search(text) and label not in found:
            found.append(label)
    for m in _CARD_CANDIDATE.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            found.append("card number")
            break
    return found


# ---- protected paths ---------------------------------------------------------------------------

_PROTECTED_TOP_LEVEL = {"data", "memory"}
_CREDENTIAL_SUFFIXES = {".pem", ".key", ".pfx", ".p12", ".ppk", ".kdbx", ".keystore", ".jks"}
_CREDENTIAL_NAMES = {"id_rsa", "id_ed25519", "id_ecdsa", ".npmrc", ".pypirc", ".netrc", ".git-credentials"}
_CREDENTIAL_WORDS = re.compile(r"(?i)(credential|secret|passw(or)?d|api[_-]?key|private[_-]?key|\btoken)")


def _is_credential_name(name: str) -> bool:
    low = name.lower()
    return (low == ".env" or low.startswith(".env.") or low in _CREDENTIAL_NAMES
            or Path(low).suffix in _CREDENTIAL_SUFFIXES or bool(_CREDENTIAL_WORDS.search(low)))


# ---- classification ----------------------------------------------------------------------------

@dataclass
class Classification:
    tier: int
    mode: str  # "batch" | "safe"
    project: str | None
    reasons: list[str] = field(default_factory=list)


def classify(prepared, workspace: Path, sensitive_folders: Iterable[Path] = (),
             protected_roots: Iterable[Path] = ()) -> Classification:
    """`prepared` is a tools.registry.Prepared (op, paths, content). Unclear -> higher tier."""
    workspace = Path(workspace).resolve()
    sensitive = [Path(p).resolve() for p in sensitive_folders]
    # Only roots that live INSIDE the workspace matter; a root that merely contains it must not taint everything.
    protected = [r for r in (Path(p).resolve() for p in protected_roots) if workspace in r.parents]
    reasons: list[str] = []
    tier = 1
    project: str | None = None

    def bump(level: int, why: str) -> None:
        nonlocal tier
        tier = max(tier, level)
        if level >= 3:
            reasons.append(why)

    op = prepared.op
    if op in MEMORY_OPS:
        bump(3, "changes long-term memory")
    elif op in MESSAGE_OPS:
        bump(3, "sends a message to another person")
    elif op in PC_OPS:
        bump(3, "opens something on this PC")
    elif op in TASK_OPS:
        tier = 2  # memory writes are always Safe mode: one approval each
    elif op in ("delete", "move", "rename", "merge"):
        bump(3, f"{op} of existing data")
    elif op not in ("create_folder", "create_file", "modify_file", *PROJECT_OPS):
        bump(3, "unrecognised operation")
    if op in PROJECT_OPS:
        tier = max(tier, PROJECT_OPS[op])

    if not prepared.paths and op not in MEMORY_OPS and op not in MESSAGE_OPS and op not in TASK_OPS and op not in PC_OPS:
        bump(3, "no target path")

    for raw in (prepared.paths if op not in PC_OPS else ()):  # PC actions: already Tier 3, folder checked by the tool
        p = Path(raw).resolve()
        try:
            rel = p.relative_to(workspace)
        except ValueError:
            bump(3, "outside the workspace")
            continue
        parts = rel.parts
        if not parts:
            bump(3, "the workspace root itself")
            continue
        if project is None:
            project = parts[0]
        elif project != parts[0]:
            bump(3, "spans more than one project folder")

        depth = len(parts)
        if op == "create_folder" or op in PROJECT_OPS:
            pass  # a new top-level folder / project-scoped operation: the project folder itself is fine
        elif depth < 2:
            bump(3, "outside project folders")
        if op == "modify_file" and tier < 3:
            tier = max(tier, 2)

        if parts[0].lower() in _PROTECTED_TOP_LEVEL:
            bump(3, f"protected location '{parts[0]}/'")
        if any(_is_credential_name(part) for part in parts):
            bump(3, "credential or key file")
        if any(p == r or r in p.parents for r in protected):
            bump(3, "JARVIS data or log directory")
        if any(p == s or s in p.parents for s in sensitive):
            bump(3, "inside a folder marked sensitive")

    labels = find_sensitive(getattr(prepared, "content", None))
    if labels:
        bump(3, "sensitive content: " + ", ".join(labels))
    if prepared.op == "rename" or prepared.op == "move":
        for raw in prepared.paths:
            if _is_credential_name(Path(raw).name):
                bump(3, "credential or key file")

    mode = "batch" if tier < 3 and project is not None else "safe"
    return Classification(tier=tier, mode=mode, project=project, reasons=reasons)


# ---- Project Builder: whitelist of check commands (v1.4, R1.4.4) -----------------------------------------------
# Agents may only run the checks listed in the approved plan, and every listed check must match one of these exact
# forms. Anything else (shell syntax, other programs, other npm scripts, absolute paths, '..', options we did not
# list) is refused. The command is parsed into tokens by code and never passed to a shell.

class CheckRejected(ValueError):
    """A check command is not on the whitelist."""


_SHELL_CHARS = set(";&|<>`$\n\r(){}*?[]!\\\"'~#%^")
_TOKEN_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./=-]*$")
_PYTEST_OPTIONS = {"-q", "-x", "-v", "-vv"}
_MAXFAIL = re.compile(r"^--maxfail=\d{1,3}$")


def _safe_relative(token: str) -> bool:
    if not _TOKEN_OK.match(token) or token.startswith("/") or ":" in token:
        return False
    return ".." not in token.split("/") and not token.startswith("-")


def parse_check_command(command: str) -> list[str]:
    """Validate a plan check command and return its tokens, e.g. ["pytest", "-q"]. Raises CheckRejected.

    Allowed forms:
      pytest [-q|-x|-v|-vv|--maxfail=N] [relative/path ...]
      python -m py_compile relative/file.py [more.py ...]
      npm test
      npm run build
    """
    if not isinstance(command, str) or not command.strip():
        raise CheckRejected("Empty check command.")
    if len(command) > 200 or any(c in _SHELL_CHARS for c in command):
        raise CheckRejected(f"'{command[:60]}' is not an allowed check command (no shell syntax).")
    toks = command.split()
    head = toks[0]
    if head == "pytest":
        for t in toks[1:]:
            if t in _PYTEST_OPTIONS or _MAXFAIL.match(t):
                continue
            if not _safe_relative(t):
                raise CheckRejected(f"pytest argument '{t}' is not allowed (only -q -x -v -vv --maxfail=N and relative paths).")
        return toks
    if toks[:3] == ["python", "-m", "py_compile"]:
        files = toks[3:]
        if not files or not all(_safe_relative(f) and f.endswith(".py") for f in files):
            raise CheckRejected("py_compile needs one or more relative .py files.")
        return toks
    if toks in (["npm", "test"], ["npm", "run", "build"]):
        return toks
    raise CheckRejected(
        f"'{command}' is not on the check whitelist. Allowed: pytest, python -m py_compile <files>, npm test, "
        "npm run build.")


def is_check_allowed(command: str) -> bool:
    try:
        parse_check_command(command)
        return True
    except CheckRejected:
        return False
