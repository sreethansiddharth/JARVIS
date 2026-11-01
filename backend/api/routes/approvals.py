import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ...core.approvals import ApprovalError
from ..ratelimit import approvals_rate_limit

router = APIRouter()


class ApproveIn(BaseModel):
    confirm_name: str | None = Field(default=None, max_length=300)
    confirm_content: bool = False  # v1.11 brain: "I've read the exact content" (needed for some brain proposals)


class BatchIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=50)


def _svc(request: Request):
    return request.app.state.approvals


def _decide(request: Request, fn, *args):
    try:
        out = fn(*args)
    except ApprovalError as e:
        raise HTTPException(e.status, str(e)) from None
    except Exception as e:  # noqa: BLE001 - fail closed
        request.app.state.logger.log("approval_error", "Approval system error; action not run", error=type(e).__name__)
        raise HTTPException(500, "The approval system hit an error, so the action was not run.") from None
    return out


def _tell_model(request: Request, records: list[dict]) -> dict:
    """Report the decision to the model; broadcast its reply. Returns the fields added to the HTTP response."""
    agent = request.app.state.agent
    records = [r for r in records if not r.get("project_id")]  # Project Builder agents wait for these themselves
    replies = agent.notify_decisions(records) if (agent and records) else []
    first = {"assistant_reply": None, "assistant_reply_id": None, "assistant_conversation_id": None}
    for cid, reply in replies:  # each chat hears about its own cards
        reply_id = uuid.uuid4().hex
        request.app.state.hub.publish({"type": "chat", "role": "assistant", "id": reply_id, "content": reply,
                                       "origin": "approval", "conversation_id": cid})
        if first["assistant_reply"] is None:
            first = {"assistant_reply": reply, "assistant_reply_id": reply_id, "assistant_conversation_id": cid}
    return first


@router.get("/approvals")
def list_approvals(request: Request, status: str | None = "pending"):
    return {"approvals": _decide(request, _svc(request).list, status or None)}


@router.post("/approvals/batch/approve", dependencies=[Depends(approvals_rate_limit)])
def approve_batch(body: BatchIn, request: Request):
    records = _decide(request, _svc(request).approve_batch, body.ids)
    return {"approvals": records, **_tell_model(request, records)}


@router.get("/approvals/{action_id}")
def get_approval(action_id: str, request: Request):
    return _decide(request, _svc(request).get, action_id)


@router.post("/approvals/{action_id}/approve", dependencies=[Depends(approvals_rate_limit)])
def approve(action_id: str, request: Request, body: ApproveIn | None = None):
    record = _decide(request, _svc(request).approve, action_id, body.confirm_name if body else None,
                     bool(body and body.confirm_content))
    return {"approval": record, **_tell_model(request, [record])}


@router.post("/approvals/{action_id}/reject", dependencies=[Depends(approvals_rate_limit)])
def reject(action_id: str, request: Request):
    record = _decide(request, _svc(request).reject, action_id)
    return {"approval": record, **_tell_model(request, [record])}
