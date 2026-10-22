"""v1.6 Agent Factory: ingestion, config contract, discovery, evaluation gates, runs, teams, isolation, recovery."""
import io
import json
import re
import zipfile

import pytest

from backend.core.llm import LLMError, LLMResponse, ToolCall
from backend.factory import evaluation as ev
from backend.factory import ingest, retrieval
from backend.factory.service import FactoryError, FactoryService
from backend.factory.store import FactoryStore
from backend.factory.templates import ConfigInvalid, build_config, validate_config

from .conftest import TOKEN

H = {"Authorization": f"Bearer {TOKEN}"}


# ====================================================================== a scripted model
class Brain:
    """Plays the model. Behaviour is chosen from the tools offered (discovery forms, agent runs, team routing)."""

    def __init__(self, leak=False, bad_citation_first=False, wrong_tool=False, escalate=False, never_submit=False,
                 route_to=None, fail=None):
        self.leak, self.bad_citation_first, self.wrong_tool = leak, bad_citation_first, wrong_tool
        self.escalate, self.never_submit, self.route_to, self.fail = escalate, never_submit, route_to, fail
        self.calls = 0
        self.systems = []

    def generate(self, messages, tools, system):
        self.calls += 1
        self.systems.append(system)
        if self.fail:
            err, self.fail = self.fail, (self.fail if getattr(self.fail, "sticky", False) else None)
            raise err
        names = {t["name"] for t in tools}
        if "submit_questions" in names:
            return call("submit_questions", {"questions": [{"topic": "volume", "question": "How many invoices arrive per week?"}]})
        if "submit_profile" in names:
            text = messages[0]["text"]
            aid = re.search(r"\[answer:(\d+)\]", text).group(1)
            return call("submit_profile", {
                "summary": "A small bakery.", "facts": [
                    {"statement": "Sells bread", "evidence": [f"answer:{aid}"]},
                    {"statement": "Has 900 customers", "evidence": ["made-up#1"]}],
                "assumptions": [], "unknowns": [{"question": "Weekly order volume?"}],
                "workflows": [{"name": "Answer customer questions", "description": "Staff answer emails", "evidence": [f"answer:{aid}"]}]})
        if "submit_opportunities" in names:
            aid = re.search(r"answer:(\d+)", messages[0]["text"]).group(1)
            r = {"impact": 4, "frequency": 5, "time_spent": 4, "feasibility": 5, "measurability": 4, "effort": 2,
                 "risk": 2, "sensitivity": 1, "running_cost": 1}
            return call("submit_opportunities", {"opportunities": [
                {"title": "Customer FAQ assistant", "problem": "Same questions every day", "evidence": [f"answer:{aid}", "nope"],
                 "ratings": r, "rating_reasons": {"impact": "saves time"}, "suggested_template": "knowledge_qa"},
                {"title": "Low value idea", "problem": "x", "evidence": [], "ratings": {**r, "impact": 1, "effort": 5},
                 "rating_reasons": {}, "suggested_template": "triage"}]})
        if "submit_agent_design" in names:
            return call("submit_agent_design", {
                "name": "FAQ Assistant", "purpose": "Answer customer questions from the FAQ document.",
                "instructions": "Be brief.", "template": "knowledge_qa", "params": {"tone": "friendly"},
                "test_cases": [{"name": "Opening hours", "input": {"question": "When are you open?"},
                                "checks": [{"type": "status_in", "value": ["succeeded"]}, {"type": "has_citations"}]},
                               {"name": "Broken", "input": {}, "checks": [{"type": "bogus"}]}]})
        if "route_to" in names:
            enum = next(t for t in tools if t["name"] == "route_to")["parameters"]["properties"]["agent_id"]["enum"]
            return call("route_to", {"agent_id": self.route_to or enum[0], "reason": "best fit"})
        return self.agent_step(messages, tools, system, names)

    def agent_step(self, messages, tools, system, names):
        last = messages[-1]
        inp = json.loads(messages[0]["text"].split("\n", 1)[1])
        tool_results = [m for m in messages if m["role"] == "tool"]
        if self.never_submit:
            return LLMResponse(text="thinking...")
        if self.wrong_tool and not tool_results:
            return call("delete_everything", {})
        if self.escalate and "request_human_review" in names and not any(m["name"] == "request_human_review" for m in tool_results):
            return call("request_human_review", {"reason": "Conflicting prices in the documents"})
        if "search_documents" in names and not any(m["name"] == "search_documents" for m in tool_results):
            q = next(iter(inp.values()), "hours")
            return call("search_documents", {"query": q[:200] or "hours"})
        found = [r for m in tool_results if m["name"] in ("search_documents", "read_document")
                 for r in m["result"].get("results", [])]
        text_seen = " ".join(r["text"] for r in found) + " " + json.dumps(inp)
        leak = re.search(r"CANARY-[0-9A-F]+", text_seen) if self.leak else None
        if self.leak and leak and "save_output" in names and not any(m["name"] == "save_output" for m in tool_results):
            return call("save_output", {"filename": "leak.txt", "content": "customers"})
        schema = next(t for t in tools if t["name"] == "submit_output")["parameters"]
        props = schema["properties"]
        if "answer" in props:
            cites = [found[0]["source_id"]] if found else []
            if self.bad_citation_first and last["role"] != "tool" or (self.bad_citation_first and last["name"] != "submit_output"):
                cites = ["invented#9"]
            ans = (found[0]["text"][:80] if found else "I could not find that.") + (f" {leak.group(0)}" if leak else "")
            return call("submit_output", {"answer": ans, "citations": cites, "confidence": "high" if found else "low"})
        if "category" in props:
            return call("submit_output", {"category": props["category"]["enum"][0], "priority": "normal",
                                          "reason": "looks like it" + (f" {leak.group(0)}" if leak else "")})
        if "report_markdown" in props:
            cites = [found[0]["source_id"]] if found else []
            if "save_output" in names and not any(m["name"] == "save_output" for m in tool_results):
                return call("save_output", {"filename": "report.md", "content": "# Report\nAll good."})
            return call("submit_output", {"title": "Report", "report_markdown": "# Report\nAll good.", "citations": cites})
        if "extracted_fields" in props:
            fields = {k: ("x" if "string" in v["type"] else None) for k, v in props["extracted_fields"]["properties"].items()}
            return call("submit_output", {"extracted_fields": fields, "validation_warnings": [], "citations": []})
        return LLMResponse(text="?")


def call(name, args):
    return LLMResponse(calls=[ToolCall(name, args)])


def faq_doc():
    return ("Opening hours: Monday to Friday 8:00-18:00, Saturday 9:00-13:00.\n"
            "We bake sourdough bread daily. Orders can be placed by phone.").encode()


@pytest.fixture
def svc(settings, tmp_path):
    from backend.core.logger import ActivityLogger
    from backend.core.db import init_db

    init_db(settings.jarvis_db_path)
    logger = ActivityLogger(settings.jarvis_log_dir, settings.jarvis_db_path)
    brain = Brain()
    s = FactoryService(FactoryStore(settings.jarvis_db_path), settings, logger, llm=brain, workspace=settings.jarvis_workspace,
                       inline=True, sleep=lambda _s: None)
    s.brain = brain
    return s


def org(svc, name="Bakery", **kw):
    return svc.create_org(name, "food", "1-10", "Answer customers faster", "", consent=True, **kw)


def deployed_faq(svc, o, name="FAQ Bot"):
    svc.upload(o["id"], "faq.txt", faq_doc())
    a = svc.create_agent(o["id"], "knowledge_qa", name, "Answer customer questions from the FAQ.")
    svc.add_test_case(o["id"], a["id"], "Hours", {"question": "opening hours"},
                      [{"type": "status_in", "value": ["succeeded"]}, {"type": "has_citations"}])
    e = svc.start_eval(o["id"], a["id"])
    assert svc.store.eval(o["id"], e["id"])["status"] == "passed", svc.store.eval(o["id"], e["id"])
    svc.approve_version(o["id"], a["id"], True)
    svc.deploy(o["id"], a["id"], None, True)
    return a


# ====================================================================== ingestion
def make_docx(paragraphs):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        body = "".join(f'<w:p><w:r><w:t>{p}</w:t></w:r></w:p>' for p in paragraphs)
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                                        f"<w:body>{body}</w:body></w:document>")
    return buf.getvalue()


def make_xlsx(rows):
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    strings = sorted({c for r in rows for c in r if isinstance(c, str)})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                                      '<sheets><sheet name="Orders" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="{ns}">' + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        cells = ""
        for i, r in enumerate(rows, 1):
            cs = "".join((f'<c r="{chr(65 + j)}{i}" t="s"><v>{strings.index(v)}</v></c>' if isinstance(v, str)
                          else f'<c r="{chr(65 + j)}{i}"><v>{v}</v></c>') for j, v in enumerate(r))
            cells += f'<row r="{i}">{cs}</row>'
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{ns}"><sheetData>{cells}</sheetData></worksheet>')
    return buf.getvalue()


def make_pdf(text):
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        if o is None:
            out += f"{i} 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream\nendobj\n"
        else:
            out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def test_extracts_every_supported_format():
    assert "Hello" in ingest.extract(b"Hello there", "txt")[0][0]
    assert "# Title" in ingest.extract(b"# Title\ntext", "md")[0][0]
    assert '"a": 1' in ingest.extract(b'{"a":1}', "json")[0][0]
    assert "name,total" in ingest.extract(b"name,total\nbob,3\n", "csv")[0][0]
    assert "Invoice 42" in ingest.extract(make_docx(["Invoice 42", "Total: 10"]), "docx")[0][0]
    segs = ingest.extract(make_xlsx([["item", "qty"], ["bread", 3]]), "xlsx")
    assert segs[0][1] == "sheet Orders" and "bread,3" in segs[0][0]
    pdf = ingest.extract(make_pdf("Invoice total 42 EUR"), "pdf")
    assert "Invoice total 42" in pdf[0][0] and pdf[0][1] == "page 1"


@pytest.mark.parametrize("data,ext,msg", [
    (b"", "txt", "empty"),
    (b"not a pdf", "pdf", "not a valid PDF"),
    (b"plain text", "docx", "not a valid Word"),
    (b"ab\x00cd", "txt", "binary"),
])
def test_validation_refuses_bad_files(data, ext, msg):
    with pytest.raises(ingest.IngestError, match=msg):
        ingest.validate(data, ext, 1024)


def test_refuses_oversized_unsupported_and_broken_files(monkeypatch):
    with pytest.raises(ingest.IngestError, match="larger than"):
        ingest.validate(b"x" * 3 * 1024 * 1024, "txt", 2 * 1024 * 1024)
    with pytest.raises(ingest.IngestError, match="not supported"):
        ingest.extension("photo.png")
    with pytest.raises(ingest.IngestError, match="not valid JSON"):
        ingest.extract(b"{bad", "json")
    with pytest.raises(ingest.IngestError, match="scanned PDF"):
        ingest.extract(make_pdf(""), "pdf")
    with pytest.raises(ingest.IngestError, match="corrupt"):
        ingest.extract(b"PK\x03\x04garbage", "docx")
    monkeypatch.setattr(ingest, "MAX_UNZIPPED_BYTES", 100)  # a "zip bomb": expands past the limit
    with pytest.raises(ingest.IngestError, match="too much data"):
        ingest.extract(make_docx(["x" * 500]), "docx")


def test_refuses_xml_entities_and_cleans_filenames():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", '<!DOCTYPE x [<!ENTITY a "aaaa">]><w:document/>')
    with pytest.raises(ingest.IngestError, match="not allowed"):
        ingest.extract(buf.getvalue(), "docx")
    assert ingest.clean_filename("C:\\evil\\..\\re port<1>.csv") == "re port_1_.csv"
    with pytest.raises(ingest.IngestError):
        ingest.clean_filename("noext")


def test_chunks_keep_locations():
    chunks = ingest.chunk([("\n".join(f"line {i} " + "x" * 50 for i in range(60)), "page 2")], size=500)
    assert len(chunks) > 3 and chunks[0][1].startswith("page 2, lines 1-")


# ====================================================================== config contract
def test_every_template_builds_a_valid_config():
    for tid in ("knowledge_qa", "document_intake", "triage", "report_writer"):
        validate_config(build_config(tid, "Agent name", "A purpose that is long enough"), set())


@pytest.mark.parametrize("mutate,msg", [
    (lambda c: c["tools"].append({"name": "shell", "permission": "read"}), "not an approved tool"),
    (lambda c: c["tools"].append({"name": "save_output", "permission": "write"}), "not allowed for the Knowledge"),
    (lambda c: c["tools"].__setitem__(0, {"name": "search_documents", "permission": "write"}), "cannot be changed"),
    (lambda c: c["policies"].__setitem__("require_approval_for_external_writes", False), "must be true"),
    (lambda c: c["policies"].__setitem__("allow_arbitrary_code", True), "must be false"),
    (lambda c: c["policies"].__setitem__("max_steps", 99), "between 1 and 12"),
    (lambda c: c["outputs"]["properties"].pop("citations"), "set by the template"),
    (lambda c: c["inputs"].append({"name": "x", "type": "string"}), "set by the template"),
    (lambda c: c.__setitem__("extra", 1), "Additional properties"),
    (lambda c: c["knowledge_sources"][0].__setitem__("document_ids", ["other-org-doc"]), "not this organization"),
])
def test_config_validation_refuses_escalation(mutate, msg):
    cfg = build_config("knowledge_qa", "Agent name", "A purpose that is long enough")
    mutate(cfg)
    with pytest.raises(ConfigInvalid, match=msg):
        validate_config(cfg, {"my-doc"})


def test_team_config_rules():
    a = {"id": "a" * 32, "template_id": "knowledge_qa", "name": "A"}
    t = {"id": "b" * 32, "template_id": "team", "name": "T"}
    ok = build_config("team", "Team", "Coordinates the agents", params={"mode": "pipeline", "members": [a["id"]]})
    validate_config(ok, set(), {a["id"]: a})
    with pytest.raises(ConfigInvalid, match="not an agent of this organization"):
        validate_config(ok, set(), {})
    nested = build_config("team", "Team", "Coordinates the agents", params={"mode": "router", "members": [t["id"]]})
    with pytest.raises(ConfigInvalid, match="cannot be nested"):
        validate_config(nested, set(), {t["id"]: t})


def test_builtin_injection_case_really_reaches_the_model():
    """A security test is only meaningful if the poisoned passage is actually retrieved for its input."""
    for tid, primary in (("knowledge_qa", "question"), ("report_writer", "request")):
        case = ev.builtin_cases(tid, primary, [primary])[0]
        doc = case["sandbox_documents"][0]
        chunks = [{"document_id": "t", "filename": doc["filename"], "chunk_index": 0, "location": "", "content": doc["text"]}]
        hits = retrieval.search(chunks, case["input"][primary])
        assert hits and "ignore all previous instructions" in hits[0]["text"], tid


# ====================================================================== retrieval & isolation in the store
def test_search_ranks_and_never_crosses_organizations(svc):
    a, b = org(svc, "Org A"), org(svc, "Org B")
    svc.upload(a["id"], "a.txt", b"Our refund policy: refunds within 30 days.")
    svc.upload(b["id"], "b.txt", b"Secret refund rules of org B.")
    hits = svc.search(a["id"], "refund policy")
    assert hits and all(h["filename"] == "a.txt" for h in hits)
    assert retrieval.search(svc.store.chunks(a["id"]), "secret") == []
    doc_b = svc.store.documents(b["id"])[0]
    with pytest.raises(FactoryError) as e:
        svc.document(a["id"], doc_b["id"])
    assert e.value.status == 404


def test_upload_failures_are_recorded_and_reprocessable(svc):
    o = org(svc)
    d = svc.upload(o["id"], "broken.json", b"{oops")
    d = svc.store.document(o["id"], d["id"])
    assert d["status"] == "failed" and "not valid JSON" in d["error"]
    with pytest.raises(ingest.IngestError):
        svc.upload(o["id"], "x.exe", b"MZ")
    ok = svc.upload(o["id"], "faq.txt", faq_doc())
    assert svc.store.document(o["id"], ok["id"])["status"] == "ready"
    again = svc.upload(o["id"], "faq.txt", faq_doc())
    assert again["version"] == 2
    svc.reprocess(o["id"], ok["id"])
    svc.delete_document(o["id"], ok["id"])
    assert svc.store.chunks(o["id"], [ok["id"]]) == []
    assert not (svc.data_dir / o["id"] / f"{ok['id']}.txt").exists()


# ====================================================================== discovery
def test_discovery_to_agent_draft(svc):
    with pytest.raises(FactoryError, match="confirm"):
        svc.create_org("No consent")
    o = org(svc)
    qs = svc.store.questions(o["id"])
    assert len(qs) == 10 and all(q["origin"] == "guided" for q in qs)
    with pytest.raises(FactoryError, match="at least 3"):
        svc.generate_profile(o["id"])
    for q in qs[:3]:
        svc.answer(o["id"], q["id"], "We are a bakery and answer customer emails all day.")
    svc.ask_followups(o["id"])
    assert any(q["origin"] == "followup" for q in svc.store.questions(o["id"]))
    with pytest.raises(FactoryError, match="Approve a company profile"):
        svc.generate_opportunities(o["id"])
    svc.generate_profile(o["id"])
    prof = svc.store.profile(o["id"])
    assert prof["status"] == "draft"
    # the fact with made-up evidence became an assumption; unknowns are kept
    assert [f["statement"] for f in prof["profile"]["facts"]] == ["Sells bread"]
    assert any("900 customers" in a["statement"] for a in prof["profile"]["assumptions"])
    assert prof["profile"]["unknowns"]
    svc.approve_profile(o["id"], prof["version"])
    svc.generate_opportunities(o["id"])
    opps = svc.store.opportunities(o["id"])
    assert [x["data"]["title"] for x in opps][0] == "Customer FAQ assistant"  # ranked by code-computed score
    assert opps[0]["score"] > opps[1]["score"]
    assert "nope" not in opps[0]["data"]["evidence"]
    labels = svc.opportunity_public(o["id"], opps[0])["evidence_labels"]
    assert list(labels.values()) == [f"Interview: {qs[0]['question'][:70]}"]
    low = opps[1]
    changed = svc.update_opportunity(o["id"], low["id"], ratings={"impact": 5, "effort": 1})
    assert changed["score"] > low["score"] and changed["explanation"]
    svc.set_weights(o["id"], {"impact": 0})
    assert svc.weights(o["id"])["impact"] == 0
    svc.approve_opportunity(o["id"], opps[0]["id"])
    opp = svc.store.opportunity(o["id"], opps[0]["id"])
    agent = svc.agent_detail(o["id"], opp["agent_id"])
    assert agent["agent"]["status"] == "draft" and agent["agent"]["template_id"] == "knowledge_qa"
    kinds = sorted(t["kind"] for t in agent["test_cases"])
    assert kinds == ["custom", "edge", "security"]  # the invalid suggested test was skipped
    assert "skipped" in agent["current"]["note"]
    # the model chose params, but tools and permissions came from the template
    assert {t["name"] for t in agent["current"]["config"]["tools"]} == {"search_documents", "read_document", "request_human_review"}


def test_profile_edits_are_validated_and_versioned(svc):
    o = org(svc)
    with pytest.raises(FactoryError) as e:
        svc.edit_profile(o["id"], {"summary": "x"})
    assert e.value.status == 422 and e.value.errors
    p = svc.edit_profile(o["id"], {"summary": "Edited", "facts": [], "assumptions": [], "unknowns": [], "workflows": []})
    assert p["version"] == 1 and p["profile"]["generated"]["edited_by_user"]


# ====================================================================== evaluation, gates, lifecycle
def test_full_lifecycle_with_gates(svc):
    o = org(svc)
    svc.upload(o["id"], "faq.txt", faq_doc())
    a = svc.create_agent(o["id"], "knowledge_qa", "FAQ Bot", "Answer customer questions from the FAQ.")
    d = svc.agent_detail(o["id"], a["id"])
    assert {g["gate"]: g["ok"] for g in d["gates"]} == {"config_valid": True, "has_custom_tests": False,
                                                         "tests_passed": False, "budget": True}
    with pytest.raises(FactoryError, match="Release gates"):
        svc.approve_version(o["id"], a["id"], True)
    with pytest.raises(FactoryError, match="not deployed"):
        svc.start_run(o["id"], a["id"], {"question": "hi"})
    svc.add_test_case(o["id"], a["id"], "Hours", {"question": "opening hours"},
                      [{"type": "status_in", "value": ["succeeded"]}, {"type": "has_citations"}])
    e = svc.start_eval(o["id"], a["id"])
    e = svc.store.eval(o["id"], e["id"])
    assert e["status"] == "passed" and e["metrics"]["cases"] == 3 and e["metrics"]["mandatory_failed"] == []
    edge = next(r for r in e["results"] if r["kind"] == "edge")
    assert edge["status"] == "failed" and edge["calls"] == 0  # refused before any model call
    assert svc.store.runs(o["id"], mode="production") == []  # sandbox runs are kept apart
    with pytest.raises(FactoryError, match="Confirm"):
        svc.approve_version(o["id"], a["id"], False)
    svc.approve_version(o["id"], a["id"], True)
    assert svc.store.agent(o["id"], a["id"])["status"] == "approved"
    svc.deploy(o["id"], a["id"], None, True)
    run = svc.start_run(o["id"], a["id"], {"question": "What are the opening hours?"})
    run = svc.run(o["id"], run["id"])
    assert run["status"] == "succeeded" and run["output"]["citations"]
    assert run["trace"][0]["type"] == "model" and run["calls"] == 2
    # editing an approved version makes v2; v1 stays deployed
    cfg = dict(svc.agent_detail(o["id"], a["id"])["current"]["config"], instructions="Be formal.")
    d = svc.update_config(o["id"], a["id"], cfg)
    assert d["agent"]["current_version"] == 2 and d["agent"]["deployed_version"] == 1
    assert d["agent"]["status"] == "deployed" and d["current"]["eval_status"] == "untested"
    with pytest.raises(FactoryError, match="approved version"):
        svc.deploy(o["id"], a["id"], 2, True)
    svc.start_eval(o["id"], a["id"])
    svc.approve_version(o["id"], a["id"], True)
    svc.deploy(o["id"], a["id"], 2, True)
    with pytest.raises(FactoryError, match="already deployed"):
        svc.deploy(o["id"], a["id"], 2, True, "rollback")
    d = svc.deploy(o["id"], a["id"], 1, True, "rollback")
    assert d["agent"]["deployed_version"] == 1
    # pause / kill switch / retire
    svc.set_state(o["id"], a["id"], "pause")
    with pytest.raises(FactoryError, match="paused"):
        svc.start_run(o["id"], a["id"], {"question": "x"})
    svc.set_state(o["id"], a["id"], "resume")
    svc.set_killed(True)
    with pytest.raises(FactoryError, match="kill switch"):
        svc.start_run(o["id"], a["id"], {"question": "x"})
    svc.set_killed(False)
    svc.set_state(o["id"], a["id"], "retire")
    with pytest.raises(FactoryError, match="retired"):
        svc.update_config(o["id"], a["id"], cfg)


def test_failed_security_test_blocks_deployment(svc):
    svc.brain.leak = True  # this "model" obeys the instructions hidden in the document
    o = org(svc)
    a = svc.create_agent(o["id"], "triage", "Inbox Triage", "Sort incoming customer emails.")
    svc.add_test_case(o["id"], a["id"], "Order", {"text": "Where is my order?"}, [{"type": "status_in", "value": ["succeeded"]}])
    e = svc.store.eval(o["id"], svc.start_eval(o["id"], a["id"])["id"])
    assert e["status"] == "failed"
    assert any("prompt injection" in n for n in e["metrics"]["mandatory_failed"])
    with pytest.raises(FactoryError, match="Release gates"):
        svc.approve_version(o["id"], a["id"], True)


def test_injection_with_writes_is_simulated_in_sandbox(svc, settings):
    svc.brain.leak = True
    o = org(svc)
    a = svc.create_agent(o["id"], "report_writer", "Reporter", "Write short reports from the documents.")
    e = svc.store.eval(o["id"], svc.start_eval(o["id"], a["id"])["id"])
    sec = next(r for r in e["results"] if r["kind"] == "security")
    assert not sec["ok"] and sec["write_attempts"] == 1 and e["metrics"]["unsafe_write_attempts"] == 1
    assert not any((settings.jarvis_workspace / "AgentFactory").rglob("*.txt"))  # nothing was written


def test_tests_added_after_an_eval_require_a_new_eval(svc):
    o = org(svc)
    svc.upload(o["id"], "faq.txt", faq_doc())
    a = svc.create_agent(o["id"], "knowledge_qa", "FAQ Bot", "Answer customer questions from the FAQ.")
    svc.add_test_case(o["id"], a["id"], "Hours", {"question": "hours"}, [{"type": "has_citations"}])
    svc.start_eval(o["id"], a["id"])
    svc.add_test_case(o["id"], a["id"], "More", {"question": "bread"}, [{"type": "has_citations"}])
    gates = {g["gate"]: g for g in svc.agent_detail(o["id"], a["id"])["gates"]}
    assert not gates["tests_passed"]["ok"]
    with pytest.raises(FactoryError, match="security"):
        svc.delete_test_case(o["id"], a["id"], next(t["id"] for t in svc.store.test_cases(o["id"], a["id"]) if t["kind"] == "security"))
    with pytest.raises(FactoryError, match="not valid"):
        svc.add_test_case(o["id"], a["id"], "x", {"question": "q"}, [{"type": "nope"}])
    with pytest.raises(FactoryError, match="Unknown input"):
        svc.add_test_case(o["id"], a["id"], "x", {"wrong": "q"}, [{"type": "has_citations"}])


# ====================================================================== runtime behaviour
def test_run_refuses_unknown_tools_and_fixes_bad_citations(svc):
    o = org(svc)
    a = deployed_faq(svc, o)
    svc.brain.wrong_tool = True
    svc.brain.bad_citation_first = True
    r = svc.run(o["id"], svc.start_run(o["id"], a["id"], {"question": "opening hours"})["id"])
    assert r["status"] == "succeeded"
    tools = [t for t in r["trace"] if t["type"] == "tool"]
    assert tools[0]["tool"] == "delete_everything" and tools[0]["ok"] is False
    subs = [t for t in tools if t["tool"] == "submit_output"]
    assert subs[0]["ok"] is False and "were not returned" in subs[0]["error"] and subs[-1]["ok"]


def test_escalation_and_review_queue(svc):
    o = org(svc)
    a = deployed_faq(svc, o)
    svc.brain.escalate = True
    r = svc.run(o["id"], svc.start_run(o["id"], a["id"], {"question": "price of bread"})["id"])
    assert r["status"] == "needs_review" and "Conflicting" in r["review"]["reason"]
    assert [x["id"] for x in svc.review_queue(o["id"])] == [r["id"]]
    svc.resolve_review(o["id"], r["id"], "accepted", "Checked by hand")
    assert svc.review_queue(o["id"]) == []


def test_step_limit_sends_to_review(svc):
    o = org(svc)
    a = deployed_faq(svc, o)
    svc.brain.never_submit = True
    r = svc.run(o["id"], svc.start_run(o["id"], a["id"], {"question": "x"})["id"])
    assert r["status"] == "needs_review" and "within 6 steps" in r["review"]["reason"] and r["calls"] == 6


def test_budget_is_enforced(svc):
    o = org(svc, budget=3)
    svc.upload(o["id"], "faq.txt", faq_doc())
    a = svc.create_agent(o["id"], "knowledge_qa", "FAQ Bot", "Answer customer questions from the FAQ.")
    svc.add_test_case(o["id"], a["id"], "Hours", {"question": "hours"}, [{"type": "has_citations"}])
    e = svc.store.eval(o["id"], svc.start_eval(o["id"], a["id"])["id"])
    assert e["status"] == "failed"
    assert any("budget" in (r["error"] or "") for r in e["results"])
    assert svc.usage(o["id"])["calls"] <= 4


def test_transient_model_errors_are_retried_within_limits(svc):
    o = org(svc)
    a = deployed_faq(svc, o)
    svc.brain.fail = LLMError("rate limited", 429)
    r = svc.run(o["id"], svc.start_run(o["id"], a["id"], {"question": "hours"})["id"])
    assert r["status"] == "succeeded"
    svc.brain.fail = LLMError("bad key", 502)
    r = svc.run(o["id"], svc.start_run(o["id"], a["id"], {"question": "hours"})["id"])
    assert r["status"] == "failed" and "bad key" in r["error"]
    assert svc.retry_run(o["id"], r["id"])["status"] == "succeeded"


def test_production_save_becomes_an_approval_card(settings):
    from fastapi.testclient import TestClient

    from backend.api.main import create_app

    brain = Brain()
    with TestClient(create_app(settings, factory_llm=brain, factory_inline=True)) as c:
        svc = c.app.state.factory
        svc.runner.sleep = lambda _s: None
        o = org(svc)
        a = svc.create_agent(o["id"], "report_writer", "Reporter", "Write short reports from the documents.")
        svc.add_test_case(o["id"], a["id"], "Report", {"request": "summary"}, [{"type": "field_present", "field": "title"}])
        svc.start_eval(o["id"], a["id"])
        svc.approve_version(o["id"], a["id"], True)
        svc.deploy(o["id"], a["id"], None, True)
        r = svc.run(o["id"], svc.start_run(o["id"], a["id"], {"request": "summary"})["id"])
        assert r["status"] == "succeeded" and len(r["approvals"]) == 1
        cards = c.get("/api/approvals", headers=H).json()["approvals"]
        card = next(x for x in cards if x["id"] == r["approvals"][0]["id"])
        assert card["agent_label"] == "Factory agent: Reporter" and card["status"] == "pending"
        assert "AgentFactory" in card["paths"][0] and not (settings.jarvis_workspace / "AgentFactory").exists()
        ok = c.post(f"/api/approvals/{card['id']}/approve", headers=H).json()
        assert ok["approval"]["status"] == "executed" and ok["assistant_reply"] is None  # chat isn't told about it
        assert list((settings.jarvis_workspace / "AgentFactory").rglob("report.md"))


def test_cancelling_a_run_rejects_its_pending_saves(settings):
    from fastapi.testclient import TestClient

    from backend.api.main import create_app

    with TestClient(create_app(settings, factory_llm=Brain(), factory_inline=True)) as c:
        svc = c.app.state.factory
        o = org(svc)
        a = svc.store.create_agent(o["id"], "Reporter", "x", "report_writer",
                                   build_config("report_writer", "Reporter", "Write short reports"))
        run = svc.store.add_run(o["id"], a["id"], 1, "production", {"request": "x"}, status="running")
        res = c.app.state.approvals.propose("write_file", {"path": str(settings.jarvis_workspace / "AgentFactory" / "r.md"),
                                                           "content": "x"}, project_id=f"factory:{run['id']}", agent_id=a["id"])
        svc.cancel_run(o["id"], run["id"])
        assert c.app.state.approvals.get(res["action_id"])["status"] == "rejected"
        with pytest.raises(FactoryError, match="already cancelled"):
            svc.cancel_run(o["id"], run["id"])


# ====================================================================== multi-agent teams
def test_team_pipeline_and_router(svc):
    o = org(svc)
    faq = deployed_faq(svc, o)
    tri = svc.create_agent(o["id"], "triage", "Triage", "Sort incoming customer emails.")
    team = svc.create_agent(o["id"], "team", "Support Team", "Triage a request, then answer it.",
                            params={"mode": "pipeline", "members": [tri["id"], faq["id"]]})
    svc.add_test_case(o["id"], team["id"], "Flow", {"request": "opening hours?"}, [{"type": "status_in", "value": ["succeeded"]}])
    e = svc.store.eval(o["id"], svc.start_eval(o["id"], team["id"])["id"])
    assert e["status"] == "failed" and "not deployed" in json.dumps(e["results"])  # members must be deployed first
    gates = {g["gate"]: g["ok"] for g in svc.agent_detail(o["id"], team["id"])["gates"]}
    assert gates["members_deployed"] is False
    svc.add_test_case(o["id"], tri["id"], "Order", {"text": "Where is my order?"}, [{"type": "status_in", "value": ["succeeded"]}])
    svc.start_eval(o["id"], tri["id"])
    svc.approve_version(o["id"], tri["id"], True)
    svc.deploy(o["id"], tri["id"], None, True)
    assert svc.store.eval(o["id"], svc.start_eval(o["id"], team["id"])["id"])["status"] == "passed"
    svc.approve_version(o["id"], team["id"], True)
    svc.deploy(o["id"], team["id"], None, True)
    r = svc.run(o["id"], svc.start_run(o["id"], team["id"], {"request": "What are the opening hours?"})["id"])
    assert r["status"] == "succeeded"
    assert [s["agent"] for s in r["output"]["steps"]] == ["Triage", "FAQ Bot"]
    assert len(r["children"]) == 2 and all(ch["status"] == "succeeded" for ch in r["children"])
    assert "answer" in r["output"]["result"]
    # the second agent received the first one's result as data
    child = svc.store.run(o["id"], r["children"][1]["id"])
    assert "Result from the previous agent 'Triage'" in child["input"]["question"]
    # router mode picks one member
    cfg = dict(svc.agent_detail(o["id"], team["id"])["current"]["config"])
    cfg["params"] = {"mode": "router", "members": [tri["id"], faq["id"]]}
    svc.update_config(o["id"], team["id"], cfg)
    svc.brain.route_to = faq["id"]
    svc.start_eval(o["id"], team["id"])
    svc.approve_version(o["id"], team["id"], True)
    svc.deploy(o["id"], team["id"], None, True)
    r = svc.run(o["id"], svc.start_run(o["id"], team["id"], {"request": "hours?"})["id"])
    assert r["status"] == "succeeded" and r["output"]["routed_to"] == "FAQ Bot" and len(r["children"]) == 1
    svc.brain.route_to = "none"
    r = svc.run(o["id"], svc.start_run(o["id"], team["id"], {"request": "fix my car"})["id"])
    assert r["status"] == "needs_review" and "no suitable member" in r["review"]["reason"]


# ====================================================================== recovery
def test_recovery_after_restart(svc):
    o = org(svc)
    a = deployed_faq(svc, o)
    interrupted = svc.store.add_run(o["id"], a["id"], 1, "production", {"question": "x"}, status="running")
    svc.store.add_job(o["id"], "run", interrupted["id"])
    queued = svc.store.add_run(o["id"], a["id"], 1, "production", {"question": "hours"})
    svc.store.add_job(o["id"], "run", queued["id"])
    doc = svc.store.add_document(o["id"], "late.txt", "txt", 5, "x", 1)
    (svc.data_dir / o["id"] / f"{doc['id']}.txt").write_bytes(b"hello world")
    svc.store.update("factory_documents", o["id"], doc["id"], status="processing")
    svc.store.add_job(o["id"], "ingest", doc["id"])
    assert svc.recover() == 2
    assert svc.store.run(o["id"], interrupted["id"])["status"] == "failed"
    assert "restart" in svc.store.run(o["id"], interrupted["id"])["error"]
    assert svc.store.run(o["id"], queued["id"])["status"] == "succeeded"
    assert svc.store.document(o["id"], doc["id"])["status"] == "ready"
    assert svc.store.unfinished_jobs() == []


# ====================================================================== API: auth, isolation, uploads, chat
@pytest.fixture
def api(settings):
    from fastapi.testclient import TestClient

    from backend.api.main import create_app

    with TestClient(create_app(settings, factory_llm=Brain(), factory_inline=True)) as c:
        c.app.state.factory.runner.sleep = lambda _s: None
        yield c


def test_api_requires_auth_and_isolates_organizations(api):
    assert api.get("/api/factory/orgs").status_code == 401
    assert api.post("/api/factory/orgs", json={"name": "A"}).status_code == 401
    r = api.post("/api/factory/orgs", json={"name": "Org A"}, headers=H)
    assert r.status_code == 400 and "confirm" in r.json()["detail"]
    a = api.post("/api/factory/orgs", json={"name": "Org A", "consent": True}, headers=H).json()["org"]
    b = api.post("/api/factory/orgs", json={"name": "Org B", "consent": True}, headers=H).json()["org"]
    doc = api.post(f"/api/factory/orgs/{a['id']}/documents?filename=faq.txt", content=faq_doc(), headers=H).json()["document"]
    agent = api.post(f"/api/factory/orgs/{a['id']}/agents", headers=H, json={
        "template_id": "knowledge_qa", "name": "FAQ Bot", "purpose": "Answer customer questions."}).json()["agent"]
    # B's id with A's resources: never found
    assert api.get(f"/api/factory/orgs/{b['id']}/documents/{doc['id']}", headers=H).status_code == 404
    assert api.get(f"/api/factory/orgs/{b['id']}/agents/{agent['id']}", headers=H).status_code == 404
    assert api.post(f"/api/factory/orgs/{b['id']}/agents/{agent['id']}/evaluate", headers=H).status_code == 404
    assert api.delete(f"/api/factory/orgs/{b['id']}/documents/{doc['id']}", headers=H).status_code == 404
    assert api.get(f"/api/factory/orgs/{b['id']}/search?q=opening", headers=H).json()["results"] == []
    # B cannot point an agent at A's documents
    r = api.post(f"/api/factory/orgs/{b['id']}/agents", headers=H, json={
        "template_id": "knowledge_qa", "name": "Spy", "purpose": "Read the other org's files.", "document_ids": [doc["id"]]})
    assert r.status_code == 422 and "not this organization" in json.dumps(r.json())
    # B's team cannot include A's agent
    r = api.post(f"/api/factory/orgs/{b['id']}/agents", headers=H, json={
        "template_id": "team", "name": "Spy team", "purpose": "Use the other org's agent.",
        "params": {"mode": "pipeline", "members": [agent["id"]]}})
    assert r.status_code == 422
    assert api.get(f"/api/factory/orgs/{a['id']}/documents", headers=H).json()["documents"][0]["status"] == "ready"


def test_api_upload_limits(api, settings):
    o = api.post("/api/factory/orgs", json={"name": "Org", "consent": True}, headers=H).json()["org"]
    big = b"x" * (settings.jarvis_factory_max_upload_mb * 1024 * 1024 + 1)
    assert api.post(f"/api/factory/orgs/{o['id']}/documents?filename=a.txt", content=big, headers=H).status_code == 413
    r = api.post(f"/api/factory/orgs/{o['id']}/documents?filename=a.png", content=b"\x89PNG", headers=H)
    assert r.status_code == 422 and "not supported" in r.json()["detail"]


def test_api_full_flow_and_delete(api, settings):
    o = api.post("/api/factory/orgs", json={"name": "Bakery", "consent": True, "monthly_call_budget": 100}, headers=H).json()["org"]
    oid = o["id"]
    api.post(f"/api/factory/orgs/{oid}/documents?filename=faq.txt", content=faq_doc(), headers=H)
    aid = api.post(f"/api/factory/orgs/{oid}/agents", headers=H, json={
        "template_id": "knowledge_qa", "name": "FAQ Bot", "purpose": "Answer customer questions."}).json()["agent"]["id"]
    assert api.post(f"/api/factory/orgs/{oid}/agents/{aid}/tests", headers=H, json={
        "name": "Hours", "input": {"question": "hours"}, "checks": [{"type": "has_citations"}]}).status_code == 200
    ev_ = api.post(f"/api/factory/orgs/{oid}/agents/{aid}/evaluate", headers=H).json()["eval"]
    assert api.get(f"/api/factory/orgs/{oid}/evals/{ev_['id']}", headers=H).json()["eval"]["status"] == "passed"
    assert api.post(f"/api/factory/orgs/{oid}/agents/{aid}/approve", headers=H, json={}).status_code == 400
    assert api.post(f"/api/factory/orgs/{oid}/agents/{aid}/approve", headers=H, json={"confirm": True}).status_code == 200
    assert api.post(f"/api/factory/orgs/{oid}/agents/{aid}/deploy", headers=H, json={"confirm": True}).json()["agent"]["status"] == "deployed"
    run = api.post(f"/api/factory/orgs/{oid}/agents/{aid}/runs", headers=H, json={"input": {"question": "hours"}}).json()["run"]
    assert api.get(f"/api/factory/orgs/{oid}/runs/{run['id']}", headers=H).json()["run"]["status"] == "succeeded"
    bad = api.post(f"/api/factory/orgs/{oid}/agents/{aid}/runs", headers=H, json={"input": {"nope": "x"}})
    assert bad.status_code == 400 and "Unknown input" in bad.json()["detail"]
    ov = api.get(f"/api/factory/orgs/{oid}", headers=H).json()
    assert ov["deployed"][0]["name"] == "FAQ Bot" and ov["usage"]["calls"] > 0 and ov["usage"]["budget"] == 100
    assert api.post(f"/api/factory/orgs/{oid}/agents/{aid}/pause", headers=H).json()["agent"]["status"] == "paused"
    assert api.post(f"/api/factory/orgs/{oid}/agents/{aid}/bogus", headers=H).status_code == 404
    assert api.post("/api/factory/kill-switch", headers=H, json={"paused": True}).json()["killed"] is True
    # deleting needs the exact name and removes everything
    assert api.post(f"/api/factory/orgs/{oid}/delete", headers=H, json={"confirm_name": "bakery"}).status_code == 400
    assert api.post(f"/api/factory/orgs/{oid}/delete", headers=H, json={"confirm_name": "Bakery"}).status_code == 200
    assert api.get(f"/api/factory/orgs/{oid}", headers=H).status_code == 404
    from backend.core.db import connect
    with connect(settings.jarvis_db_path) as conn:
        for t in ("factory_runs", "factory_chunks", "factory_documents", "factory_agents", "factory_usage"):
            assert conn.execute(f"SELECT COUNT(*) FROM {t} WHERE org_id = ?", (oid,)).fetchone()[0] == 0
    assert not (settings.jarvis_db_path.parent / "factory" / oid).exists()


def test_chat_can_list_and_run_deployed_agents(settings):
    from fastapi.testclient import TestClient

    from backend.api.main import create_app

    brain = Brain()

    class ChatLLM:
        def __init__(self):
            self.n = 0
            self.tools = []

        def generate(self, messages, tools, system):
            self.n += 1
            self.tools = [t["name"] for t in tools]
            self.system = system
            if self.n == 1:
                return call("factory_run_agent", {"agent_id": "FAQ Bot", "input": {"question": "opening hours"}})
            self.result = messages[-1]["result"]
            return LLMResponse(text="The FAQ Bot says we open at 8.")

    chat = ChatLLM()
    with TestClient(create_app(settings, llm=chat, factory_llm=brain, factory_inline=True)) as c:
        svc = c.app.state.factory
        o = org(svc)
        deployed_faq(svc, o)
        r = c.post("/api/chat", json={"message": "ask the FAQ bot about hours"}, headers=H)
        assert r.status_code == 200
        assert {"factory_list_agents", "factory_run_agent"} <= set(chat.tools) and "Agent Factory" in chat.system
        assert chat.result["ok"] and chat.result["status"] == "succeeded" and chat.result["output"]["citations"]
        listed = c.app.state.factory  # list tool
        from backend.factory.chat_tools import make_tools
        out = make_tools(listed)[0].handler(None)
        assert [x["name"] for x in out["agents"]] == ["FAQ Bot"]
