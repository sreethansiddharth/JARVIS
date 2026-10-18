"""Activity logger: JSON lines per day + SQLite mirror, with secret redaction."""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import connect

REDACTED = "[REDACTED]"

_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),                      # Google API keys
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),                      # OpenAI-style keys
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),                  # GitHub tokens
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),               # Slack tokens
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                          # AWS access key id
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=\-]{16,}"),         # Authorization header values
    re.compile(r"\b[0-9a-fA-F]{64}\b"),                           # SHA-256 digests (token hashes)
]
_KV = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd|authorization)\b(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_SENSITIVE_KEYS = re.compile(r"(?i)(api[_-]?key|token|secret|password|passwd|authorization)")


class Redactor:
    def __init__(self) -> None:
        self._literals: set[str] = set()

    def add_secret(self, value: str | None) -> None:
        """Register an exact secret value (e.g. the configured API key) to scrub wherever it appears."""
        if value and len(value) >= 8:
            self._literals.add(value)

    def text(self, s: str) -> str:
        for lit in self._literals:
            s = s.replace(lit, REDACTED)
        for p in _PATTERNS:
            s = p.sub(REDACTED, s)
        return _KV.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", s)

    def value(self, v: Any, key: str | None = None) -> Any:
        if key is not None and _SENSITIVE_KEYS.search(key) and isinstance(v, (str, bytes)) and v:
            return REDACTED
        if isinstance(v, str):
            return self.text(v)
        if isinstance(v, dict):
            return {str(k): self.value(x, str(k)) for k, x in v.items()}
        if isinstance(v, (list, tuple, set)):
            return [self.value(x) for x in v]
        if isinstance(v, (int, float, bool)) or v is None:
            return v
        return self.text(str(v))


class ActivityLogger:
    def __init__(self, log_dir: Path, db_path: Path, redactor: Redactor | None = None) -> None:
        self.log_dir = log_dir
        self.db_path = db_path
        self.redactor = redactor or Redactor()
        self._lock = threading.Lock()
        self._listeners: list = []
        self.log_dir.mkdir(parents=True, exist_ok=True)

    def add_listener(self, fn) -> None:
        """fn(entry) is called after each entry is written (already redacted). Errors are swallowed."""
        self._listeners.append(fn)

    def log(self, type: str, message: str, **data: Any) -> dict:
        now = datetime.now(timezone.utc)
        entry = {
            "ts": now.isoformat(timespec="milliseconds"),
            "type": type,
            "message": self.redactor.text(message),
            "data": self.redactor.value(data) if data else {},
        }
        line = json.dumps(entry, ensure_ascii=False, default=str)
        with self._lock:
            path = self.log_dir / f"{now:%Y-%m-%d}.jsonl"
            with path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            with connect(self.db_path) as conn:
                conn.execute(
                    "INSERT INTO activity_log (ts, type, message, data) VALUES (?,?,?,?)",
                    (entry["ts"], entry["type"], entry["message"], json.dumps(entry["data"], default=str)),
                )
        for fn in self._listeners:
            try:
                fn(entry)
            except Exception:  # noqa: BLE001 - a broken listener must never break logging
                pass
        return entry

    def recent(self, limit: int = 100, type: str | None = None) -> list[dict]:
        sql, args = "SELECT ts, type, message, data FROM activity_log", []
        if type:
            sql += " WHERE type = ?"
            args.append(type)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with connect(self.db_path) as conn:
            rows = conn.execute(sql, args).fetchall()
        return [
            {"ts": r["ts"], "type": r["type"], "message": r["message"], "data": json.loads(r["data"] or "{}")}
            for r in rows
        ]
