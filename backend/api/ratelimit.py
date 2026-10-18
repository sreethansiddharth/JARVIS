"""Tiny in-memory sliding-window rate limiter (single user, single process)."""
from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import HTTPException, Request


class RateLimiter:
    def __init__(self, limit: int = 30, window_seconds: float = 60.0) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: deque[float] = deque()
        self._lock = threading.Lock()

    def check(self) -> bool:
        now = time.monotonic()
        with self._lock:
            while self._hits and now - self._hits[0] > self.window:
                self._hits.popleft()
            if len(self._hits) >= self.limit:
                return False
            self._hits.append(now)
            return True


def approvals_rate_limit(request: Request) -> None:
    if not request.app.state.approval_limiter.check():
        request.app.state.logger.log("rate_limited", "Approval endpoint rate limit hit", path=request.url.path)
        raise HTTPException(429, "Too many approval requests. Wait a minute and try again.")
