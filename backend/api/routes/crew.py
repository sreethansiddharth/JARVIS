"""Task Crew API (v1.7). All routes require auth (added in main.py). Starting from here is your own tap, so it needs
no separate approval card; every change a task agent wants still does."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ...crew.service import MAX_TASKS, CrewError
from ..ratelimit import approvals_rate_limit

router = APIRouter(prefix="/crew")
limited = [Depends(approvals_rate_limit)]


class ListIn(BaseModel):
    tasks: list[str] = Field(min_length=1, max_length=MAX_TASKS)
    auto_safe: bool = False
    start: bool = True


class SettingsIn(BaseModel):
    autostart: bool | None = None
    auto_safe: bool | None = None


def _do(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except CrewError as e:
        raise HTTPException(e.status, e.message) from None


def _crew(request: Request):
    return request.app.state.crew


@router.get("/lists")
def lists(request: Request):
    return {"lists": _crew(request).list(), "settings": _crew(request).settings()}


@router.post("/lists", dependencies=limited)
def create(body: ListIn, request: Request):
    return {"list": _do(_crew(request).create, body.tasks, "dashboard", body.auto_safe, body.start)}


@router.get("/lists/{bid}")
def get_list(bid: str, request: Request):
    return {"list": _do(_crew(request).get, bid)}


@router.post("/lists/{bid}/start", dependencies=limited)
def start(bid: str, request: Request):
    return {"list": _do(_crew(request).start, bid)}


@router.post("/lists/{bid}/cancel", dependencies=limited)
def cancel(bid: str, request: Request):
    return {"list": _do(_crew(request).cancel, bid)}


@router.post("/tasks/{tid}/cancel", dependencies=limited)
def cancel_task(tid: str, request: Request):
    return {"list": _do(_crew(request).cancel_task, tid)}


@router.post("/tasks/{tid}/retry", dependencies=limited)
def retry_task(tid: str, request: Request):
    return {"list": _do(_crew(request).retry_task, tid)}


@router.post("/settings", dependencies=limited)
def set_settings(body: SettingsIn, request: Request):
    return {"settings": _crew(request).set_settings(body.autostart, body.auto_safe)}
