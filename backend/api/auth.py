"""Single-user bearer-token auth. Only the SHA-256 hash of the token is stored."""
from __future__ import annotations

import hashlib
import hmac

from fastapi import HTTPException, Request, status


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_matches(token: str, expected_hash: str) -> bool:
    return hmac.compare_digest(hash_token(token).encode(), expected_hash.strip().lower().encode())


def require_auth(request: Request) -> None:
    """Dependency. Fails closed: any problem results in 401."""
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "Missing or invalid token.", headers={"WWW-Authenticate": "Bearer"}
    )
    try:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        ok = scheme.lower() == "bearer" and bool(token.strip()) and token_matches(
            token.strip(), request.app.state.settings.jarvis_token_hash
        )
    except Exception:
        raise unauthorized
    if not ok:
        request.app.state.logger.log("auth_failed", "Rejected request with bad or missing token", path=request.url.path)
        raise unauthorized
