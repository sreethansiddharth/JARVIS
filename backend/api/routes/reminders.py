"""Reminders API (v1.13). All routes require auth (added in main.py). Creating reminders goes through approval cards
(add_reminder); cancelling one here is your own tap."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request

from ...reminders.service import nice
from ...tools.registry import ToolError
from ..ratelimit import approvals_rate_limit

router = APIRouter(prefix="/reminders")


def _view(r: dict) -> dict:
    return {**r, "due_label": nice(datetime.fromisoformat(r["due_at"]))}


@router.get("")
def list_reminders(request: Request):
    return {"reminders": [_view(r) for r in request.app.state.reminders.list()]}


@router.post("/{rid}/cancel", dependencies=[Depends(approvals_rate_limit)])
def cancel(rid: str, request: Request):
    try:
        return {"reminder": _view(request.app.state.reminders.cancel(rid))}
    except ToolError as e:
        raise HTTPException(404, str(e)) from None
