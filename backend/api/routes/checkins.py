"""Check-ins API (v1.14). All routes require auth (added in main.py)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from ...core.db import connect
from ...tools.registry import ToolError

router = APIRouter(prefix="/checkins")


@router.get("")
def planned(request: Request):
    return {"checkins": request.app.state.checkins.planned()}


@router.post("/{cid}/cancel")
def cancel(cid: str, request: Request):
    try:
        return {"checkin": request.app.state.checkins.cancel(cid)}
    except ToolError as e:
        raise HTTPException(404, str(e)) from None


@router.post("/due")
def due(request: Request):
    """Called when the dashboard opens: due check-ins become JARVIS messages in the chat (so your answer has
    context), and are returned for the dashboard to speak."""
    asked = []
    for c in request.app.state.checkins.take_due():
        text = c["question"]
        with connect(request.app.state.settings.jarvis_db_path) as conn:
            conn.execute("INSERT INTO chat_messages (created_at, role, content) VALUES (?,?,?)",
                         (datetime.now(timezone.utc).isoformat(), "assistant", text))
        mid = uuid.uuid4().hex
        request.app.state.hub.publish({"type": "chat", "role": "assistant", "id": mid, "content": text, "origin": "checkin"})
        asked.append({"id": mid, "about": c["about"], "text": text})
    return {"asked": asked}
