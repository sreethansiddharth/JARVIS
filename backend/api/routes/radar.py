"""AI Radar API (v1.19). All routes require auth (added in main.py). Building and merging only happen through
approval cards; these routes can propose, never approve."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from ..ratelimit import approvals_rate_limit

router = APIRouter(prefix="/radar")
limited = [Depends(approvals_rate_limit)]


def _radar(request: Request):
    r = request.app.state.radar
    if r is None:
        raise HTTPException(404, "The AI Radar runs on the laptop only.")
    return r


def _do(fn, *args):
    from ...radar.service import RadarError

    try:
        return fn(*args)
    except RadarError as e:
        raise HTTPException(e.status, e.message) from None


@router.get("")
def radar(request: Request, include_dismissed: bool = False):
    r = _radar(request)
    return {**r.status(), "items": r.items(include_dismissed=include_dismissed)}


@router.post("/scan", dependencies=limited)
async def scan(request: Request):
    r = _radar(request)
    return await run_in_threadpool(_do, r.scan)


@router.get("/{item_id}")
def item(item_id: str, request: Request):
    return _do(_radar(request).get, item_id)


@router.post("/{item_id}/propose", dependencies=limited)
def propose(item_id: str, request: Request):
    res = _do(_radar(request).propose_build, item_id)
    request.app.state.hub.publish({"type": "approvals_changed"})
    return res


@router.post("/{item_id}/dismiss", dependencies=limited)
def dismiss(item_id: str, request: Request):
    return _do(_radar(request).dismiss, item_id)


@router.post("/{item_id}/discard", dependencies=limited)
def discard(item_id: str, request: Request):
    return _do(_radar(request).discard, item_id)
