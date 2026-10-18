from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ...core.approvals import ApprovalError
from ..ratelimit import approvals_rate_limit

router = APIRouter()


class ApproveIn(BaseModel):
    confirm_name: str | None = Field(default=None, max_length=300)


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


def _tell_model(request: Request, records: list[dict]):
    agent = request.app.state.agent
    return agent.notify_decision(records) if agent else None


@router.get("/approvals")
def list_approvals(request: Request, status: str | None = "pending"):
    return {"approvals": _decide(request, _svc(request).list, status or None)}


@router.post("/approvals/batch/approve", dependencies=[Depends(approvals_rate_limit)])
def approve_batch(body: BatchIn, request: Request):
    records = _decide(request, _svc(request).approve_batch, body.ids)
    return {"approvals": records, "assistant_reply": _tell_model(request, records)}


@router.get("/approvals/{action_id}")
def get_approval(action_id: str, request: Request):
    return _decide(request, _svc(request).get, action_id)


@router.post("/approvals/{action_id}/approve", dependencies=[Depends(approvals_rate_limit)])
def approve(action_id: str, request: Request, body: ApproveIn | None = None):
    record = _decide(request, _svc(request).approve, action_id, body.confirm_name if body else None)
    return {"approval": record, "assistant_reply": _tell_model(request, [record])}


@router.post("/approvals/{action_id}/reject", dependencies=[Depends(approvals_rate_limit)])
def reject(action_id: str, request: Request):
    record = _decide(request, _svc(request).reject, action_id)
    return {"approval": record, "assistant_reply": _tell_model(request, [record])}
