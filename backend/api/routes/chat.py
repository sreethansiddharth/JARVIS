import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ...core.conversations import MAIN, ConversationError
from ...core.llm import LLMError

router = APIRouter()
CID = r"^[0-9a-z]{4,12}$"


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    # how it was entered; only recorded and (conversation = voice chat) shapes the reply style, never grants anything
    input: Literal["text", "voice", "conversation"] = "text"
    conversation_id: str = Field(default=MAIN, pattern=CID)  # v1.15: which chat
    heard_while_speaking: bool = False  # v1.17: the mic caught this while JARVIS was talking (no spoken approvals)


class TitleIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)


def _convs(request: Request):
    return request.app.state.conversations


def _do(fn, *args):
    try:
        return fn(*args)
    except ConversationError as e:
        raise HTTPException(e.status, e.message) from None


@router.post("/chat")
def chat(body: ChatIn, request: Request):
    agent = request.app.state.agent
    if agent is None:
        raise HTTPException(503, f"No AI model is configured. Set {request.app.state.settings.llm_env_hint}, then restart.")
    cid = body.conversation_id
    _do(_convs(request).get, cid)
    _do(_convs(request).begin, cid)  # one answer at a time in a chat; other chats keep going in parallel
    try:
        # v1.14: "approve" / "reject" / "approve number 2" / "confirm" - handled in CODE, before the AI sees the message.
        spoken = request.app.state.spoken_approvals.handle(body.message.strip(), body.heard_while_speaking)
        if spoken is not None:
            return _spoken_reply(request, agent, body.message.strip(), spoken, cid)
        try:
            result = agent.run_turn(body.message.strip(), input_mode=body.input, conversation_id=cid)
        except LLMError as e:
            request.app.state.logger.log("llm_error", str(e), status=e.status)
            raise HTTPException(e.status, str(e)) from None
        except Exception as e:  # noqa: BLE001
            request.app.state.logger.log("chat_error", "Unexpected chat failure", error=type(e).__name__)
            raise HTTPException(500, "Something went wrong handling that message. Check the activity log.") from None
    finally:
        _convs(request).end(cid)
    if request.app.state.settings.jarvis_router_log:  # v1.17 opt-in: data for a small local router model
        from ...evals.router_data import log_request

        log_request(request.app.state.settings.jarvis_db_path.parent / "router" / "requests.jsonl", body.message,
                    [t["name"] for t in result.tool_calls], body.input)
    cards = []
    for card in result.cards:  # v1.16: e.g. a study answer + citation, shown verbatim before the reply
        card_id = uuid.uuid4().hex
        cards.append({"id": card_id, "content": card})
        request.app.state.hub.publish({"type": "chat", "role": "assistant", "id": card_id, "content": card,
                                       "origin": "card", "conversation_id": cid})
    reply_id = uuid.uuid4().hex
    request.app.state.hub.publish({"type": "chat", "role": "assistant", "id": reply_id, "content": result.reply,
                                   "tool_calls": result.tool_calls, "origin": "chat", "conversation_id": cid,
                                   "review": result.review})
    return {"reply": result.reply, "reply_id": reply_id, "tool_calls": result.tool_calls, "hit_limit": result.hit_limit,
            "conversation_id": cid, "cards": cards, "review": result.review}


def _spoken_reply(request: Request, agent, message: str, spoken: dict, cid: str) -> dict:
    agent._save("user", message, cid)
    reply = spoken.get("reply")
    if spoken.get("records"):
        replies = []
        try:  # the AI hears the outcome (and, for an approved read, the data) and answers naturally
            replies = agent.notify_decisions([{**r, "conversation_id": cid} for r in spoken["records"]])
        except Exception:  # noqa: BLE001
            replies = []
        reply = replies[0][1] if replies else None
        if not reply:
            r = spoken["records"][0]
            reply = f"Done: {r['summary']} ({r['status']})."
            agent._save("assistant", reply, cid)
    else:
        agent._save("assistant", reply, cid)
    reply_id = uuid.uuid4().hex
    request.app.state.hub.publish({"type": "chat", "role": "assistant", "id": reply_id, "content": reply,
                                   "tool_calls": [], "origin": "chat", "conversation_id": cid})
    request.app.state.hub.publish({"type": "approvals_changed"})
    return {"reply": reply, "reply_id": reply_id, "tool_calls": [], "hit_limit": False, "conversation_id": cid}


@router.get("/chat/history")
def history(request: Request, limit: int = 50, conversation_id: str = MAIN):
    from ...core.db import connect

    _do(_convs(request).get, conversation_id)
    with connect(request.app.state.settings.jarvis_db_path) as conn:
        rows = conn.execute(
            "SELECT role, content, created_at FROM chat_messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
            (conversation_id, min(max(limit, 1), 200)),
        ).fetchall()
    return {"messages": [dict(r) for r in reversed(rows)], "conversation_id": conversation_id}


# ---------------- v1.15 multiple chats ----------------
@router.get("/conversations")
def conversations(request: Request):
    return {"conversations": _convs(request).list()}


@router.post("/conversations")
def new_conversation(request: Request):
    return {"conversation": _convs(request).create()}


@router.post("/conversations/{cid}/rename")
def rename(cid: str, body: TitleIn, request: Request):
    return {"conversation": _do(_convs(request).rename, cid, body.title)}


@router.delete("/conversations/{cid}")
def delete(cid: str, request: Request):
    _do(_convs(request).delete, cid)
    return {"ok": True}


# ---------------- v1.18 thumbs up / down ----------------
class FeedbackIn(BaseModel):
    conversation_id: str = Field(default=MAIN, pattern=CID)
    reply: str = Field(min_length=1, max_length=20000)
    rating: Literal[1, -1]
    comment: str = Field(default="", max_length=300)


@router.post("/chat/feedback")
def rate_reply(body: FeedbackIn, request: Request):
    from ...core.feedback import FeedbackError

    try:
        return request.app.state.feedback.rate(body.conversation_id, body.reply, body.rating, body.comment)
    except FeedbackError as e:
        raise HTTPException(e.status, e.message) from None


@router.get("/feedback")
def feedback_stats(request: Request):
    fb = request.app.state.feedback
    return {**fb.stats(), "notes": fb.notes()}


@router.get("/feedback/export")
def feedback_export(request: Request, format: Literal["kto", "dpo"] = "kto"):
    """Preference data as JSONL for training a small open model later (TRL KTOTrainer / DPOTrainer formats)."""
    from fastapi.responses import PlainTextResponse

    fb = request.app.state.feedback
    request.app.state.logger.log("feedback_export", f"Feedback exported ({format})", format=format)
    return PlainTextResponse(fb.to_jsonl(fb.export()[format]), media_type="application/x-ndjson",
                             headers={"Content-Disposition": f'attachment; filename="jarvis-feedback-{format}.jsonl"'})
