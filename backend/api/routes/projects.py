"""Project Builder API (v1.4). All routes require auth (added in main.py)."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ...core.project_builder import BuilderError
from ..ratelimit import approvals_rate_limit

router = APIRouter()


class CreateIn(BaseModel):
    description: str = Field(min_length=10, max_length=4000)
    name: str | None = Field(default=None, max_length=64)
    speed: str = "standard"
    call_budget: int | None = Field(default=None, ge=10, le=5000)


class PlanIn(BaseModel):
    plan: dict


class ContinueIn(BaseModel):
    add_calls: int = Field(default=100, ge=1, le=5000)


class AutoIn(BaseModel):
    enabled: bool
    confirm: bool = False


class PauseAutoIn(BaseModel):
    paused: bool = True


def _builder(request: Request):
    b = request.app.state.builder
    if b is None:
        raise HTTPException(503, f"The Project Builder needs an AI model: set {request.app.state.settings.llm_env_hint}.")
    return b


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except BuilderError as e:
        raise HTTPException(e.status, e.message) from None


def _public(request: Request, p: dict, detail: bool = False) -> dict:
    out = {k: p[k] for k in ("id", "name", "description", "status", "speed", "auto_approve", "auto_paused", "paused",
                             "waiting", "call_budget", "calls_used", "root", "error", "created_at", "updated_at")}
    out["plan"] = p["plan"]
    svc = request.app.state.approvals
    out["auto_paused_everywhere"] = svc.auto_paused_everywhere()
    out["auto_count_today"] = svc.auto_count_today(p["id"])
    if detail:
        store = request.app.state.project_store
        out["agents"] = store.agents(p["id"])
        out["files"] = store.files(p["id"])
        shots = request.app.state.settings.jarvis_db_path.parent / "projects" / p["id"] / "screenshots"
        out["screenshots"] = sorted(f.name for f in shots.glob("*.png")) if shots.is_dir() else []
    return out


def _project(request: Request, pid: str) -> dict:
    p = request.app.state.project_store.get(pid)
    if not p:
        raise HTTPException(404, "No such project.")
    return p


@router.post("/projects", dependencies=[Depends(approvals_rate_limit)])
def create_project(body: CreateIn, request: Request):
    p = _run(_builder(request).create, body.description, body.name, body.speed, body.call_budget)
    return {"project": _public(request, p, True)}


@router.get("/projects")
def list_projects(request: Request):
    return {"projects": [_public(request, p) for p in request.app.state.project_store.list()],
            "auto_paused_everywhere": request.app.state.approvals.auto_paused_everywhere()}


@router.post("/projects/auto-approve/pause-all", dependencies=[Depends(approvals_rate_limit)])
def pause_all_auto(body: PauseAutoIn, request: Request):
    request.app.state.approvals.projects.set_setting("auto_approve_paused_all", "1" if body.paused else "0")
    request.app.state.logger.log("auto_approve_paused" if body.paused else "auto_approve_resumed",
                                 "Auto-approval " + ("paused for ALL projects" if body.paused else "resumed for all projects"))
    return {"auto_paused_everywhere": request.app.state.approvals.auto_paused_everywhere()}


@router.get("/projects/{pid}")
def get_project(pid: str, request: Request):
    return {"project": _public(request, _project(request, pid), True)}


@router.post("/projects/{pid}/plan", dependencies=[Depends(approvals_rate_limit)])
def edit_plan(pid: str, body: PlanIn, request: Request):
    return {"project": _public(request, _run(_builder(request).update_plan, pid, body.plan), True)}


@router.post("/projects/{pid}/approve-plan", dependencies=[Depends(approvals_rate_limit)])
def approve_plan(pid: str, request: Request):
    return {"project": _public(request, _run(_builder(request).approve_plan, pid), True)}


@router.post("/projects/{pid}/pause", dependencies=[Depends(approvals_rate_limit)])
def pause(pid: str, request: Request):
    return {"project": _public(request, _run(_builder(request).pause, pid), True)}


@router.post("/projects/{pid}/resume", dependencies=[Depends(approvals_rate_limit)])
def resume(pid: str, request: Request):
    return {"project": _public(request, _run(_builder(request).resume, pid), True)}


@router.post("/projects/{pid}/cancel", dependencies=[Depends(approvals_rate_limit)])
def cancel(pid: str, request: Request):
    return {"project": _public(request, _run(_builder(request).cancel, pid), True)}


@router.post("/projects/{pid}/continue", dependencies=[Depends(approvals_rate_limit)])
def continue_budget(pid: str, body: ContinueIn, request: Request):
    return {"project": _public(request, _run(_builder(request).continue_budget, pid, body.add_calls), True)}


@router.post("/projects/{pid}/auto-approve", dependencies=[Depends(approvals_rate_limit)])
def auto_approve(pid: str, body: AutoIn, request: Request):
    return {"project": _public(request, _run(_builder(request).set_auto, pid, body.enabled, body.confirm), True)}


@router.post("/projects/{pid}/auto-approve/pause", dependencies=[Depends(approvals_rate_limit)])
def pause_auto(pid: str, body: PauseAutoIn, request: Request):
    return {"project": _public(request, _run(_builder(request).pause_auto, pid, body.paused), True)}


@router.get("/projects/{pid}/logs")
def logs(pid: str, request: Request, agent_id: str | None = None, after: int = 0):
    _project(request, pid)
    return {"logs": request.app.state.project_store.logs(pid, agent_id, max(0, after))}


@router.get("/projects/{pid}/files")
def files(pid: str, request: Request):
    _project(request, pid)
    return {"files": request.app.state.project_store.files(pid)}


@router.get("/projects/{pid}/screenshots/{name}")
def screenshot(pid: str, name: str, request: Request):
    _project(request, pid)
    if not name.endswith(".png") or "/" in name or "\\" in name or ".." in name:
        raise HTTPException(404, "Not found.")
    base = (request.app.state.settings.jarvis_db_path.parent / "projects" / pid / "screenshots").resolve()
    target = (base / name).resolve()
    if base not in target.parents or not target.is_file():
        raise HTTPException(404, "Not found.")
    return FileResponse(Path(target), media_type="image/png", headers={"Cache-Control": "no-store"})
