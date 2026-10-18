"""Single-user bearer-token auth. Only the SHA-256 hash of the token is stored."""
from __future__ import annotations

import hashlib
import hmac

from fastapi import HTTPException, Request, status

from .security import client_ip


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_matches(token: str, expected_hash: str) -> bool:
    return hmac.compare_digest(hash_token(token).encode(), expected_hash.strip().lower().encode())


def request_ip(request: Request) -> str:
    return client_ip(request.client.host if request.client else None, request.headers.get("x-forwarded-for"))


def require_auth(request: Request) -> None:
    """Dependency. Fails closed: any problem results in 401. Repeated wrong tokens lock the caller's IP out."""
    app = request.app
    ip = request_ip(request)
    wait = app.state.guard.retry_after(ip)
    if wait:  # locked out: even a correct token is refused until the block expires
        app.state.logger.log("auth_blocked", "Request from locked-out address refused", ip=ip, path=request.url.path,
                             retry_after=wait)
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            f"Too many failed attempts. Try again in {(wait + 59) // 60} minute(s).",
                            headers={"Retry-After": str(wait)})

    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "Missing or invalid token.", headers={"WWW-Authenticate": "Bearer"}
    )
    presented = False
    try:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        presented = scheme.lower() == "bearer" and bool(token.strip())
        ok = presented and token_matches(token.strip(), app.state.settings.jarvis_token_hash)
    except Exception:
        ok = False
    if ok:
        app.state.guard.record_success(ip)
        return
    if presented:  # only an actual wrong token counts as a guess
        count, locked = app.state.guard.record_failure(ip)
        app.state.logger.log("auth_failed", "Rejected request with a wrong token", ip=ip, path=request.url.path,
                             failures_in_window=count)
        if locked:
            app.state.logger.log("auth_lockout", "Too many failed attempts; address locked out", ip=ip,
                                 block_seconds=app.state.guard.block)
    else:
        app.state.logger.log("auth_failed", "Rejected request with no token", ip=ip, path=request.url.path)
    raise unauthorized
