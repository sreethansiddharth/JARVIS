"""Study Retrieval in JARVIS (v1.16): chat/voice tools, approvals for ingest/delete, uploads from the dashboard.

Reading (ask, quiz, list) needs no approval. Adding or removing a document changes JARVIS's database, so it is an
approval card like any other write.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..security.policy import Classification
from ..tools.registry import Prepared, Tool, ToolContext, ToolError
from .answer import Quizzes, answer
from .ingest import ingest_pdf
from .retrieve import Retriever
from .store import StudyStore

MAX_PDF_MB = 150
UPLOAD_PREFIX = "upload:"


class StudyService:
    def __init__(self, store: StudyStore, llm, logger, ctx: ToolContext, uploads_dir: Path) -> None:
        self.store, self.llm, self.logger, self.ctx = store, llm, logger, ctx
        self.uploads = Path(uploads_dir)
        self.retriever = Retriever(store, llm)
        self.quizzes = Quizzes(store.db_path, store, llm) if llm is not None else None

    # ---------------- paths ----------------
    def resolve(self, raw: str) -> Path:
        """'upload:<name>' (a file you uploaded on the dashboard) or a path the file tools may read (workspace or
        your allowed extra folders such as Downloads)."""
        raw = str(raw or "").strip()
        if raw.startswith(UPLOAD_PREFIX):
            name = Path(raw[len(UPLOAD_PREFIX):]).name
            p = (self.uploads / name).resolve()
            if p.parent != self.uploads.resolve():
                raise ToolError("Bad upload name.")
        else:
            p = self.ctx.path(raw)
        if p.suffix.lower() != ".pdf":
            raise ToolError("Only PDF files can be added (textbooks, lecture slides, notes).")
        if not p.is_file():
            raise ToolError(f"No PDF at {raw}.")
        if p.stat().st_size > MAX_PDF_MB * 1024 * 1024:
            raise ToolError(f"That PDF is over {MAX_PDF_MB} MB.")
        return p

    def save_upload(self, filename: str, data: bytes) -> str:
        name = re.sub(r"[^A-Za-z0-9 ._()-]", "_", Path(filename or "document.pdf").name)[:120] or "document.pdf"
        if not name.lower().endswith(".pdf"):
            raise ToolError("Only PDF files can be uploaded.")
        if not data.startswith(b"%PDF"):
            raise ToolError("That file isn't a PDF.")
        if len(data) > MAX_PDF_MB * 1024 * 1024:
            raise ToolError(f"That PDF is over {MAX_PDF_MB} MB.")
        self.uploads.mkdir(parents=True, exist_ok=True)
        (self.uploads / name).write_bytes(data)
        return UPLOAD_PREFIX + name

    # ---------------- documents ----------------
    def ingest(self, raw: str) -> dict:
        p = self.resolve(raw)
        r = ingest_pdf(p, self.llm)
        doc = self.store.save(r["name"], str(p), r["toc_source"], r["pages"], r["sections"])
        self.retriever.invalidate(doc["id"])
        self.logger.log("study_ingested", f"Study document added: {doc['name']} ({doc['leaves']} sections, "
                        f"ToC from {doc['toc_source']})", doc_id=doc["id"], pages=doc["pages"])
        return doc

    def delete(self, doc_id: str) -> None:
        if not self.store.delete(doc_id):
            raise ToolError("No such document.")
        self.retriever.invalidate(doc_id)
        self.logger.log("study_deleted", "Study document removed", doc_id=doc_id)

    def find_docs(self, document: str | None) -> list[str] | None:
        """None = all documents. A name (or part of one) or an id narrows it down."""
        if not document or not str(document).strip():
            return None
        q = str(document).strip().lower()
        docs = self.store.documents()
        hits = [d["id"] for d in docs if d["id"] == q or q in d["name"].lower()]
        if not hits:
            raise ToolError(f"No document matching '{document}'. Loaded: " + (", ".join(d["name"] for d in docs) or "none"))
        return hits

    def _need(self) -> None:
        if self.llm is None:
            raise ToolError("Study answers need an AI model configured in .env.")
        if not self.store.documents():
            raise ToolError("No study documents yet. Upload a PDF on the Documents panel, or ask me to add one.")

    def ask(self, question: str, document: str | None = None, mode: str = "explain") -> dict:
        self._need()
        doc_ids = self.find_docs(document)
        res = self.retriever.retrieve(question, doc_ids)
        multi = (doc_ids is None and len(self.store.documents()) > 1) or (doc_ids is not None and len(doc_ids) > 1)
        a = answer(self.llm, question, res["results"], mode, multi_doc=multi)
        corrected = False
        if not a["found"] and res["results"]:
            # v1.18 corrective retrieval (CRAG / Self-RAG): the chosen sections didn't hold the answer, so look at the
            # next-best ones once before saying "not found". Still grounded: the answer only uses retrieved text.
            tried = [r["section_id"] for r in res["results"]]
            res2 = self.retriever.retrieve(question, doc_ids, exclude=tried)
            if res2["results"]:
                a2 = answer(self.llm, question, res2["results"], mode, multi_doc=multi)
                if a2["found"]:
                    a, res, corrected = a2, res2, True
        self.logger.log("study_asked", "Study question answered", found=a["found"], source=(res["results"] or [{}])[0].get(
            "score_source"), sections=[s["section_id"] for s in a["sections"]], corrected=corrected)
        return {**a, "retrieval": res["info"].get("mode"), "score_source": (res["results"] or [{}])[0].get("score_source"),
                "corrected": corrected}

    def quiz(self, topic: str, document: str | None = None) -> dict:
        self._need()
        res = self.retriever.retrieve(topic, self.find_docs(document))
        if not res["results"]:
            raise ToolError("I couldn't find a section about that to quiz you on.")
        try:
            return self.quizzes.start(res["results"][0])
        except ValueError as e:
            raise ToolError(str(e)) from None

    def quiz_answer(self, quiz_id: str, user_answer: str) -> dict:
        if self.quizzes is None:
            raise ToolError("Quizzes need an AI model configured in .env.")
        try:
            return self.quizzes.check(quiz_id, user_answer)
        except ValueError as e:
            raise ToolError(str(e)) from None


def make_tools(svc: StudyService) -> list[Tool]:
    def list_docs(ctx: ToolContext) -> dict:
        return {"documents": [{"name": d["name"], "id": d["id"], "pages": d["pages"], "sections": d["leaves"],
                               "toc_source": d["toc_source"]} for d in svc.store.documents()]}

    def ask(ctx: ToolContext, question: str, document: str = "", mode: str = "explain") -> dict:
        a = svc.ask(question, document or None, mode)
        # the full answer + citation is shown to the user AS IS (a card in the chat); the model gets the gist
        return {"card": a["answer"], "found": a["found"], "citation": a["citation"], "spoken": a["spoken"],
                "sections": a["sections"],
                "note": "The full answer with its citation is ALREADY shown to the user. Don't repeat or rephrase it. "
                        "In voice chat, say the `spoken` gist; in text chat, add at most one short natural line "
                        "(mention the document if several are loaded), e.g. offer to quiz them."}

    def quiz(ctx: ToolContext, topic: str, document: str = "") -> dict:
        q = svc.quiz(topic, document or None)
        return {**q, "note": "Ask the user question 1 exactly, then wait. Pass their reply to study_quiz_answer."}

    def quiz_answer(ctx: ToolContext, quiz_id: str, answer: str) -> dict:
        r = svc.quiz_answer(quiz_id, answer)
        return {**r, "note": "Tell them if they were right and the feedback, briefly; then ask the next question "
                             "exactly, or give the final score."}

    def prepare_ingest(ctx: ToolContext, path: str) -> Prepared:
        p = svc.resolve(path)
        existing = next((d for d in svc.store.documents() if Path(d["path"]) == p), None)
        verb = "Re-read" if existing else "Add"
        return Prepared(op="study_ingest", paths=[], preview=str(p),
                        summary=f"{verb} '{p.name}' as a study document (read its table of contents and sections into "
                                f"JARVIS's database{', replacing the old copy' if existing else ''})",
                        classification=Classification(1, "safe", None, ["adds a study document"]))

    def ingest(ctx: ToolContext, path: str) -> dict:
        d = svc.ingest(path)
        return {"document": d["name"], "doc_id": d["id"], "sections": d["leaves"], "pages": d["pages"],
                "toc_source": d["toc_source"]}

    def prepare_delete(ctx: ToolContext, document: str) -> Prepared:
        ids = svc.find_docs(document) or []
        if len(ids) != 1:
            raise ToolError("Name exactly one document to remove.")
        d = svc.store.document(ids[0])
        return Prepared(op="study_delete", paths=[], preview=d["name"],
                        summary=f"Remove '{d['name']}' from your study documents (the PDF file itself is not deleted)",
                        classification=Classification(2, "safe", None, ["removes a study document"]))

    def delete(ctx: ToolContext, document: str) -> dict:
        ids = svc.find_docs(document) or []
        if len(ids) != 1:
            raise ToolError("Name exactly one document to remove.")
        svc.delete(ids[0])
        return {"removed": ids[0]}

    doc_param = {"type": "string", "maxLength": 200,
                 "description": "Optional: which document (name or part of it). Empty = search all of them."}
    return [
        Tool(name="study_list_documents", description="List the user's study documents (textbooks, slides, notes).",
             parameters={"type": "object", "properties": {}, "additionalProperties": False}, risk="read", handler=list_docs),
        Tool(name="study_ask",
             description="Answer a question from the user's study documents (textbooks/slides they added), grounded in "
                         "the right section with a page citation. Use for anything about their course material. "
                         "mode: 'explain' (teach simply with an example) or 'quick' (short answer).",
             parameters={"type": "object", "properties": {
                 "question": {"type": "string", "minLength": 2, "maxLength": 1000}, "document": doc_param,
                 "mode": {"type": "string", "enum": ["explain", "quick"]}},
                 "required": ["question"], "additionalProperties": False},
             risk="read", handler=ask),
        Tool(name="study_quiz",
             description="'Quiz me on X': finds the section about X in the user's study documents and starts a "
                         "3-question quiz from it (one question at a time).",
             parameters={"type": "object", "properties": {
                 "topic": {"type": "string", "minLength": 2, "maxLength": 300}, "document": doc_param},
                 "required": ["topic"], "additionalProperties": False},
             risk="read", handler=quiz),
        Tool(name="study_quiz_answer",
             description="Check the user's answer to the current quiz question and get the next question or the score.",
             parameters={"type": "object", "properties": {
                 "quiz_id": {"type": "string", "pattern": "^[0-9a-f]{10}$"},
                 "answer": {"type": "string", "minLength": 1, "maxLength": 2000}},
                 "required": ["quiz_id", "answer"], "additionalProperties": False},
             risk="read", handler=quiz_answer),
        Tool(name="study_ingest",
             description="Add a PDF (textbook, lecture slides, notes) as a study document. `path` is a path the file "
                         "tools can read (workspace or allowed folders like Downloads) or 'upload:<name>' for a file "
                         "uploaded on the dashboard. Needs approval.",
             parameters={"type": "object", "properties": {"path": {"type": "string", "minLength": 3, "maxLength": 500}},
                         "required": ["path"], "additionalProperties": False},
             risk="write", handler=ingest, prepare=prepare_ingest),
        Tool(name="study_delete", description="Remove a study document (approval card). The PDF file stays.",
             parameters={"type": "object", "properties": {"document": {"type": "string", "minLength": 1, "maxLength": 200}},
                         "required": ["document"], "additionalProperties": False},
             risk="write", handler=delete, prepare=prepare_delete),
    ]
