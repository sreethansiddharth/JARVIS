"""Settings: the access token, and sensitive folders (everything inside is Tier 3 / Safe mode)."""
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ...core.db import connect
from ...scripts.make_token import write_hash
from ...security.sandbox import SandboxError, resolve_safe_path
from ..auth import hash_token, token_matches

router = APIRouter()
MIN_TOKEN_LENGTH = 8


class FolderIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


def _resolve(request: Request, path: str):
    link = getattr(request.app.state, "link", None)
    if link is not None:  # v1.5 cloud: sensitive folders are folders on the laptop, so the laptop resolves them
        from ...link.cloud import LaptopOffline

        try:
            r = link.call("resolve_path", {"path": path}, 30)
        except (LaptopOffline, TimeoutError):
            raise HTTPException(503, "The laptop is offline; folders can be marked sensitive once it is on.") from None
        if not r.get("ok"):
            raise HTTPException(400, f"Refused: {r.get('error', 'not allowed')}")
        return r["path"]
    try:
        return resolve_safe_path(path, request.app.state.settings.jarvis_workspace)
    except SandboxError as e:
        raise HTTPException(400, f"Refused: {e}") from None


class TokenChangeIn(BaseModel):
    current_token: str = Field(min_length=1, max_length=256)
    new_token: str = Field(min_length=1, max_length=256)


@router.post("/settings/token")
def change_token(body: TokenChangeIn, request: Request):
    """Replace the access token. Only its hash is stored (in .env), and it takes effect at once, no restart."""
    app = request.app
    if app.state.env_path is None:
        raise HTTPException(409, "This server was not started from a .env file, so the token cannot be changed here.")
    if not token_matches(body.current_token.strip(), app.state.settings.jarvis_token_hash):
        raise HTTPException(400, "The current token is wrong.")
    new = body.new_token
    if new != new.strip() or any(c.isspace() for c in new):
        raise HTTPException(400, "The new token must not contain spaces.")
    if len(new) < MIN_TOKEN_LENGTH:
        raise HTTPException(400, f"The new token must be at least {MIN_TOKEN_LENGTH} characters.")
    digest = hash_token(new)
    write_hash(app.state.env_path, digest)
    app.state.settings.jarvis_token_hash = digest
    app.state.logger.log("token_changed", "Access token changed (other signed-in devices must sign in again)")
    return {"ok": True}


@router.get("/settings/sensitive-folders")
def list_sensitive(request: Request):
    with connect(request.app.state.settings.jarvis_db_path) as conn:
        return {"folders": [r["path"] for r in conn.execute("SELECT path FROM sensitive_folders ORDER BY path")]}


@router.post("/settings/sensitive-folders")
def add_sensitive(body: FolderIn, request: Request):
    p = _resolve(request, body.path)
    with connect(request.app.state.settings.jarvis_db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO sensitive_folders (path, created_at) VALUES (?,?)",
                     (str(p), datetime.now(timezone.utc).isoformat()))
    request.app.state.logger.log("setting_changed", "Folder marked sensitive", path=str(p))
    return {"folder": str(p)}


@router.delete("/settings/sensitive-folders")
def remove_sensitive(body: FolderIn, request: Request):
    p = _resolve(request, body.path)
    with connect(request.app.state.settings.jarvis_db_path) as conn:
        conn.execute("DELETE FROM sensitive_folders WHERE path = ?", (str(p),))
    request.app.state.logger.log("setting_changed", "Folder no longer marked sensitive", path=str(p))
    return {"folder": str(p)}
