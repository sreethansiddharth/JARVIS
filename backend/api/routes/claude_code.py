"""Claude Code projects API (v1.8). All routes require auth (added in main.py). Starting a project from here is your own
tap, so it needs no separate approval card; every command Claude wants to run still does."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ...claude_code.service import MAX_ANSWER, MAX_IDEA, MAX_MESSAGE, ClaudeCodeError
from ..ratelimit import approvals_rate_limit

router = APIRouter(prefix="/claude")
limited = [Depends(approvals_rate_limit)]


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    idea: str = Field(min_length=10, max_length=MAX_IDEA)
    auto_edits: bool = True
    mode: Literal["vscode", "background"] = "vscode"


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MESSAGE)


class AnswerIn(BaseModel):
    answers: dict[str, str] = Field(max_length=20)


def _do(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ClaudeCodeError as e:
        raise HTTPException(e.status, e.message) from None


def _svc(request: Request):
    svc = request.app.state.claude
    if svc is None:
        raise HTTPException(404, "Claude Code projects run on the laptop only.")
    return svc


@router.get("/projects")
def projects(request: Request):
    return {"projects": _svc(request).list(), "info": _svc(request).info()}


@router.post("/projects", dependencies=limited)
def create(body: ProjectIn, request: Request):
    return {"project": _do(_svc(request).create, body.name, body.idea, "dashboard", body.auto_edits, True, body.mode)}


@router.get("/projects/{sid}")
def get_project(sid: str, request: Request):
    return {"project": _do(_svc(request).get, sid)}


@router.post("/projects/{sid}/start", dependencies=limited)
def start(sid: str, request: Request):
    return {"project": _do(_svc(request).start, sid)}


@router.post("/projects/{sid}/cancel", dependencies=limited)
def cancel(sid: str, request: Request):
    return {"project": _do(_svc(request).cancel, sid)}


@router.post("/projects/{sid}/message", dependencies=limited)
def message(sid: str, body: MessageIn, request: Request):
    return {"project": _do(_svc(request).send, sid, body.text)}


@router.get("/questions")
def questions(request: Request):
    svc = request.app.state.claude
    return {"questions": svc.pending_questions() if svc else []}


@router.post("/questions/{qid}/answer", dependencies=limited)
def answer(qid: str, body: AnswerIn, request: Request):
    if any(len(v) > MAX_ANSWER for v in body.answers.values()):
        raise HTTPException(422, f"Each answer can be at most {MAX_ANSWER} characters.")
    return {"question": _do(_svc(request).answer, qid, body.answers)}
