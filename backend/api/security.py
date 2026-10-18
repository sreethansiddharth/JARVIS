"""Remote-access hardening (v0.5): login lockout, client IP, security headers, WebSocket origin check."""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from typing import Callable
from urllib.parse import urlparse

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}

MAX_FAILURES = 5
FAILURE_WINDOW_SECONDS = 10 * 60
BLOCK_SECONDS = 15 * 60
_MAX_TRACKED_IPS = 2000


def is_loopback(host: str | None) -> bool:
    return (host or "").strip().lower().strip("[]") in LOOPBACK_HOSTS


def client_ip(peer: str | None, forwarded_for: str | None) -> str:
    """The caller's address. X-Forwarded-For is honoured ONLY when the direct peer is this machine
    (i.e. a local reverse proxy such as `tailscale serve`); from anyone else it could be forged."""
    peer = (peer or "unknown").strip()
    if is_loopback(peer) and forwarded_for:
        first = forwarded_for.split(",")[0].strip()
        if first and len(first) <= 64 and re.fullmatch(r"[0-9A-Fa-f:.]+", first):
            return first
    return peer


class LoginGuard:
    """After MAX_FAILURES wrong tokens from one IP within the window, block that IP for BLOCK_SECONDS."""

    def __init__(self, max_failures: int = MAX_FAILURES, window: float = FAILURE_WINDOW_SECONDS,
                 block: float = BLOCK_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self.max_failures, self.window, self.block, self.clock = max_failures, window, block, clock
        self._fails: dict[str, deque[float]] = {}
        self._blocked_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def retry_after(self, ip: str) -> int:
        """Seconds until `ip` may try again (0 = not blocked)."""
        now = self.clock()
        with self._lock:
            until = self._blocked_until.get(ip)
            if until is None:
                return 0
            if now >= until:
                del self._blocked_until[ip]
                self._fails.pop(ip, None)
                return 0
            return max(1, int(until - now + 0.999))

    def record_failure(self, ip: str) -> tuple[int, bool]:
        """Returns (failures in window, True if this failure triggered a block)."""
        now = self.clock()
        with self._lock:
            if len(self._fails) > _MAX_TRACKED_IPS:  # bound memory under a spray of addresses
                for k in [k for k, q in self._fails.items() if not q or now - q[-1] > self.window]:
                    del self._fails[k]
            q = self._fails.setdefault(ip, deque())
            while q and now - q[0] > self.window:
                q.popleft()
            q.append(now)
            if len(q) >= self.max_failures:
                self._blocked_until[ip] = now + self.block
                return len(q), True
            return len(q), False

    def record_success(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)


# ---- security headers ----
_HOST_OK = re.compile(r"^[A-Za-z0-9.\-:\[\]]{1,255}$")


def content_security_policy(host: str | None) -> str:
    """Restrictive CSP. WebSocket access is limited to this server's own host."""
    connect = "'self'"
    if host and _HOST_OK.match(host):
        connect += f" ws://{host} wss://{host}"
    return "; ".join([
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        f"connect-src {connect}",
        "manifest-src 'self'",
        "worker-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ])


def security_headers(host: str | None, forwarded_proto: str | None, path: str) -> dict[str, str]:
    h = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": content_security_policy(host),
        "Permissions-Policy": "camera=(), geolocation=(), microphone=(self)",  # mic is needed for voice (v0.8)
        "Cross-Origin-Opener-Policy": "same-origin",
    }
    if path.startswith("/api"):
        h["Cache-Control"] = "no-store"  # API data is never cached by the browser or a proxy
    if (forwarded_proto or "").lower() == "https":
        h["Strict-Transport-Security"] = "max-age=31536000"
    return h


# ---- WebSocket origin (defence in depth against cross-site WebSocket hijacking) ----
def ws_origin_allowed(origin: str | None, host: str | None, forwarded_host: str | None,
                      allowed_origins: list[str]) -> bool:
    """Non-browser clients send no Origin and are allowed (they still need the token). A browser's Origin must
    match the page host this server is being reached on, or be explicitly allowed."""
    if not origin:
        return True
    if origin in allowed_origins:
        return True
    netloc = urlparse(origin).netloc.lower()
    return bool(netloc) and netloc in {(host or "").lower(), (forwarded_host or "").lower()} - {""}
