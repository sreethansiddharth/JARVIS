"""Study Retrieval dashboard API (v1.16). All routes require auth (added in main.py).

Uploading a PDF only stores the file; reading it into JARVIS is still an approval card (study_ingest), and so is
removing a document (study_delete). Asking is read-only.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from ...tools.registry import ToolError
from ..ratelimit import approvals_rate_limit

router = APIRouter(prefix="/study")
limited = [Depends(approvals_rate_limit)]


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    document: str | None = Field(default=None, max_length=200)
    mode: Literal["explain", "quick"] = "explain"


def _svc(request: Request):
    s = request.app.state.study
    if s is None:
        raise HTTPException(404, "Study documents work on the laptop only.")
    return s


def _propose(request: Request, tool: str, args: dict) -> dict:
    res = request.app.state.approvals.propose(tool, args)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "Could not create the approval card."))
    return res


@router.get("/documents")
def documents(request: Request):
    return {"documents": _svc(request).store.documents()}


@router.get("/documents/{doc_id}/toc")
def toc(doc_id: str, request: Request):
    svc = _svc(request)
    if svc.store.document(doc_id) is None:
        raise HTTPException(404, "No such document.")
    return {"sections": [{k: s[k] for k in ("id", "level", "path_str", "title", "page_start", "page_end", "is_leaf")}
                         for s in svc.store.sections(doc_id)]}


@router.post("/upload", dependencies=limited)
async def upload(file: UploadFile, request: Request):
    svc = _svc(request)
    data = await file.read(svc_max(svc) + 1)
    try:
        ref = svc.save_upload(file.filename or "document.pdf", data)
    except ToolError as e:
        raise HTTPException(400, str(e)) from None
    card = _propose(request, "study_ingest", {"path": ref})  # reading it in still needs your approval
    return {"uploaded": ref, "action_id": card["action_id"], "summary": card["summary"]}


def svc_max(svc) -> int:
    from ...study.service import MAX_PDF_MB

    return MAX_PDF_MB * 1024 * 1024


@router.post("/documents/{doc_id}/delete", dependencies=limited)
def delete(doc_id: str, request: Request):
    svc = _svc(request)
    if svc.store.document(doc_id) is None:
        raise HTTPException(404, "No such document.")
    card = _propose(request, "study_delete", {"document": doc_id})
    return {"action_id": card["action_id"], "summary": card["summary"]}


@router.post("/ask", dependencies=limited)
def ask(body: AskIn, request: Request):
    try:
        return _svc(request).ask(body.question, body.document, body.mode)
    except ToolError as e:
        raise HTTPException(400, str(e)) from None
