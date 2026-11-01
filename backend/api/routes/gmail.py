"""Gmail settings API (v1.9, read-only). All routes require auth (added in main.py). Nothing here ever returns the
client secret or a token."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ...gmail.service import GmailError
from ..ratelimit import approvals_rate_limit

router = APIRouter(prefix="/gmail")
limited = [Depends(approvals_rate_limit)]


class ClientIn(BaseModel):
    client_id: str = Field(min_length=10, max_length=200)
    client_secret: str = Field(min_length=5, max_length=200)


def _svc(request: Request):
    svc = request.app.state.gmail
    if svc is None:
        raise HTTPException(404, "Gmail works on the laptop only, and needs the keyring package "
                                 "(pip install -r requirements-gmail.txt).")
    return svc


def _do(fn, *args):
    try:
        return fn(*args)
    except GmailError as e:
        raise HTTPException(e.status, e.message) from None


@router.get("/status")
def status(request: Request):
    svc = request.app.state.gmail
    return {"available": svc is not None, **(svc.status() if svc else {})}


@router.post("/client", dependencies=limited)
def set_client(body: ClientIn, request: Request):
    return _do(_svc(request).set_client, body.client_id, body.client_secret)


@router.post("/connect", dependencies=limited)
def connect(request: Request):
    return _do(_svc(request).connect)


@router.post("/disconnect", dependencies=limited)
def disconnect(request: Request):
    return _do(_svc(request).disconnect)


@router.post("/forget", dependencies=limited)
def forget(request: Request):
    return _do(_svc(request).forget_client)
