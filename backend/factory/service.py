"""Agent Factory service: the rules of the lifecycle, the release gates, and the durable background job queue.

Long work (document processing, discovery, evaluations, runs) is recorded in `factory_jobs` before it starts and is
done by a small worker pool, never inside a web request. After a restart, idempotent jobs are re-queued; a run or an
evaluation that was cut off midway is marked as interrupted instead (it may already have proposed a write).
"""
from __future__ import annotations

import copy
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from ..core.db import connect
from . import discovery as disc
from . import evaluation as ev
from . import ingest, retrieval
from .runtime import RunError, Runner, check_input
from .store import FactoryStore
from .templates import TEMPLATES, ConfigInvalid, build_config, validate_config

KILL_SETTING = "factory_paused_all"
WEIGHTS_KEY = "weights"
MIN_ANSWERS_FOR_PROFILE = 3
PROFILE_EDIT_SCHEMA = copy.deepcopy(disc.PROFILE_SCHEMA)
PROFILE_EDIT_SCHEMA["properties"]["evidence_labels"] = {"type": "object"}
PROFILE_EDIT_SCHEMA["properties"]["generated"] = {"type": "object"}
EDITABLE_ORG = ("name", "industry", "size_range", "goals", "constraints", "monthly_call_budget")


class FactoryError(Exception):
    def __init__(self, message: str, status: int = 400, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.message, self.status, self.errors = message, status, errors or []


class FactoryService:
    def __init__(self, store: FactoryStore, settings, logger, llm=None, approvals=None, workspace: Path | None = None,
                 data_dir: Path | None = None, workers: int = 2, inline: bool = False, sleep=time.sleep) -> None:
        self.store, self.settings, self.logger, self.llm = store, settings, logger, llm
        self.approvals = approvals
        self.data_dir = Path(data_dir) if data_dir else Path(settings.jarvis_db_path).parent / "factory"
        self.inline = inline  # tests: run jobs synchronously
        self.runner = Runner(store, llm, logger, approvals, workspace, sleep=sleep, is_killed=self.killed)
        self._pool = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="factory") if not inline else None
        self._lock = threading.Lock()

    # ================================================================ helpers
    def _need_llm(self) -> None:
        if self.llm is None:
            raise FactoryError(f"This needs an AI model: set {self.settings.llm_env_hint}.", 503)

    def org(self, oid: str) -> dict:
        o = self.store.org(oid)
        if o is None:
            raise FactoryError("No such organization.", 404)
        return o

    def _agent(self, oid: str, aid: str) -> dict:
        a = self.store.agent(oid, aid)
        if a is None:
            raise FactoryError("No such agent in this organization.", 404)
        return a

    def _setting(self, key: str) -> str | None:
        with connect(self.store.db_path) as conn:
            r = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return r["value"] if r else None

    def _set_setting(self, key: str, value: str) -> None:
        with connect(self.store.db_path) as conn:
            conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (key, value))

    def killed(self) -> bool:
        return self._setting(KILL_SETTING) == "1"

    def set_killed(self, paused: bool) -> bool:
        self._set_setting(KILL_SETTING, "1" if paused else "0")
        self.logger.log("factory_kill_switch", "Agent Factory: ALL production runs paused" if paused
                        else "Agent Factory: production runs allowed again", paused=paused)
        return self.killed()

    def _gen(self, org: dict, purpose: str):
        def g(messages, tools, system, _purpose=purpose):
            return self.runner.generate(org, messages, tools, system, _purpose, None, 2)
        return g

    def _doc_names(self, oid: str) -> list[str]:
        return [d["filename"] for d in self.store.documents(oid, "ready")]

    # ================================================================ jobs
    def _enqueue(self, oid: str, kind: str, ref: str | None = None, payload: dict | None = None) -> dict:
        job = self.store.add_job(oid, kind, ref, payload)
        if self.inline:
            self._work(job)
        else:
            self._pool.submit(self._work, job)  # type: ignore[union-attr]
        return self.store.job(oid, job["id"])  # type: ignore[return-value]

    def _work(self, job: dict) -> None:
        oid = job["org_id"]
        self.store.set_job(oid, job["id"], "running")
        try:
            if self.store.org(oid) is None:
                raise FactoryError("The organization was deleted.")
            getattr(self, f"_job_{job['kind']}")(oid, job)
            self.store.set_job(oid, job["id"], "done")
        except (FactoryError, RunError, disc.DiscoveryError, ingest.IngestError) as e:
            self.store.set_job(oid, job["id"], "failed", str(getattr(e, "message", e))[:1000])
            self.logger.log("factory_job_failed", f"Agent Factory {job['kind']} failed: {str(e)[:200]}", org_id=oid,
                            kind=job["kind"])
        except Exception as e:  # noqa: BLE001 - a job failure must never take the worker down
            self.store.set_job(oid, job["id"], "failed", f"Unexpected error ({type(e).__name__}).")
            self.logger.log("factory_job_failed", f"Agent Factory {job['kind']} failed unexpectedly", org_id=oid,
                            kind=job["kind"], error=type(e).__name__)

    def recover(self) -> int:
        """Called at startup: resume idempotent jobs, mark interrupted runs/evaluations."""
        n = 0
        for job in self.store.unfinished_jobs():
            oid = job["org_id"]
            if job["kind"] == "run":
                run = self.store.run(oid, job["ref_id"] or "")
                if run and run["status"] == "queued" and job["status"] == "queued":
                    self.store.set_job(oid, job["id"], "failed", "superseded after restart")
                    self._enqueue(oid, "run", run["id"])
                    n += 1
                    continue
                if run and run["status"] in ("queued", "running"):
                    self.store.update_run(oid, run["id"], status="failed", error="Interrupted by a restart. Retry it.",
                                          finished_at=_now())
                self.store.set_job(oid, job["id"], "failed", "interrupted by a restart")
            elif job["kind"] == "eval":
                e = self.store.eval(oid, job["ref_id"] or "")
                if e and e["status"] in ("queued", "running"):
                    self.store.update("factory_evals", oid, e["id"], status="error", error="Interrupted by a restart; run it again.",
                                      finished_at=_now())
                    self.store.update_version(oid, e["agent_id"], e["version"], eval_status="untested")
                self.store.set_job(oid, job["id"], "failed", "interrupted by a restart")
            else:
                self.store.set_job(oid, job["id"], "failed", "superseded after restart")
                if job["kind"] == "ingest":
                    self.store.update("factory_documents", oid, job["ref_id"], status="queued")
                self._enqueue(oid, job["kind"], job["ref_id"], job["payload"])
                n += 1
        if n:
            self.logger.log("factory_recovered", f"Agent Factory resumed {n} background job(s) after a restart", jobs=n)
        return n

    def shutdown(self) -> None:
        if self._pool:
            self._pool.shutdown(wait=False, cancel_futures=True)

    # ================================================================ organizations
    def create_org(self, name: str, industry: str = "", size_range: str = "", goals: str = "", constraints: str = "",
                   budget: int | None = None, consent: bool = False) -> dict:
        if not consent:
            raise FactoryError("Please confirm you understand how the data is processed before creating the organization.")
        o = self.store.create_org(name.strip(), industry.strip(), size_range.strip(), goals.strip(), constraints.strip(),
                                  budget or self.settings.jarvis_factory_monthly_calls)
        for topic, q in disc.GUIDED_QUESTIONS:
            self.store.add_question(o["id"], topic, q, "guided")
        self.logger.log("factory_org_created", f"Agent Factory: organization '{o['name']}' created", org_id=o["id"])
        return o

    def update_org(self, oid: str, fields: dict) -> dict:
        self.org(oid)
        clean = {k: (v.strip() if isinstance(v, str) else v) for k, v in fields.items() if k in EDITABLE_ORG and v is not None}
        if clean:
            self.store.update_org(oid, **clean)
            self.logger.log("factory_org_updated", "Agent Factory: organization settings changed", org_id=oid, fields=list(clean))
        return self.org(oid)

    def delete_org(self, oid: str, confirm_name: str) -> None:
        o = self.org(oid)
        if confirm_name != o["name"]:
            raise FactoryError("To delete an organization, type its exact name.")
        for r in self.store.runs(oid, mode=None, limit=10000):
            if r["status"] in ("queued", "running"):
                self.store.update_run(oid, r["id"], status="cancelled", error="Organization deleted.")
            if self.approvals:
                self.approvals.cancel_project_actions(f"factory:{r['id']}")
        self.store.delete_org(oid)
        shutil.rmtree(self.data_dir / oid, ignore_errors=True)
        self.logger.log("factory_org_deleted", f"Agent Factory: organization '{o['name']}' and all its data deleted", org_id=oid)

    def weights(self, oid: str) -> dict:
        s = self.org(oid).get("settings") or {}
        return {**disc.DEFAULT_WEIGHTS, **(s.get(WEIGHTS_KEY) or {})}

    def set_weights(self, oid: str, weights: dict) -> dict:
        o = self.org(oid)
        clean = {k: int(v) for k, v in weights.items() if k in disc.CRITERIA and isinstance(v, (int, float)) and 0 <= v <= 5}
        settings = {**(o.get("settings") or {}), WEIGHTS_KEY: {**self.weights(oid), **clean}}
        self.store.update_org(oid, settings=settings)
        w = self.weights(oid)
        for opp in self.store.opportunities(oid):
            self.store.update("factory_opportunities", oid, opp["id"], score=disc.score(opp["ratings"], w), updated_at=_now())
        return w

    def usage(self, oid: str) -> dict:
        o = self.org(oid)
        u = self.store.usage(oid)
        rate = float(self.settings.jarvis_factory_cost_per_1k_tokens or 0)
        return {**u, "budget": o["monthly_call_budget"], "remaining": max(0, o["monthly_call_budget"] - u["calls"]),
                "cost_per_1k_tokens": rate, "estimated_cost": round(u["tokens_est"] / 1000 * rate, 4) if rate else None,
                "note": "Token counts are estimates (about 4 characters per token); costs are estimates, not invoices."}

    def overview(self, oid: str) -> dict:
        o = self.org(oid)
        agents = self.store.agents(oid)
        runs = self.store.runs(oid, limit=10)
        review = [r for r in self.store.runs(oid, status="needs_review", limit=200) if (r.get("review") or {}).get("status") == "open"]
        docs = self.store.documents(oid)
        warnings = [f"Document '{d['filename']}' failed: {d['error']}" for d in docs if d["status"] == "failed"][:5]
        warnings += [f"{j['kind']} job failed: {j['error']}" for j in self.store.jobs(oid, 10) if j["status"] == "failed"
                     and "superseded" not in (j["error"] or "")][:5]
        usage = self.usage(oid)
        if usage["remaining"] <= max(5, o["monthly_call_budget"] // 10):
            warnings.append(f"Only {usage['remaining']} model calls left in this month's budget.")
        pending = []
        if self.approvals:
            pending = [a for a in self.approvals.list("pending") if str(a.get("project_id") or "").startswith("factory:")
                       and self.store.run(oid, a["project_id"].split(":", 1)[1])]
        return {"org": o, "agents": {s: sum(1 for a in agents if a["status"] == s) for s in
                                     ("draft", "testing", "approved", "deployed", "paused", "retired")},
                "deployed": [{"id": a["id"], "name": a["name"], "template_id": a["template_id"]} for a in agents
                             if a["status"] == "deployed"],
                "recent_runs": [self._run_public(r, brief=True) for r in runs], "review_queue": len(review),
                "pending_approvals": len(pending), "documents": {s: sum(1 for d in docs if d["status"] == s)
                                                                 for s in ("queued", "processing", "ready", "failed")},
                "usage": usage, "warnings": warnings, "killed": self.killed(),
                "profile_status": (self.store.profile(oid) or {}).get("status")}

    # ================================================================ documents
    def upload(self, oid: str, filename: str, data: bytes) -> dict:
        self.org(oid)
        name = ingest.clean_filename(filename)
        ext = ingest.extension(name)
        ingest.validate(data, ext, self.settings.jarvis_factory_max_upload_mb * 1024 * 1024)
        doc = self.store.add_document(oid, name, ext, len(data), ingest.checksum(data),
                                      self.store.latest_version(oid, name) + 1)
        folder = self.data_dir / oid
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{doc['id']}.{ext}").write_bytes(data)
        self.logger.log("factory_document_uploaded", f"Agent Factory: '{name}' uploaded", org_id=oid, document_id=doc["id"],
                        bytes=len(data), ext=ext, version=doc["version"])
        self._enqueue(oid, "ingest", doc["id"])
        return self.store.document(oid, doc["id"])  # type: ignore[return-value]

    def _job_ingest(self, oid: str, job: dict) -> None:
        did = job["ref_id"]
        doc = self.store.document(oid, did)
        if doc is None:
            return  # deleted meanwhile
        self.store.update("factory_documents", oid, did, status="processing", error=None)
        try:
            data = (self.data_dir / oid / f"{did}.{doc['ext']}").read_bytes()
            segments = ingest.extract(data, doc["ext"])
            chunks = ingest.chunk(segments)
        except ingest.IngestError as e:
            self.store.update("factory_documents", oid, did, status="failed", error=str(e), processed_at=_now())
            self.store.replace_chunks(oid, did, [])
            raise
        except OSError:
            self.store.update("factory_documents", oid, did, status="failed", error="The stored file is missing.",
                              processed_at=_now())
            raise FactoryError("The stored file is missing.")
        if self.store.document(oid, did) is None:
            return
        self.store.replace_chunks(oid, did, chunks)
        self.store.update("factory_documents", oid, did, status="ready", chars=sum(len(t) for t, _ in segments),
                          chunk_count=len(chunks), processed_at=_now(),
                          metadata={"segments": [loc for _, loc in segments][:50]})
        self.logger.log("factory_document_ready", f"Agent Factory: '{doc['filename']}' processed", org_id=oid,
                        document_id=did, chunks=len(chunks))

    def document(self, oid: str, did: str) -> dict:
        d = self.store.document(oid, did)
        if d is None:
            raise FactoryError("No such document in this organization.", 404)
        d["preview"] = [{"chunk": c["chunk_index"], "location": c["location"], "text": c["content"][:1200]}
                        for c in self.store.chunks(oid, [did], limit=20)]
        return d

    def reprocess(self, oid: str, did: str) -> dict:
        self.document(oid, did)
        if self.store.active_job(oid, "ingest", did):
            raise FactoryError("This document is already being processed.", 409)
        self.store.update("factory_documents", oid, did, status="queued", error=None)
        self._enqueue(oid, "ingest", did)
        return self.store.document(oid, did)  # type: ignore[return-value]

    def delete_document(self, oid: str, did: str) -> None:
        d = self.document(oid, did)
        self.store.delete_document(oid, did)
        (self.data_dir / oid / f"{did}.{d['ext']}").unlink(missing_ok=True)
        self.logger.log("factory_document_deleted", f"Agent Factory: '{d['filename']}' deleted", org_id=oid, document_id=did)

    def search(self, oid: str, query: str) -> list[dict]:
        self.org(oid)
        return [{**h, "source_id": f"{h['document_id']}#{h['chunk']}", "source": retrieval.ref(h)}
                for h in retrieval.search(self.store.chunks(oid), query, limit=8)]

    # ================================================================ discovery
    def answer(self, oid: str, qid: int, text: str | None) -> list[dict]:
        self.org(oid)
        if not self.store.answer(oid, qid, (text or "").strip() or None):
            raise FactoryError("No such question.", 404)
        return self.store.questions(oid)

    def ask_followups(self, oid: str) -> dict:
        self.org(oid)
        self._need_llm()
        if not any(q.get("answer") for q in self.store.questions(oid)):
            raise FactoryError("Answer at least one question first.")
        return self._single_job(oid, "followups")

    def _single_job(self, oid: str, kind: str, ref: str | None = None) -> dict:
        with self._lock:
            if self.store.active_job(oid, kind, ref):
                raise FactoryError("That is already running; wait for it to finish.", 409)
            return self._enqueue(oid, kind, ref)

    def _job_followups(self, oid: str, job: dict) -> None:
        o = self.org(oid)
        for q in disc.Discovery(self._gen(o, "discovery")).followups(o, self.store.questions(oid), self._doc_names(oid)):
            self.store.add_question(oid, q["topic"], q["question"], "followup")

    def generate_profile(self, oid: str) -> dict:
        self.org(oid)
        self._need_llm()
        if sum(1 for q in self.store.questions(oid) if q.get("answer")) < MIN_ANSWERS_FOR_PROFILE:
            raise FactoryError(f"Answer at least {MIN_ANSWERS_FOR_PROFILE} questions first (unknowns stay unknown).")
        return self._single_job(oid, "profile")

    def _job_profile(self, oid: str, job: dict) -> None:
        o = self.org(oid)
        prof = disc.Discovery(self._gen(o, "discovery")).profile(o, self.store.questions(oid), self.store.chunks(oid))
        p = self.store.add_profile(oid, prof)
        self.logger.log("factory_profile_generated", f"Agent Factory: draft profile v{p['version']} for '{o['name']}'",
                        org_id=oid, facts=len(prof["facts"]), assumptions=len(prof["assumptions"]), unknowns=len(prof["unknowns"]))

    def edit_profile(self, oid: str, profile: dict) -> dict:
        self.org(oid)
        errs = [f"{'.'.join(map(str, e.path)) or 'profile'}: {e.message}"
                for e in Draft202012Validator(PROFILE_EDIT_SCHEMA).iter_errors(profile)][:8]
        if errs:
            raise FactoryError("The profile is not valid.", 422, errs)
        profile = {**profile, "generated": {**(profile.get("generated") or {}), "edited_by_user": True}}
        p = self.store.add_profile(oid, profile)
        self.logger.log("factory_profile_edited", f"Agent Factory: profile edited (v{p['version']}, draft)", org_id=oid)
        return p

    def approve_profile(self, oid: str, version: int) -> dict:
        self.org(oid)
        prof = next((p for p in self.store.profiles(oid) if p["version"] == version), None)
        if prof is None:
            raise FactoryError("No such profile version.", 404)
        self.store.update("factory_profiles", oid, prof["id"], status="approved", approved_at=_now())
        self.logger.log("factory_profile_approved", f"Agent Factory: profile v{version} approved", org_id=oid)
        return self.store.profile(oid)  # type: ignore[return-value]

    def generate_opportunities(self, oid: str) -> dict:
        self.org(oid)
        self._need_llm()
        if self.store.profile(oid, approved_only=True) is None:
            raise FactoryError("Approve a company profile first; opportunities are only drawn from approved profiles.")
        return self._single_job(oid, "opportunities")

    def _job_opportunities(self, oid: str, job: dict) -> None:
        o = self.org(oid)
        prof = self.store.profile(oid, approved_only=True)
        found = disc.Discovery(self._gen(o, "discovery")).opportunities(o, prof["profile"])  # type: ignore[index]
        w = self.weights(oid)
        self.store.clear_proposed_opportunities(oid)
        for opp in found:
            ratings = opp.pop("ratings")
            self.store.add_opportunity(oid, prof["version"], opp, ratings, disc.score(ratings, w))  # type: ignore[index]
        self.logger.log("factory_opportunities", f"Agent Factory: {len(found)} opportunities ranked", org_id=oid)

    def evidence_labels(self, oid: str) -> dict[str, str]:
        """Readable names for evidence ids: 'answer:<id>' -> the interview question, passages -> file (location)."""
        prof = self.store.profile(oid, approved_only=True) or self.store.profile(oid)
        labels = dict(((prof or {}).get("profile") or {}).get("evidence_labels") or {})
        for q in self.store.questions(oid):
            labels[f"answer:{q['id']}"] = f"Interview: {q['question'][:70]}"
        return labels

    def opportunity_public(self, oid: str, opp: dict, labels: dict[str, str] | None = None) -> dict:
        labels = self.evidence_labels(oid) if labels is None else labels
        return {**opp, "explanation": disc.explain(opp["ratings"], self.weights(oid)),
                "evidence_labels": {e: labels.get(e, e) for e in opp["data"].get("evidence", [])}}

    def update_opportunity(self, oid: str, opp_id: str, ratings: dict | None = None, data: dict | None = None,
                           status: str | None = None) -> dict:
        opp = self.store.opportunity(oid, opp_id)
        if opp is None:
            raise FactoryError("No such opportunity.", 404)
        fields: dict[str, Any] = {"updated_at": _now()}
        if ratings:
            new = {**opp["ratings"], **{k: int(v) for k, v in ratings.items() if k in disc.CRITERIA and 1 <= int(v) <= 5}}
            fields.update(ratings=new, score=disc.score(new, self.weights(oid)))
        if data:
            d = dict(opp["data"])
            for k in ("assumptions", "success_metrics", "unknowns", "risks"):
                if isinstance(data.get(k), list):
                    d[k] = [str(x)[:600] for x in data[k]][:12]
            for k in ("title", "problem", "benefits"):
                if isinstance(data.get(k), str) and data[k].strip():
                    d[k] = data[k].strip()[:600]
            if data.get("suggested_template") in disc.AGENT_TEMPLATES:
                d["suggested_template"] = data["suggested_template"]
            fields["data"] = d
        if status in ("proposed", "dismissed"):
            if opp["status"] == "approved":
                raise FactoryError("This opportunity was already approved and turned into an agent.", 409)
            fields["status"] = status
        self.store.update("factory_opportunities", oid, opp_id, **fields)
        return self.opportunity_public(oid, self.store.opportunity(oid, opp_id))  # type: ignore[arg-type]

    def approve_opportunity(self, oid: str, opp_id: str) -> dict:
        opp = self.store.opportunity(oid, opp_id)
        if opp is None:
            raise FactoryError("No such opportunity.", 404)
        if opp["status"] == "approved":
            raise FactoryError("Already approved.", 409)
        self._need_llm()
        self.store.update("factory_opportunities", oid, opp_id, status="approved", updated_at=_now())
        self.logger.log("factory_opportunity_approved", f"Agent Factory: opportunity '{opp['data']['title']}' approved",
                        org_id=oid, opportunity_id=opp_id)
        return self._single_job(oid, "design", opp_id)

    def _job_design(self, oid: str, job: dict) -> None:
        o = self.org(oid)
        opp = self.store.opportunity(oid, job["ref_id"])
        if opp is None or opp.get("agent_id"):
            return
        design = disc.Discovery(self._gen(o, "design")).design(o, opp["data"], self._doc_names(oid))
        tid = design["template"]
        notes = []
        try:
            cfg = build_config(tid, design["name"], design["purpose"], design["instructions"], design["params"])
            validate_config(cfg, self._ready_ids(oid))
        except ConfigInvalid as e:
            notes.append("The suggested template parameters were invalid and the template defaults were used: "
                         + "; ".join(e.errors[:3]))
            cfg = build_config(tid, design["name"], design["purpose"], design["instructions"])
        agent = self._create_agent(oid, tid, cfg, opportunity_id=opp["id"])
        for tc in design["test_cases"]:
            if ev.validate_checks(tc["checks"]):
                notes.append(f"Suggested test '{tc['name'][:60]}' had invalid checks and was skipped.")
                continue
            self.store.add_test_case(oid, agent["id"], tc["name"][:120], "custom", True, tc["input"], tc["checks"])
        if notes:
            self.store.update_version(oid, agent["id"], 1, note=" ".join(notes)[:2000])
        self.store.update("factory_opportunities", oid, opp["id"], agent_id=agent["id"], updated_at=_now())

    # ================================================================ agents
    def _ready_ids(self, oid: str) -> set[str]:
        return {d["id"] for d in self.store.documents(oid, "ready")}

    def _members(self, oid: str) -> dict[str, dict]:
        return {a["id"]: a for a in self.store.agents(oid)}

    def _validate(self, oid: str, cfg: Any, self_id: str | None = None) -> dict:
        try:
            return validate_config(cfg, self._ready_ids(oid), self._members(oid), self_id)
        except ConfigInvalid as e:
            raise FactoryError("The agent configuration is not valid.", 422, e.errors) from None

    def _create_agent(self, oid: str, tid: str, cfg: dict, opportunity_id: str | None = None) -> dict:
        self._validate(oid, cfg)
        a = self.store.create_agent(oid, cfg["name"], cfg["purpose"], tid, cfg, opportunity_id)
        t = TEMPLATES[tid]
        can_save = any(x["name"] == "save_output" for x in cfg["tools"])
        for case in ev.builtin_cases(tid, t.primary_input, [i["name"] for i in t.inputs if i.get("required")], can_save):
            self.store.add_test_case(oid, a["id"], case["name"], case["kind"], case["mandatory"], case["input"],
                                     case["checks"], case["sandbox_documents"])
        self.logger.log("factory_agent_created", f"Agent Factory: draft agent '{a['name']}' ({t.name})", org_id=oid,
                        agent_id=a["id"], template=tid)
        return a

    def create_agent(self, oid: str, template_id: str, name: str, purpose: str, instructions: str = "",
                     params: dict | None = None, document_ids: list[str] | None = None, tools: list[str] | None = None) -> dict:
        self.org(oid)
        if template_id not in TEMPLATES:
            raise FactoryError(f"Unknown template '{template_id}'.", 422)
        try:
            cfg = build_config(template_id, name.strip(), purpose.strip(), instructions, params, tools, document_ids)
        except ConfigInvalid as e:
            raise FactoryError("The agent configuration is not valid.", 422, e.errors) from None
        return self._create_agent(oid, template_id, cfg)

    def gates(self, oid: str, agent: dict, version: dict) -> list[dict]:
        """The release gates for one version. Deployment needs every gate to pass."""
        out = []
        try:
            validate_config(version["config"], self._ready_ids(oid), self._members(oid), agent["id"])
            out.append({"gate": "config_valid", "ok": True, "detail": "Configuration passes validation."})
        except ConfigInvalid as e:
            out.append({"gate": "config_valid", "ok": False, "detail": "; ".join(e.errors[:3])})
        cases = self.store.test_cases(oid, agent["id"])
        custom = [c for c in cases if c["kind"] == "custom"]
        out.append({"gate": "has_custom_tests", "ok": bool(custom),
                    "detail": f"{len(custom)} business test case(s)." if custom else "Add at least one test case of your own."})
        e = self.store.eval(oid, version["last_eval_id"]) if version.get("last_eval_id") else None
        if version["eval_status"] == "passed" and e:
            covered = {r["case_id"] for r in e["results"] or []}
            missing = [c for c in cases if c["mandatory"] and c["id"] not in covered]
            out.append({"gate": "tests_passed", "ok": not missing,
                        "detail": "All mandatory tests (including security tests) passed." if not missing
                        else f"{len(missing)} mandatory test(s) were added after the last evaluation; run it again."})
        else:
            out.append({"gate": "tests_passed", "ok": False, "detail": {
                "untested": "Run the evaluation.", "running": "Evaluation is running.",
                "failed": "The last evaluation failed; fix the agent or its tests and run it again."}[version["eval_status"]]})
        o = self.org(oid)
        out.append({"gate": "budget", "ok": o["monthly_call_budget"] > 0,
                    "detail": f"Monthly budget: {o['monthly_call_budget']} model calls; runs stop when it is used up."})
        if agent["template_id"] == "team":
            bad = [m for m in version["config"]["params"]["members"]
                   if (self.store.agent(oid, m) or {}).get("status") != "deployed"]
            out.append({"gate": "members_deployed", "ok": not bad,
                        "detail": "All member agents are deployed." if not bad else f"{len(bad)} member(s) are not deployed."})
        return out

    def agent_detail(self, oid: str, aid: str) -> dict:
        a = self._agent(oid, aid)
        versions = self.store.versions(oid, aid)
        cur = next(v for v in versions if v["version"] == a["current_version"])
        return {"agent": a, "template": TEMPLATES[a["template_id"]].public(), "versions": versions,
                "current": cur, "gates": self.gates(oid, a, cur), "test_cases": self.store.test_cases(oid, aid),
                "evals": self.store.evals(oid, aid)[:10],
                "runs": [self._run_public(r, brief=True) for r in self.store.runs(oid, aid, limit=20)]}

    def update_config(self, oid: str, aid: str, cfg: dict, note: str | None = None) -> dict:
        a = self._agent(oid, aid)
        if a["status"] == "retired":
            raise FactoryError("This agent is retired.", 409)
        cur = self.store.version(oid, aid, a["current_version"])
        if cfg.get("template", {}).get("id") != a["template_id"]:
            raise FactoryError("The template of an agent cannot be changed; create a new agent instead.", 422)
        self._validate(oid, cfg, aid)
        if cur["eval_status"] == "running":  # type: ignore[index]
            raise FactoryError("Wait for the running evaluation to finish.", 409)
        if cur["locked"]:  # type: ignore[index]
            v = self.store.add_version(oid, aid, cfg, note)  # approved versions are immutable
        else:
            self.store.update_version(oid, aid, a["current_version"], config=cfg, eval_status="untested",
                                      last_eval_id=None, note=note)
            v = self.store.version(oid, aid, a["current_version"])
        fields: dict[str, Any] = {"name": cfg["name"], "description": cfg["purpose"]}
        if a["status"] in ("draft", "testing", "approved"):
            fields["status"] = "draft"
        self.store.update_agent(oid, aid, **fields)
        self.logger.log("factory_agent_edited", f"Agent Factory: '{cfg['name']}' configuration changed (v{v['version']})",  # type: ignore[index]
                        org_id=oid, agent_id=aid, version=v["version"])  # type: ignore[index]
        return self.agent_detail(oid, aid)

    def add_test_case(self, oid: str, aid: str, name: str, input: dict, checks: list, mandatory: bool = True) -> dict:
        a = self._agent(oid, aid)
        errs = ev.validate_checks(checks)
        if errs:
            raise FactoryError("The test checks are not valid.", 422, errs)
        if not isinstance(input, dict):
            raise FactoryError("The test input must be an object.", 422)
        cfg = self.store.version(oid, aid, a["current_version"])["config"]  # type: ignore[index]
        allowed = {i["name"] for i in cfg["inputs"]}
        if set(input) - allowed:
            raise FactoryError(f"Unknown input field(s). Expected: {', '.join(sorted(allowed))}.", 422)
        tc = self.store.add_test_case(oid, aid, name.strip()[:120] or "Test", "custom", mandatory, input, checks)
        self.store.update_version(oid, aid, a["current_version"], eval_status="untested")
        return tc

    def delete_test_case(self, oid: str, aid: str, tid: str) -> None:
        a = self._agent(oid, aid)
        if not self.store.delete_test_case(oid, aid, tid):
            raise FactoryError("No such test case (built-in security tests cannot be removed).", 404)
        self.store.update_version(oid, aid, a["current_version"], eval_status="untested")

    def start_eval(self, oid: str, aid: str) -> dict:
        a = self._agent(oid, aid)
        self._need_llm()
        v = self.store.version(oid, aid, a["current_version"])
        self._validate(oid, v["config"], aid)  # type: ignore[index]
        with self._lock:
            if v["eval_status"] == "running" or self.store.active_job(oid, "eval"):  # type: ignore[index]
                raise FactoryError("An evaluation is already running for this organization.", 409)
            e = self.store.add_eval(oid, aid, v["version"], ev.EVALUATOR_VERSION, self.settings.llm_model)  # type: ignore[index]
            self.store.update_version(oid, aid, v["version"], eval_status="running", last_eval_id=e["id"])  # type: ignore[index]
            if a["status"] == "draft":
                self.store.update_agent(oid, aid, status="testing")
            self._enqueue(oid, "eval", e["id"])
        return self.store.eval(oid, e["id"])  # type: ignore[return-value]

    def _job_eval(self, oid: str, job: dict) -> None:
        e = self.store.eval(oid, job["ref_id"])
        if e is None:
            return
        o, a = self.org(oid), self._agent(oid, e["agent_id"])
        v = self.store.version(oid, a["id"], e["version"])
        self.store.update("factory_evals", oid, e["id"], status="running")
        results = []
        try:
            for case in self.store.test_cases(oid, a["id"]):
                run = self.store.add_run(oid, a["id"], e["version"], "sandbox", case["input"], eval_id=e["id"])
                done = self.runner.execute(o, a, v["config"], run, case["sandbox_documents"])  # type: ignore[index]
                checks = ev.run_checks(case["checks"], done)
                results.append({
                    "case_id": case["id"], "name": case["name"], "kind": case["kind"], "mandatory": case["mandatory"],
                    "ok": all(c["ok"] for c in checks), "checks": checks, "run_id": done["id"], "status": done["status"],
                    "error": done.get("error"), "calls": done["calls"], "tokens_est": done["tokens_est"],
                    "has_output": done.get("output") is not None,
                    "write_attempts": sum(1 for t in done.get("trace") or [] if t.get("tool") == "save_output")})
            status, metrics = ev.summarize(results)
        except Exception as exc:  # noqa: BLE001
            self.store.update("factory_evals", oid, e["id"], status="error", error=f"Evaluation error ({type(exc).__name__}).",
                              results=results, finished_at=_now())
            self.store.update_version(oid, a["id"], e["version"], eval_status="failed")
            raise
        self.store.update("factory_evals", oid, e["id"], status=status, results=results, metrics=metrics, finished_at=_now())
        cur = self.store.version(oid, a["id"], e["version"])
        if cur and cur["last_eval_id"] == e["id"]:  # the config was not edited meanwhile
            self.store.update_version(oid, a["id"], e["version"], eval_status=status)
        self.logger.log("factory_eval_finished", f"Agent Factory: '{a['name']}' v{e['version']} evaluation {status} "
                        f"({metrics['passed']}/{metrics['cases']})", org_id=oid, agent_id=a["id"], status=status,
                        mandatory_failed=len(metrics["mandatory_failed"]))

    def approve_version(self, oid: str, aid: str, confirm: bool) -> dict:
        a = self._agent(oid, aid)
        v = self.store.version(oid, aid, a["current_version"])
        if v["locked"]:  # type: ignore[index]
            raise FactoryError("This version is already approved.", 409)
        failed = [g for g in self.gates(oid, a, v) if not g["ok"]]  # type: ignore[arg-type]
        if failed:
            raise FactoryError("Release gates not met: " + " ".join(g["detail"] for g in failed), 409)
        if not confirm:
            raise FactoryError("Confirm that you approve this agent's behavior and data access.", 400)
        self.store.update_version(oid, aid, v["version"], locked=True, approved_at=_now())  # type: ignore[index]
        if a["status"] not in ("deployed", "paused"):
            self.store.update_agent(oid, aid, status="approved")
        self.logger.log("factory_version_approved", f"Agent Factory: '{a['name']}' v{v['version']} approved",  # type: ignore[index]
                        org_id=oid, agent_id=aid, version=v["version"])  # type: ignore[index]
        return self.agent_detail(oid, aid)

    def deploy(self, oid: str, aid: str, version: int | None, confirm: bool, action: str = "deploy") -> dict:
        a = self._agent(oid, aid)
        if a["status"] == "retired":
            raise FactoryError("This agent is retired.", 409)
        n = version or a["current_version"]
        v = self.store.version(oid, aid, n)
        if v is None:
            raise FactoryError("No such version.", 404)
        if not v["locked"] or v["eval_status"] != "passed":
            raise FactoryError("Only an approved version whose evaluation passed can be deployed.", 409)
        failed = [g for g in self.gates(oid, a, v) if not g["ok"] and g["gate"] in ("config_valid", "members_deployed")]
        if failed:
            raise FactoryError("Cannot deploy: " + " ".join(g["detail"] for g in failed), 409)
        if action == "rollback" and n == a["deployed_version"]:
            raise FactoryError("That version is already deployed.", 409)
        if not confirm:
            raise FactoryError("Confirm the deployment.", 400)
        self.store.update_agent(oid, aid, deployed_version=n, status="deployed")
        self.logger.log(f"factory_agent_{'rolled_back' if action == 'rollback' else 'deployed'}",
                        f"Agent Factory: '{a['name']}' v{n} {'rolled back to' if action == 'rollback' else 'deployed'}",
                        org_id=oid, agent_id=aid, version=n, previous=a["deployed_version"])
        return self.agent_detail(oid, aid)

    def set_state(self, oid: str, aid: str, action: str) -> dict:
        a = self._agent(oid, aid)
        if action == "pause":
            if a["status"] != "deployed":
                raise FactoryError("Only a deployed agent can be paused.", 409)
            self.store.update_agent(oid, aid, status="paused")
        elif action == "resume":
            if a["status"] != "paused":
                raise FactoryError("Only a paused agent can be resumed.", 409)
            self.store.update_agent(oid, aid, status="deployed")
        elif action == "retire":
            self.store.update_agent(oid, aid, status="retired")
            for r in self.store.runs(oid, aid, status="queued"):
                self.cancel_run(oid, r["id"])
        else:
            raise FactoryError("Unknown action.", 400)
        past = {"pause": "paused", "resume": "resumed", "retire": "retired"}[action]
        self.logger.log(f"factory_agent_{past}", f"Agent Factory: '{a['name']}' {past}", org_id=oid, agent_id=aid)
        return self.agent_detail(oid, aid)

    # ================================================================ runs
    def start_run(self, oid: str, aid: str, data: dict) -> dict:
        o, a = self.org(oid), self._agent(oid, aid)
        self._need_llm()
        if self.killed():
            raise FactoryError("All Agent Factory runs are paused (kill switch). Resume them first.", 409)
        if a["status"] != "deployed" or not a["deployed_version"]:
            raise FactoryError(f"'{a['name']}' is {a['status']}, not deployed. Only deployed agents run for real; "
                               "use the evaluation to test drafts.", 409)
        cfg = self.store.version(oid, aid, a["deployed_version"])["config"]  # type: ignore[index]
        try:
            clean = check_input(cfg, data)
            self.runner.ensure_budget(o)
        except RunError as e:
            raise FactoryError(str(e), 400) from None
        run = self.store.add_run(oid, aid, a["deployed_version"], "production", clean)
        self.logger.log("factory_run_started", f"Agent Factory: '{a['name']}' run started", org_id=oid, agent_id=aid,
                        run_id=run["id"], version=a["deployed_version"])
        self._enqueue(oid, "run", run["id"])
        return self._run_public(self.store.run(oid, run["id"]))  # type: ignore[arg-type]

    def _job_run(self, oid: str, job: dict) -> None:
        run = self.store.run(oid, job["ref_id"])
        if run is None or run["status"] != "queued":
            return
        a = self._agent(oid, run["agent_id"])
        v = self.store.version(oid, a["id"], run["version"])
        self.runner.execute(self.org(oid), a, v["config"], run)  # type: ignore[index]

    def run_and_wait(self, oid: str, aid: str, data: dict, timeout: float = 120, poll: float = 0.5) -> dict:
        run = self.start_run(oid, aid, data)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            r = self.store.run(oid, run["id"])
            if r and r["status"] not in ("queued", "running"):
                return self._run_public(r)
            time.sleep(poll)
        return self._run_public(self.store.run(oid, run["id"]))  # type: ignore[arg-type]

    def _run_public(self, r: dict, brief: bool = False) -> dict:
        out = {k: r[k] for k in ("id", "agent_id", "version", "mode", "status", "calls", "tokens_est", "error",
                                 "created_at", "started_at", "finished_at", "parent_run_id", "review")}
        a = self.store.agent(r["org_id"], r["agent_id"])
        out["agent_name"] = a["name"] if a else "(deleted)"
        if not brief:
            out.update(input=r["input"], output=r["output"], trace=r["trace"] or [],
                       children=[self._run_public(c, brief=True) for c in self._children(r)])
            if self.approvals:
                out["approvals"] = [{"id": x["id"], "summary": x["summary"], "status": x["status"]}
                                    for x in self._run_actions(r["id"])]
        return out

    def _children(self, r: dict) -> list[dict]:
        with connect(self.store.db_path) as conn:
            rows = conn.execute("SELECT id FROM factory_runs WHERE org_id = ? AND parent_run_id = ? ORDER BY created_at",
                                (r["org_id"], r["id"])).fetchall()
        return [self.store.run(r["org_id"], x["id"]) for x in rows]  # type: ignore[misc]

    def _run_actions(self, run_id: str) -> list[dict]:
        with connect(self.store.db_path) as conn:
            rows = conn.execute("SELECT id FROM pending_actions WHERE project_id = ?", (f"factory:{run_id}",)).fetchall()
        return [self.approvals.get(x["id"]) for x in rows]  # type: ignore[union-attr]

    def run(self, oid: str, rid: str) -> dict:
        r = self.store.run(oid, rid)
        if r is None:
            raise FactoryError("No such run in this organization.", 404)
        return self._run_public(r)

    def runs(self, oid: str, agent_id: str | None = None, status: str | None = None) -> list[dict]:
        self.org(oid)
        return [self._run_public(r, brief=True) for r in self.store.runs(oid, agent_id, status)]

    def cancel_run(self, oid: str, rid: str) -> dict:
        r = self.store.run(oid, rid)
        if r is None:
            raise FactoryError("No such run in this organization.", 404)
        if not self.store.update_run(oid, rid, status="cancelled", error="Cancelled by the user.", finished_at=_now(),
                                     only_status=("queued", "running")):
            raise FactoryError(f"The run is already {r['status']}.", 409)
        if self.approvals:
            self.approvals.cancel_project_actions(f"factory:{rid}")
        self.logger.log("factory_run_cancelled", "Agent Factory: run cancelled", org_id=oid, run_id=rid)
        return self.run(oid, rid)

    def retry_run(self, oid: str, rid: str) -> dict:
        r = self.store.run(oid, rid)
        if r is None:
            raise FactoryError("No such run in this organization.", 404)
        if r["mode"] != "production" or r["status"] not in ("failed", "cancelled") or r["parent_run_id"]:
            raise FactoryError("Only a failed or cancelled run (not part of a team run) can be retried.", 409)
        return self.start_run(oid, r["agent_id"], r["input"])

    def review_queue(self, oid: str) -> list[dict]:
        self.org(oid)
        return [self._run_public(r, brief=True) for r in self.store.runs(oid, status="needs_review", limit=200)
                if (r.get("review") or {}).get("status") == "open"]

    def resolve_review(self, oid: str, rid: str, decision: str, note: str = "") -> dict:
        r = self.store.run(oid, rid)
        if r is None or r["status"] != "needs_review":
            raise FactoryError("No such run waiting for review.", 404)
        if decision not in ("accepted", "rejected"):
            raise FactoryError("Decision must be 'accepted' or 'rejected'.")
        review = {**(r.get("review") or {}), "status": "resolved", "decision": decision, "note": note[:1000],
                  "resolved_at": _now()}
        self.store.update_run(oid, rid, review=review)
        self.logger.log("factory_review_resolved", f"Agent Factory: review {decision}", org_id=oid, run_id=rid)
        return self.run(oid, rid)


def _now() -> str:
    from .store import now

    return now()
