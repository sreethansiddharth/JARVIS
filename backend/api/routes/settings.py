"""Settings: sensitive folders (everything inside is Tier 3 / Safe mode)."""
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ...core.db import connect
from ...security.sandbox import SandboxError, resolve_safe_path

router = APIRouter()


class FolderIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


def _resolve(request: Request, path: str):
    try:
        return resolve_safe_path(path, request.app.state.settings.jarvis_workspace)
    except SandboxError as e:
        raise HTTPException(400, f"Refused: {e}") from None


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
