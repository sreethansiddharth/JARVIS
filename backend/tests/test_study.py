"""v1.16 Study Retrieval. PDF fixtures are generated here with PyMuPDF (no real books needed)."""
from pathlib import Path

import pytest

from backend.study.ingest import Heading, build_sections, detect_headings, fill_text, group_pages, ingest_pdf
from backend.study.store import StudyStore

pymupdf = pytest.importorskip("pymupdf")


def make_pdf(path: Path, pages: list[list[tuple[str, float, bool]]], toc: list | None = None) -> Path:
    """pages: per page, lines of (text, font size, bold)."""
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page()
        y = 72
        for text, size, bold in lines:
            page.insert_text((72, y), text, fontsize=size, fontname="hebo" if bold else "helv")
            y += size * 1.8
    if toc:
        doc.set_toc(toc)
    doc.save(str(path))
    doc.close()
    return path


BODY = 11


def textbook(tmp_path, with_toc=True):
    pages = [
        [("Chapter 4 Politics", 22, True), ("Intro to how states are governed.", BODY, False)],
        [("4.1 Constitutions", 16, True), ("A constitution sets the basic rules of the state.", BODY, False)],
        [("4.2 Elections", 16, True), ("Elections choose representatives.", BODY, False)],
        [("4.2.1 Voting Rules", 13, True), ("First past the post gives seats to the plurality winner.", BODY, False),
         ("4.2.2 Electoral Systems & Political Parties", 13, True), ("Proportional systems favour many parties.", BODY, False)],
        [("More on parties: Duverger's law links rules to party counts.", BODY, False)],
        [("Chapter 5 Economy", 22, True), ("Markets allocate goods.", BODY, False)],
    ]
    toc = [[1, "Chapter 4 Politics", 1], [2, "4.1 Constitutions", 2], [2, "4.2 Elections", 3],
           [3, "4.2.1 Voting Rules", 4], [3, "4.2.2 Electoral Systems & Political Parties", 4], [1, "Chapter 5 Economy", 6]]
    return make_pdf(tmp_path / "politics.pdf", pages, toc if with_toc else None)


# ---------------------------------------------------------------- ToC tree + leaf page ranges
def test_tree_paths_leaves_and_page_ranges():
    hs = [Heading(1, "Ch 4", 1), Heading(2, "4.1", 2), Heading(2, "4.2", 3), Heading(3, "4.2.1", 4),
          Heading(3, "4.2.3", 6), Heading(1, "Ch 5", 9)]
    s = build_sections(hs, page_count=12)
    by = {x["title"]: x for x in s}
    assert by["4.2.3"]["path_str"] == "Ch 4 > 4.2 > 4.2.3"
    assert [x["title"] for x in s if x["is_leaf"]] == ["4.1", "4.2.1", "4.2.3", "Ch 5"]
    assert (by["4.1"]["page_start"], by["4.1"]["page_end"]) == (2, 2)
    assert (by["4.2.1"]["page_start"], by["4.2.1"]["page_end"]) == (4, 5)  # up to the page before the next heading
    assert (by["4.2.3"]["page_start"], by["4.2.3"]["page_end"]) == (6, 8)
    assert (by["Ch 5"]["page_start"], by["Ch 5"]["page_end"]) == (9, 12)  # last one runs to the end
    assert (by["4.2"]["page_start"], by["4.2"]["page_end"]) == (3, 8) and not by["4.2"]["is_leaf"]
    assert (by["Ch 4"]["page_start"], by["Ch 4"]["page_end"]) == (1, 8)


def test_same_page_headings_share_the_page_but_not_the_text():
    hs = [Heading(1, "A", 1), Heading(1, "B", 1), Heading(1, "C", 2)]
    s = fill_text(build_sections(hs, 2), ["A\nalpha text\nB\nbeta text", "C\ngamma"])
    assert [(x["page_start"], x["page_end"]) for x in s] == [(1, 1), (1, 1), (2, 2)]
    assert "beta" not in s[0]["text"] and s[1]["text"].startswith("B") and "beta text" in s[1]["text"]


def test_bad_pages_are_clamped():
    s = build_sections([Heading(1, "A", 0), Heading(1, "B", 99)], page_count=5)
    assert [(x["page_start"], x["page_end"]) for x in s] == [(1, 4), (5, 5)]


def test_ingest_pdf_with_toc(tmp_path):
    r = ingest_pdf(textbook(tmp_path))
    assert r["toc_source"] == "pdf" and r["pages"] == 6
    leaves = {x["title"]: x for x in r["sections"] if x["is_leaf"]}
    sec = leaves["4.2.2 Electoral Systems & Political Parties"]
    assert sec["path_str"] == "Chapter 4 Politics > 4.2 Elections > 4.2.2 Electoral Systems & Political Parties"
    assert (sec["page_start"], sec["page_end"]) == (4, 5)
    assert "Proportional systems" in sec["text"] and "Duverger" in sec["text"] and "First past" not in sec["text"]
    assert "First past the post" in leaves["4.2.1 Voting Rules"]["text"]


# ---------------------------------------------------------------- fallback 1: headings from fonts
def test_heading_detector_without_toc(tmp_path):
    r = ingest_pdf(textbook(tmp_path, with_toc=False))
    assert r["toc_source"] == "headings"
    by = {x["title"]: x for x in r["sections"]}
    assert by["Chapter 4 Politics"]["level"] == 1 and by["4.1 Constitutions"]["level"] == 2
    assert by["4.2.1 Voting Rules"]["level"] == 3
    assert by["4.2.2 Electoral Systems & Political Parties"]["path_str"].startswith("Chapter 4 Politics > 4.2 Elections > ")
    assert not any("Proportional" in t for t in by)  # body text is never a heading


def test_detector_ignores_sentences_and_needs_bigger_or_bold():
    def page(*lines):
        return {"blocks": [{"lines": [{"spans": [{"text": t, "size": sz, "flags": 16 if b else 0, "font": "Helv"}]}
                                      for t, sz, b in lines]}]}
    pages = [page(("Big Title", 20, False), ("This is a long body sentence that goes on for a while.", 11, False),
                  ("Another body line with words.", 11, False), ("A heading-sized sentence that ends with a period.", 20, False))]
    hs = detect_headings(pages)
    assert [(h.title, h.level) for h in hs] == [("Big Title", 1)]


# ---------------------------------------------------------------- fallback 2: slides
class GroupLLM:
    def __init__(self, data=None, fail=False):
        self.data, self.fail, self.prompts = data, fail, []

    def generate_json(self, prompt, schema, system=""):
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("down")
        return self.data


def slides(tmp_path):
    pages = [[("Welcome to OS", BODY, False)], [("Processes", BODY, False), ("a running program", BODY, False)],
             [("Threads", BODY, False)], [("Scheduling basics", BODY, False)], [("Round robin", BODY, False)]]
    return make_pdf(tmp_path / "slides.pdf", pages)


def test_slides_are_grouped_into_a_generated_toc(tmp_path):
    llm = GroupLLM({"topics": [{"title": "Intro", "start_page": 1}, {"title": "Processes and threads", "start_page": 2},
                               {"title": "CPU scheduling", "start_page": 4}]})
    r = ingest_pdf(slides(tmp_path), llm=llm)
    assert r["toc_source"] == "generated" and "4: Scheduling basics" in llm.prompts[0]
    leaves = [x for x in r["sections"] if x["is_leaf"]]
    assert [x["title"] for x in leaves] == ["Welcome to OS", "Processes", "Threads", "Scheduling basics", "Round robin"]
    assert leaves[4]["path_str"] == "CPU scheduling > Round robin" and leaves[4]["page_start"] == 5


def test_bad_grouping_or_no_llm_falls_back_to_pages(tmp_path):
    for llm in (None, GroupLLM(fail=True), GroupLLM({"topics": [{"title": "X", "start_page": 3}, {"title": "Y", "start_page": 2}]})):
        r = ingest_pdf(slides(tmp_path), llm=llm)
        assert r["toc_source"] == "pages" and len(r["sections"]) == 5 and all(x["is_leaf"] for x in r["sections"])
    assert group_pages([], GroupLLM({"topics": []})) is None


# ---------------------------------------------------------------- storage
def test_reingest_replaces_instead_of_duplicating(tmp_path):
    from backend.core.db import init_db

    db = tmp_path / "db.sqlite"
    init_db(db)
    st = StudyStore(db)
    r = ingest_pdf(textbook(tmp_path))
    a = st.save(r["name"], "C:/books/politics.pdf", r["toc_source"], r["pages"], r["sections"])
    b = st.save(r["name"], "C:/books/politics.pdf", r["toc_source"], r["pages"], r["sections"][:3])
    assert a["id"] == b["id"] and len(st.documents()) == 1 and len(st.sections(a["id"])) == 3
    assert st.sections(a["id"])[0]["id"] == f"{a['id']}-000"
    assert st.delete(a["id"]) and st.documents() == [] and st.sections(a["id"]) == []


# ---------------------------------------------------------------- step 2: retrieval
from backend.study.retrieve import Retriever  # noqa: E402


class PickLLM:
    """Answers generate_json with scripted outputs; records what it was offered."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def generate_json(self, prompt, schema, system=""):
        self.calls.append((prompt, schema))
        a = self.answers.pop(0) if self.answers else {"section_ids": []}
        if isinstance(a, Exception):
            raise a
        return a(schema) if callable(a) else a


@pytest.fixture
def loaded(tmp_path):
    from backend.core.db import init_db

    db = tmp_path / "db.sqlite"
    init_db(db)
    st = StudyStore(db)
    r = ingest_pdf(textbook(tmp_path))
    doc = st.save(r["name"], str(tmp_path / "politics.pdf"), r["toc_source"], r["pages"], r["sections"])
    ids = {s["title"]: s["id"] for s in st.sections(doc["id"])}
    return st, doc, ids


def test_bm25_shortlist_finds_the_obvious_section(loaded):
    st, doc, ids = loaded
    res = Retriever(st).retrieve("which electoral system favours many parties?", mode="bm25")
    assert res["results"][0]["section_id"] == ids["4.2.2 Electoral Systems & Political Parties"]
    assert res["results"][0]["score_source"] == "bm25" and res["results"][0]["pages"] == "p.4-5"


def test_hybrid_offers_only_candidate_ids_as_an_enum(loaded):
    st, doc, ids = loaded
    want = ids["4.2.1 Voting Rules"]
    llm = PickLLM(lambda schema: {"section_ids": [want]})
    res = Retriever(st, llm).retrieve("how does first past the post work?")
    prompt, schema = llm.calls[0]
    enum = schema["properties"]["section_ids"]["items"]["enum"]
    assert set(enum) <= {s["id"] for s in st.sections(doc["id"], leaves_only=True)}  # only real leaf ids
    assert "TABLE OF CONTENTS" in prompt and "Chapter 4 Politics > 4.2 Elections > 4.2.1 Voting Rules" in prompt
    assert [r["section_id"] for r in res["results"]] == [want] and res["results"][0]["score_source"] == "llm"


def test_invalid_ids_retry_once_then_fall_back_to_bm25(loaded):
    st, doc, ids = loaded
    llm = PickLLM({"section_ids": ["made-up-007"]}, {"section_ids": ["also-fake"]})
    res = Retriever(st, llm).retrieve("which electoral system favours many parties?")
    assert len(llm.calls) == 2 and res["info"]["invalid"] == 2
    assert res["results"][0]["score_source"] == "bm25_fallback"
    assert all(st.section(r["section_id"]) for r in res["results"])  # never a section that doesn't exist


def test_failure_then_success_and_mixed_answers_are_rejected(loaded):
    st, doc, ids = loaded
    good = ids["4.1 Constitutions"]
    llm = PickLLM(RuntimeError("timeout"), {"section_ids": [good, good]})
    res = Retriever(st, llm).retrieve("what does a constitution set?")
    assert [r["section_id"] for r in res["results"]] == [good] and res["info"]["attempts"] == 2  # retried, deduped
    llm2 = PickLLM({"section_ids": [good, "fake"]}, {"section_ids": []})
    res2 = Retriever(st, llm2).retrieve("what does a constitution set?")
    assert res2["info"]["invalid"] == 2 and res2["results"][0]["score_source"] == "bm25_fallback"


def test_toc_only_mode_and_cache_rebuild(loaded, tmp_path):
    st, doc, ids = loaded
    llm = PickLLM(lambda schema: {"section_ids": [schema["properties"]["section_ids"]["items"]["enum"][0]]})
    r = Retriever(st, llm)
    res = r.retrieve("anything", mode="toc")
    assert len(llm.calls[0][1]["properties"]["section_ids"]["items"]["enum"]) == len(st.sections(doc["id"], leaves_only=True))
    assert res["results"][0]["score_source"] == "llm"
    r.retrieve("parties", mode="bm25")
    st.save(doc["name"], doc["path"], "pdf", 1, [{"level": 1, "title": "Only one", "path_str": "Only one",
                                                    "page_start": 1, "page_end": 1, "text": "parties galore", "is_leaf": True}])
    stale = r.retrieve("parties", mode="bm25")["results"]  # still the old cached index, but...
    assert all(st.section(x["section_id"]) for x in stale)  # ...sections that no longer exist are never returned
    r.invalidate(doc["id"])
    assert r.retrieve("parties", mode="bm25")["results"][0]["title"] == "Only one"  # ...rebuilt after ingest


# ---------------------------------------------------------------- step 3: answering
from backend.study.answer import Quizzes, answer, citation  # noqa: E402

R1 = {"section_id": "d-001", "doc_name": "Politics.pdf", "path": "Ch 4 > 4.2 > 4.2.3 Electoral Systems & Political Parties",
      "title": "4.2.3 Electoral Systems & Political Parties", "pages": "p.103-104", "text": "PR leads to many parties."}
R2 = {**R1, "section_id": "d-002", "title": "4.2.4 Coalitions", "path": "Ch 4 > 4.2 > 4.2.4 Coalitions", "pages": "p.105",
      "doc_name": "Notes.pdf"}


def test_citation_format():
    assert citation([R1]) == "From 4.2.3 Electoral Systems & Political Parties, p.103-104."
    assert citation([R1, R2], multi_doc=True) == ("From 4.2.3 Electoral Systems & Political Parties, p.103-104 "
                                                  "(Politics.pdf); 4.2.4 Coalitions, p.105 (Notes.pdf).")
    assert citation([]) == ""


def test_answer_is_grounded_and_cited_by_code():
    llm = PickLLM({"found": True, "answer": "Proportional representation gives seats by vote share, so small parties "
                                            "survive.", "spoken": "PR keeps small parties alive."})
    a = answer(llm, "why many parties?", [R1])
    prompt = llm.calls[0][0]
    assert "ONLY the source sections" in prompt and "PR leads to many parties." in prompt
    assert a["answer"].endswith("*From 4.2.3 Electoral Systems & Political Parties, p.103-104.*")
    assert a["spoken"] == "PR keeps small parties alive." and a["found"]


def test_not_found_says_so_without_a_citation():
    a = answer(PickLLM({"found": False, "answer": "That section covers party systems, not voter turnout.", "spoken": ""}),
               "what was turnout in 2019?", [R1])
    assert not a["found"] and a["citation"] == "" and "Closest section: 4.2.3" in a["answer"] and "From " not in a["answer"]
    assert answer(PickLLM(), "x", [])["found"] is False


def test_quiz_one_question_at_a_time(loaded):
    st, doc, ids = loaded
    sec = st.section(ids["4.1 Constitutions"])
    result = {"section_id": sec["id"], "path": sec["path_str"], "title": sec["title"], "pages": "p.2", "text": sec["text"]}
    qs = {"questions": [{"question": f"Q{i}?", "answer": f"A{i}"} for i in range(1, 4)]}
    llm = PickLLM(qs, {"correct": True, "feedback": "Spot on."}, {"correct": False, "feedback": "Close."},
                  {"correct": True, "feedback": "Yes."})
    from backend.core.db import init_db  # noqa: F401

    qz = Quizzes(st.db_path, st, llm)
    q = qz.start(result)
    assert (q["number"], q["of"], q["question"]) == (1, 3, "Q1?") and q["citation"] == "From 4.1 Constitutions, p.2."
    r1 = qz.check(q["quiz_id"], "the rules")
    assert r1["correct"] and r1["next_question"] == "Q2?" and r1["number"] == 2
    r2 = qz.check(q["quiz_id"], "dunno")
    assert not r2["correct"] and r2["correct_answer"] == "A2"
    r3 = qz.check(q["quiz_id"], "yes")
    assert r3["finished"] and r3["score"] == "2/3"
    with pytest.raises(ValueError):
        qz.check(q["quiz_id"], "again")


# ---------------------------------------------------------------- step 4: chat, voice, approvals, dashboard API
from fastapi.testclient import TestClient  # noqa: E402

from backend.api.main import create_app  # noqa: E402
from backend.core.llm import LLMResponse, ToolCall  # noqa: E402

from .conftest import TOKEN  # noqa: E402

H = {"Authorization": f"Bearer {TOKEN}"}


class StudyLLM:
    """Chat turns from `chat`; structured calls (pick / answer) from `json` (callables get the schema)."""

    def __init__(self, chat=(), json_answers=()):
        self.chat, self.json, self.seen = list(chat), list(json_answers), []

    def generate(self, messages, tools, system):
        self.seen.append(messages)
        return self.chat.pop(0) if self.chat else LLMResponse(text="ok")

    def generate_json(self, prompt, schema, system=""):
        a = self.json.pop(0)
        return a(schema) if callable(a) else a


def first_enum(schema):
    return {"section_ids": schema["properties"]["section_ids"]["items"]["enum"][:1]}


def test_ingest_from_chat_needs_approval_and_asking_does_not(settings, tmp_path):
    pdf = textbook(settings.jarvis_workspace)
    llm = StudyLLM(
        chat=[LLMResponse(calls=[ToolCall("study_ingest", {"path": "politics.pdf"})]), LLMResponse(text="Approve it, sir."),
              LLMResponse(text="Added."),
              LLMResponse(calls=[ToolCall("study_ask", {"question": "why do PR systems have many parties?"})]),
              LLMResponse(text="There you are, sir. Fancy a quick quiz on it?")],
        json_answers=[first_enum, {"found": True, "answer": "Seats follow vote share, so small parties survive.",
                                   "spoken": "PR keeps small parties alive."}])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.post("/api/chat", headers=H, json={"message": "add politics.pdf to my study docs"})
        [card] = c.get("/api/approvals", headers=H).json()["approvals"]
        assert card["tool"] == "study_ingest" and card["summary"].startswith("Add 'politics.pdf' as a study document")
        assert c.get("/api/study/documents", headers=H).json()["documents"] == []  # nothing until approved
        c.post(f"/api/approvals/{card['id']}/approve", headers=H, json={})
        [doc] = c.get("/api/study/documents", headers=H).json()["documents"]
        assert doc["toc_source"] == "pdf" and doc["leaves"] == 4 and doc["path"] == str(pdf.resolve())

        r = c.post("/api/chat", headers=H, json={"message": "why do PR systems have many parties?"}).json()
        assert c.get("/api/approvals", headers=H).json()["approvals"] == []  # asking needs no approval
        [shown] = r["cards"]
        assert shown["content"].startswith("Seats follow vote share") and shown["content"].endswith("p.4-5.*")
        assert r["reply"] == "There you are, sir. Fancy a quick quiz on it?"
        tool_result = [m for m in llm.seen[-1] if m["role"] == "tool"][0]["result"]
        assert "card" not in tool_result and tool_result["spoken"] == "PR keeps small parties alive."
        hist = [m["content"] for m in c.get("/api/chat/history", headers=H).json()["messages"]]
        assert hist[-2] == shown["content"] and hist[-1] == r["reply"]  # the card comes first, word for word


def test_several_documents_name_the_source(settings, tmp_path):
    from backend.study.ingest import ingest_pdf as ing

    with TestClient(create_app(settings, llm=StudyLLM(json_answers=[
            first_enum, {"found": True, "answer": "Because seats follow votes.", "spoken": "x"}]))) as c:
        svc = c.app.state.study
        for name in ("politics.pdf", "politics-notes.pdf"):
            p = textbook(tmp_path)
            r = ing(p)
            svc.store.save(name, str(tmp_path / name), r["toc_source"], r["pages"], r["sections"])
        a = svc.ask("electoral systems and parties")
        assert "(politics" in a["citation"] and a["citation"].startswith("From 4.2.2 Electoral Systems")
        assert svc.find_docs("notes") and len(svc.find_docs("politics")) == 2
        with pytest.raises(Exception):
            svc.find_docs("chemistry")


def test_upload_and_delete_go_through_approval(settings, tmp_path):
    with TestClient(create_app(settings, llm=StudyLLM())) as c:
        bad = c.post("/api/study/upload", headers=H, files={"file": ("x.pdf", b"not a pdf", "application/pdf")})
        assert bad.status_code == 400
        data = textbook(tmp_path).read_bytes()
        r = c.post("/api/study/upload", headers=H, files={"file": ("Politics Book.pdf", data, "application/pdf")}).json()
        assert r["uploaded"] == "upload:Politics Book.pdf"
        c.post(f"/api/approvals/{r['action_id']}/approve", headers=H, json={})
        [doc] = c.get("/api/study/documents", headers=H).json()["documents"]
        toc = c.get(f"/api/study/documents/{doc['id']}/toc", headers=H).json()["sections"]
        assert toc[0]["path_str"] == "Chapter 4 Politics" and any(s["is_leaf"] for s in toc)
        d = c.post(f"/api/study/documents/{doc['id']}/delete", headers=H).json()
        assert "the PDF file itself is not deleted" in d["summary"]
        assert len(c.get("/api/study/documents", headers=H).json()["documents"]) == 1  # still there until approved
        c.post(f"/api/approvals/{d['action_id']}/approve", headers=H, json={})
        assert c.get("/api/study/documents", headers=H).json()["documents"] == []
        assert c.get("/api/study/documents").status_code == 401


# ---------------------------------------------------------------- step 6: evaluation
from backend.core.llm import LLMError  # noqa: E402
from backend.study.eval import PatientLLM, draft_questions, evaluate, load_questions, to_markdown  # noqa: E402


def test_evaluation_metrics_and_table(loaded, tmp_path):
    st, doc, ids = loaded
    gold_pr, gold_con = ids["4.2.2 Electoral Systems & Political Parties"], ids["4.1 Constitutions"]
    qs = [{"question": "which electoral system favours many parties?", "gold_section_id": gold_pr},
          {"question": "what sets the basic rules of the state?", "gold_section_id": gold_con}]

    class Scripted:  # the LLM: picks gold for Q1; for Q2 first answers an invalid id, then a wrong (but real) one
        def __init__(self):
            self.seen = {}

        def generate_json(self, prompt, schema, system=""):
            self.seen[prompt] = self.seen.get(prompt, 0) + 1  # attempts per question+system
            enum = schema["properties"]["section_ids"]["items"]["enum"]
            if "electoral" in prompt.split("TABLE OF CONTENTS")[0]:
                return {"section_ids": [gold_pr]} if gold_pr in enum else {"section_ids": enum[:1]}
            if self.seen[prompt] == 1:
                return {"section_ids": ["not-a-section"]}
            return {"section_ids": [i for i in enum if i != gold_con][:1]}

    rep = evaluate(Retriever(st, Scripted()), doc["id"], qs)
    assert set(rep) == {"bm25", "toc", "hybrid"}
    assert rep["bm25"]["recall@1"] == 1.0 and rep["bm25"]["invalid_rate"] == 0
    assert rep["hybrid"]["recall@1"] == 0.5 and rep["hybrid"]["invalid_rate"] == 0.5
    md = to_markdown(rep, "politics.pdf", "groq:test-model")
    assert "| System | Recall@1 | Recall@3 | Invalid-section rate | BM25 fallback |" in md
    assert "| BM25 only | 100% | 100% | 0% (n/a) | - |" in md and "groq:test-model" in md
    bad = tmp_path / "q.json"
    bad.write_text('[{"question": "x", "gold_section_id": "nope"}]', encoding="utf-8")
    with pytest.raises(ValueError):
        evaluate(Retriever(st), doc["id"], load_questions(bad))


def test_draft_questions_are_marked_for_review(loaded):
    st, doc, ids = loaded
    llm = PickLLM(*[{"questions": ["why do some countries have so many parties?", "what does PR do?"]}] * 10)
    qs = draft_questions(llm, st, doc["id"])
    assert qs and all(q["needs_review"] and q["gold_section_id"] in ids.values() for q in qs)


def test_patient_llm_waits_out_rate_limits():
    waits = []

    class Flaky:
        def __init__(self):
            self.n = 0

        def generate_json(self, prompt, schema, system=""):
            self.n += 1
            if self.n < 3:
                raise LLMError("rate limited", 429, retryable=True, retry_after=7)
            return {"ok": True}

    p = PatientLLM(Flaky(), sleep=waits.append)
    assert p.generate_json("x", {}) == {"ok": True} and waits == [7, 7] and p.calls == 3
