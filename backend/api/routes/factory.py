"""Agent Factory API (v1.6). All routes require auth (added in main.py). Every resource is looked up together with
its organization id, so an id from another organization answers 404."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from ...factory.discovery import CRITERIA
from ...factory.ingest import IngestError
from ...factory.service import FactoryError
from ...factory.templates import TEMPLATES, TOOL_CATALOG

router = APIRouter(prefix="/factory")


def factory_rate_limit(request: Request) -> None:
    if not request.app.state.factory_limiter.check():
        request.app.state.logger.log("rate_limited", "Agent Factory rate limit hit", path=request.url.path)
        raise HTTPException(429, "Too many Agent Factory requests. Wait a minute and try again.")


limited = [Depends(factory_rate_limit)]


def _svc(request: Request):
    return request.app.state.factory


def _do(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except FactoryError as e:
        raise HTTPException(e.status, {"message": e.message, "errors": e.errors} if e.errors else e.message) from None
    except IngestError as e:
        raise HTTPException(422, str(e)) from None


class OrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    industry: str = Field(default="", max_length=120)
    size_range: str = Field(default="", max_length=40)
    goals: str = Field(default="", max_length=2000)
    constraints: str = Field(default="", max_length=2000)
    monthly_call_budget: int | None = Field(default=None, ge=1, le=100000)
    consent: bool = False


class OrgPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    industry: str | None = Field(default=None, max_length=120)
    size_range: str | None = Field(default=None, max_length=40)
    goals: str | None = Field(default=None, max_length=2000)
    constraints: str | None = Field(default=None, max_length=2000)
    monthly_call_budget: int | None = Field(default=None, ge=1, le=100000)


class ConfirmName(BaseModel):
    confirm_name: str = Field(max_length=80)


class AnswerIn(BaseModel):
    answer: str | None = Field(default=None, max_length=4000)


class ProfileIn(BaseModel):
    profile: dict


class WeightsIn(BaseModel):
    weights: dict[str, int]


class OppPatch(BaseModel):
    ratings: dict[str, int] | None = None
    data: dict | None = None
    status: str | None = None


class AgentIn(BaseModel):
    template_id: str = Field(max_length=40)
    name: str = Field(min_length=3, max_length=80)
    purpose: str = Field(min_length=10, max_length=600)
    instructions: str = Field(default="", max_length=4000)
    params: dict | None = None
    document_ids: list[str] | None = Field(default=None, max_length=200)
    tools: list[str] | None = Field(default=None, max_length=8)


class ConfigIn(BaseModel):
    config: dict
    note: str | None = Field(default=None, max_length=500)


class TestCaseIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    input: dict
    checks: list[dict]
    mandatory: bool = True


class Confirm(BaseModel):
    confirm: bool = False
    version: int | None = Field(default=None, ge=1)


class RunIn(BaseModel):
    input: dict


class ReviewIn(BaseModel):
    decision: str
    note: str = Field(default="", max_length=1000)


class KillIn(BaseModel):
    paused: bool


# ---------------------------------------------------------------- catalog & global controls
@router.get("/templates")
def templates():
    return {"templates": [t.public() for t in TEMPLATES.values()],
            "tools": [{"name": n, **{k: v for k, v in t.items() if k != "parameters"}} for n, t in TOOL_CATALOG.items()],
            "criteria": [{"id": k, "label": label, "higher_is_better": good} for k, (label, good) in CRITERIA.items()]}


@router.get("/status")
def status(request: Request):
    s = _svc(request)
    return {"killed": s.killed(), "llm_configured": s.llm is not None}


@router.post("/kill-switch", dependencies=limited)
def kill_switch(body: KillIn, request: Request):
    return {"killed": _svc(request).set_killed(body.paused)}


# ---------------------------------------------------------------- organizations
@router.get("/orgs")
def list_orgs(request: Request):
    return {"orgs": _svc(request).store.orgs()}


@router.post("/orgs", dependencies=limited)
def create_org(body: OrgIn, request: Request):
    return {"org": _do(_svc(request).create_org, body.name, body.industry, body.size_range, body.goals,
                       body.constraints, body.monthly_call_budget, body.consent)}


@router.get("/orgs/{oid}")
def overview(oid: str, request: Request):
    return _do(_svc(request).overview, oid)


@router.post("/orgs/{oid}", dependencies=limited)
def update_org(oid: str, body: OrgPatch, request: Request):
    return {"org": _do(_svc(request).update_org, oid, body.model_dump(exclude_none=True))}


@router.post("/orgs/{oid}/delete", dependencies=limited)
def delete_org(oid: str, body: ConfirmName, request: Request):
    _do(_svc(request).delete_org, oid, body.confirm_name)
    return {"ok": True}


@router.get("/orgs/{oid}/usage")
def usage(oid: str, request: Request):
    return _do(_svc(request).usage, oid)


@router.get("/orgs/{oid}/jobs")
def jobs(oid: str, request: Request):
    _do(_svc(request).org, oid)
    return {"jobs": _svc(request).store.jobs(oid)}


# ---------------------------------------------------------------- documents
@router.get("/orgs/{oid}/documents")
def documents(oid: str, request: Request):
    _do(_svc(request).org, oid)
    return {"documents": _svc(request).store.documents(oid)}


@router.post("/orgs/{oid}/documents", dependencies=limited)
async def upload(oid: str, request: Request, filename: str):
    """Body = the raw file bytes; ?filename= gives its name. Reading stops as soon as the size limit is passed."""
    s = _svc(request)
    limit = s.settings.jarvis_factory_max_upload_mb * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, f"The file is larger than the {s.settings.jarvis_factory_max_upload_mb} MB limit.")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise HTTPException(413, f"The file is larger than the {s.settings.jarvis_factory_max_upload_mb} MB limit.")
    return {"document": await run_in_threadpool(_do, s.upload, oid, filename, bytes(data))}


@router.get("/orgs/{oid}/documents/{did}")
def document(oid: str, did: str, request: Request):
    return {"document": _do(_svc(request).document, oid, did)}


@router.post("/orgs/{oid}/documents/{did}/reprocess", dependencies=limited)
def reprocess(oid: str, did: str, request: Request):
    return {"document": _do(_svc(request).reprocess, oid, did)}


@router.delete("/orgs/{oid}/documents/{did}", dependencies=limited)
def delete_document(oid: str, did: str, request: Request):
    _do(_svc(request).delete_document, oid, did)
    return {"ok": True}


@router.get("/orgs/{oid}/search")
def search(oid: str, q: str, request: Request):
    return {"results": _do(_svc(request).search, oid, q[:300])}


# ---------------------------------------------------------------- discovery
@router.get("/orgs/{oid}/discovery")
def discovery(oid: str, request: Request):
    s = _svc(request)
    _do(s.org, oid)
    return {"questions": s.store.questions(oid), "profile": s.store.profile(oid), "profiles": s.store.profiles(oid),
            "jobs": {k: s.store.active_job(oid, k) for k in ("followups", "profile", "opportunities", "design")}}


@router.post("/orgs/{oid}/discovery/questions/{qid}", dependencies=limited)
def answer(oid: str, qid: int, body: AnswerIn, request: Request):
    return {"questions": _do(_svc(request).answer, oid, qid, body.answer)}


@router.post("/orgs/{oid}/discovery/followups", dependencies=limited)
def followups(oid: str, request: Request):
    return {"job": _do(_svc(request).ask_followups, oid)}


@router.post("/orgs/{oid}/profile/generate", dependencies=limited)
def generate_profile(oid: str, request: Request):
    return {"job": _do(_svc(request).generate_profile, oid)}


@router.post("/orgs/{oid}/profile", dependencies=limited)
def edit_profile(oid: str, body: ProfileIn, request: Request):
    return {"profile": _do(_svc(request).edit_profile, oid, body.profile)}


@router.post("/orgs/{oid}/profile/{version}/approve", dependencies=limited)
def approve_profile(oid: str, version: int, request: Request):
    return {"profile": _do(_svc(request).approve_profile, oid, version)}


# ---------------------------------------------------------------- opportunities
@router.get("/orgs/{oid}/opportunities")
def opportunities(oid: str, request: Request):
    s = _svc(request)
    _do(s.org, oid)
    labels = s.evidence_labels(oid)
    return {"opportunities": [s.opportunity_public(oid, o, labels) for o in s.store.opportunities(oid)],
            "weights": s.weights(oid), "job": s.store.active_job(oid, "opportunities")}


@router.post("/orgs/{oid}/opportunities/generate", dependencies=limited)
def generate_opportunities(oid: str, request: Request):
    return {"job": _do(_svc(request).generate_opportunities, oid)}


@router.post("/orgs/{oid}/weights", dependencies=limited)
def set_weights(oid: str, body: WeightsIn, request: Request):
    return {"weights": _do(_svc(request).set_weights, oid, body.weights)}


@router.post("/orgs/{oid}/opportunities/{opp_id}", dependencies=limited)
def update_opportunity(oid: str, opp_id: str, body: OppPatch, request: Request):
    return {"opportunity": _do(_svc(request).update_opportunity, oid, opp_id, body.ratings, body.data, body.status)}


@router.post("/orgs/{oid}/opportunities/{opp_id}/approve", dependencies=limited)
def approve_opportunity(oid: str, opp_id: str, request: Request):
    return {"job": _do(_svc(request).approve_opportunity, oid, opp_id)}


# ---------------------------------------------------------------- agents
@router.get("/orgs/{oid}/agents")
def agents(oid: str, request: Request):
    s = _svc(request)
    _do(s.org, oid)
    return {"agents": s.store.agents(oid)}


@router.post("/orgs/{oid}/agents", dependencies=limited)
def create_agent(oid: str, body: AgentIn, request: Request):
    s = _svc(request)
    a = _do(s.create_agent, oid, body.template_id, body.name, body.purpose, body.instructions, body.params,
            body.document_ids, body.tools)
    return _do(s.agent_detail, oid, a["id"])


@router.get("/orgs/{oid}/agents/{aid}")
def agent(oid: str, aid: str, request: Request):
    return _do(_svc(request).agent_detail, oid, aid)


@router.post("/orgs/{oid}/agents/{aid}/config", dependencies=limited)
def update_config(oid: str, aid: str, body: ConfigIn, request: Request):
    return _do(_svc(request).update_config, oid, aid, body.config, body.note)


@router.post("/orgs/{oid}/agents/{aid}/tests", dependencies=limited)
def add_test(oid: str, aid: str, body: TestCaseIn, request: Request):
    return {"test_case": _do(_svc(request).add_test_case, oid, aid, body.name, body.input, body.checks, body.mandatory)}


@router.delete("/orgs/{oid}/agents/{aid}/tests/{tid}", dependencies=limited)
def delete_test(oid: str, aid: str, tid: str, request: Request):
    _do(_svc(request).delete_test_case, oid, aid, tid)
    return {"ok": True}


@router.post("/orgs/{oid}/agents/{aid}/evaluate", dependencies=limited)
def evaluate(oid: str, aid: str, request: Request):
    return {"eval": _do(_svc(request).start_eval, oid, aid)}


@router.get("/orgs/{oid}/evals/{eid}")
def get_eval(oid: str, eid: str, request: Request):
    e = _svc(request).store.eval(oid, eid)
    if e is None:
        raise HTTPException(404, "No such evaluation in this organization.")
    return {"eval": e}


@router.post("/orgs/{oid}/agents/{aid}/approve", dependencies=limited)
def approve_version(oid: str, aid: str, body: Confirm, request: Request):
    return _do(_svc(request).approve_version, oid, aid, body.confirm)


@router.post("/orgs/{oid}/agents/{aid}/deploy", dependencies=limited)
def deploy(oid: str, aid: str, body: Confirm, request: Request):
    return _do(_svc(request).deploy, oid, aid, body.version, body.confirm)


@router.post("/orgs/{oid}/agents/{aid}/rollback", dependencies=limited)
def rollback(oid: str, aid: str, body: Confirm, request: Request):
    if not body.version:
        raise HTTPException(400, "Choose the version to roll back to.")
    return _do(_svc(request).deploy, oid, aid, body.version, body.confirm, "rollback")


@router.post("/orgs/{oid}/agents/{aid}/runs", dependencies=limited)
def start_run(oid: str, aid: str, body: RunIn, request: Request):
    return {"run": _do(_svc(request).start_run, oid, aid, body.input)}


@router.post("/orgs/{oid}/agents/{aid}/{action}", dependencies=limited)
def agent_state(oid: str, aid: str, action: str, request: Request):
    if action not in ("pause", "resume", "retire"):
        raise HTTPException(404, "Not found.")
    return _do(_svc(request).set_state, oid, aid, action)


# ---------------------------------------------------------------- runs & review
@router.get("/orgs/{oid}/runs")
def runs(oid: str, request: Request, agent_id: str | None = None, status: str | None = None):
    return {"runs": _do(_svc(request).runs, oid, agent_id, status)}


@router.get("/orgs/{oid}/runs/{rid}")
def run(oid: str, rid: str, request: Request):
    return {"run": _do(_svc(request).run, oid, rid)}


@router.post("/orgs/{oid}/runs/{rid}/cancel", dependencies=limited)
def cancel_run(oid: str, rid: str, request: Request):
    return {"run": _do(_svc(request).cancel_run, oid, rid)}


@router.post("/orgs/{oid}/runs/{rid}/retry", dependencies=limited)
def retry_run(oid: str, rid: str, request: Request):
    return {"run": _do(_svc(request).retry_run, oid, rid)}


@router.get("/orgs/{oid}/review")
def review_queue(oid: str, request: Request):
    return {"runs": _do(_svc(request).review_queue, oid)}


@router.post("/orgs/{oid}/runs/{rid}/review", dependencies=limited)
def resolve_review(oid: str, rid: str, body: ReviewIn, request: Request):
    return {"run": _do(_svc(request).resolve_review, oid, rid, body.decision, body.note)}
