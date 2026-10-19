import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ...core.llm import LLMError

router = APIRouter()


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    input: Literal["text", "voice"] = "text"  # how it was entered; only recorded, never grants anything


@router.post("/chat")
def chat(body: ChatIn, request: Request):
    agent = request.app.state.agent
    if agent is None:
        raise HTTPException(503, f"No AI model is configured. Set {request.app.state.settings.llm_env_hint}, then restart.")
    try:
        result = agent.run_turn(body.message.strip(), input_mode=body.input)
    except LLMError as e:
        request.app.state.logger.log("llm_error", str(e), status=e.status)
        raise HTTPException(e.status, str(e)) from None
    except Exception as e:  # noqa: BLE001
        request.app.state.logger.log("chat_error", "Unexpected chat failure", error=type(e).__name__)
        raise HTTPException(500, "Something went wrong handling that message. Check the activity log.") from None
    reply_id = uuid.uuid4().hex
    request.app.state.hub.publish({"type": "chat", "role": "assistant", "id": reply_id, "content": result.reply,
                                   "tool_calls": result.tool_calls, "origin": "chat"})
    return {"reply": result.reply, "reply_id": reply_id, "tool_calls": result.tool_calls, "hit_limit": result.hit_limit}


@router.get("/chat/history")
def history(request: Request, limit: int = 50):
    from ...core.db import connect

    with connect(request.app.state.settings.jarvis_db_path) as conn:
        rows = conn.execute(
            "SELECT role, content, created_at FROM chat_messages ORDER BY id DESC LIMIT ?", (min(max(limit, 1), 200),)
        ).fetchall()
    return {"messages": [dict(r) for r in reversed(rows)]}
