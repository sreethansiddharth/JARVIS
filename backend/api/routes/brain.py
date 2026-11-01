"""Brain API (v1.11). All routes require auth (added in main.py)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..ratelimit import approvals_rate_limit

router = APIRouter(prefix="/brain")
limited = [Depends(approvals_rate_limit)]


class SettingsIn(BaseModel):
    enabled: bool | None = None
    dry_run: bool | None = None
    schedule_on: bool | None = None
    schedule_time: str | None = Field(default=None, max_length=5)


class KillIn(BaseModel):
    on: bool


def _brain(request: Request):
    b = request.app.state.brain
    if b is None:
        raise HTTPException(404, "The brain runs on the laptop only.")
    return b


@router.get("/status")
def status(request: Request):
    return _brain(request).status()


@router.post("/settings", dependencies=limited)
def set_settings(body: SettingsIn, request: Request):
    try:
        return _brain(request).set_settings(body.enabled, body.dry_run, body.schedule_on, body.schedule_time)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@router.post("/run", dependencies=limited)
def run(request: Request):
    try:
        return {"run": _brain(request).run("manual")}
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@router.post("/kill")
def kill(body: KillIn, request: Request):  # never rate-limited: stopping must always work
    return _brain(request).kill(body.on)


@router.get("/runs")
def runs(request: Request):
    return {"runs": _brain(request).runs()}


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request):
    r = _brain(request).get_run(run_id)
    if r is None:
        raise HTTPException(404, "No such run.")
    return {"run": r}


@router.get("/patterns")
def patterns(request: Request):
    return {"patterns": _brain(request).store.patterns()}


@router.get("/notes")
def notes(request: Request):
    return {"notes": _brain(request).notes()}


@router.get("/proposals/{action_id}/reveal", dependencies=limited)
def reveal(action_id: str, request: Request):
    try:
        return _brain(request).reveal(action_id)
    except KeyError:
        raise HTTPException(404, "No such brain proposal.") from None
