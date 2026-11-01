"""Answer from the retrieved sections only, with a citation (v1.16).

- The answer comes ONLY from the retrieved section text. If the text doesn't contain it, the answer says so plainly
  instead of guessing (the model reports `found: false`).
- The citation is added by CODE, never written by the model: "From 4.2.3 Electoral Systems & Political Parties,
  p.103-104." (plus the document name when several documents are loaded).
- Modes: "explain" (simply, with an example), "quick" (a short answer), and "quiz" (3 questions from the section, one
  at a time, each answer checked against the section).
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..core.db import connect

MAX_SOURCE_CHARS = 14000
QUIZ_QUESTIONS = 3

ANSWER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["found", "answer", "spoken"],
                 "properties": {"found": {"type": "boolean"}, "answer": {"type": "string"}, "spoken": {"type": "string"}}}
QUIZ_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["questions"],
               "properties": {"questions": {"type": "array", "items": {
                   "type": "object", "additionalProperties": False, "required": ["question", "answer"],
                   "properties": {"question": {"type": "string"}, "answer": {"type": "string"}}}}}}
CHECK_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["correct", "feedback"],
                "properties": {"correct": {"type": "boolean"}, "feedback": {"type": "string"}}}

QUIZ_TABLE = """
CREATE TABLE IF NOT EXISTS study_quizzes (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    section_id TEXT NOT NULL,
    questions TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    score INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0
);
"""

STYLE = {
    "explain": "Teach it simply, like a good tutor: plain words, short paragraphs, and one concrete example.",
    "quick": "Give a short, direct answer: two or three sentences at most.",
}


def section_name(r: dict) -> str:
    """The cited name: the section's own title (it carries its number, e.g. '4.2.3 Electoral Systems ...')."""
    return r.get("title") or r["path"].split(" > ")[-1]


def citation(results: list[dict], multi_doc: bool = False) -> str:
    """'From 4.2.3 Electoral Systems & Political Parties, p.103-104.' (several sections: joined with ';')."""
    parts = []
    for r in results:
        doc = f" ({r['doc_name']})" if multi_doc and r.get("doc_name") else ""
        parts.append(f"{section_name(r)}, {r['pages']}{doc}")
    return "From " + "; ".join(parts) + "." if parts else ""


def _sources(results: list[dict]) -> str:
    budget = MAX_SOURCE_CHARS // max(1, len(results))
    return "\n\n".join(f"[SECTION {i}] {r['path']} ({r['pages']})\n{r['text'][:budget]}" for i, r in enumerate(results, 1))


def answer(llm, question: str, results: list[dict], mode: str = "explain", multi_doc: bool = False) -> dict:
    """-> {"found", "answer" (markdown, ends with the citation), "spoken" (1-2 sentences), "citation", "sections"}"""
    if not results:
        return {"found": False, "answer": "I couldn't find a section about that in your documents.",
                "spoken": "I couldn't find that in your documents.", "citation": "", "sections": []}
    prompt = (f"Answer the student's question using ONLY the source sections below. {STYLE.get(mode, STYLE['explain'])}\n"
              "If the sections do not contain the answer, set found=false and say plainly what IS covered instead - "
              "do not guess or use outside knowledge. Do not include a citation; it is added for you. `spoken` is a "
              "natural one- or two-sentence version for reading aloud.\n\n"
              f"QUESTION: {question}\n\nSOURCES:\n{_sources(results)}")
    data = llm.generate_json(prompt, ANSWER_SCHEMA)
    found = bool(data.get("found"))
    body = str(data.get("answer") or "").strip() or "I couldn't work out an answer from that section."
    cite = citation(results, multi_doc)
    if not found:
        body = f"{body}\n\n(Closest section: {section_name(results[0])}, {results[0]['pages']}.)"
        cite = ""
    return {"found": found, "answer": body + (f"\n\n*{cite}*" if cite else ""), "spoken": str(data.get("spoken") or "")[:400],
            "citation": cite, "sections": [{k: r[k] for k in ("section_id", "doc_name", "path", "pages")} for r in results]}


class Quizzes:
    """'Quiz me': 3 questions from ONE section, asked one at a time, each answer checked against that section."""

    def __init__(self, db_path: Path, store, llm) -> None:
        self.db_path, self.store, self.llm = db_path, store, llm
        with connect(db_path) as conn:
            conn.executescript(QUIZ_TABLE)

    def start(self, result: dict) -> dict:
        data = self.llm.generate_json(
            f"Write {QUIZ_QUESTIONS} short quiz questions that can be answered ONLY from this section, each with its "
            f"correct answer (one or two sentences). Vary them: a definition, a why/how, an application.\n\n"
            f"SECTION: {result['path']} ({result['pages']})\n{result['text'][:MAX_SOURCE_CHARS]}", QUIZ_SCHEMA)
        qs = [q for q in data.get("questions", []) if q.get("question") and q.get("answer")][:QUIZ_QUESTIONS]
        if not qs:
            raise ValueError("Couldn't write questions for that section.")
        qid = uuid.uuid4().hex[:10]
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO study_quizzes (id, created_at, section_id, questions) VALUES (?,?,?,?)",
                         (qid, datetime.now(timezone.utc).isoformat(), result["section_id"], json.dumps(qs)))
        return {"quiz_id": qid, "number": 1, "of": len(qs), "question": qs[0]["question"],
                "citation": citation([result])}

    def _get(self, qid: str) -> dict:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT * FROM study_quizzes WHERE id = ?", (qid,)).fetchone()
        if r is None:
            raise ValueError("No such quiz.")
        return {**dict(r), "questions": json.loads(r["questions"])}

    def check(self, qid: str, user_answer: str) -> dict:
        q = self._get(qid)
        if q["done"]:
            raise ValueError("That quiz is finished. Start a new one.")
        item = q["questions"][q["position"]]
        sec = self.store.section(q["section_id"]) or {"text": ""}
        verdict = self.llm.generate_json(
            "Check a student's answer against the correct answer and the section. Be fair: accept answers that are "
            "right in substance even if worded differently. `feedback`: one or two encouraging sentences, saying what "
            f"was right or missing.\n\nQUESTION: {item['question']}\nCORRECT ANSWER: {item['answer']}\n"
            f"STUDENT ANSWER: {user_answer}\n\nSECTION:\n{sec['text'][:6000]}", CHECK_SCHEMA)
        correct = bool(verdict.get("correct"))
        pos, score = q["position"] + 1, q["score"] + int(correct)
        done = pos >= len(q["questions"])
        with connect(self.db_path) as conn:
            conn.execute("UPDATE study_quizzes SET position=?, score=?, done=? WHERE id=?", (pos, score, int(done), qid))
        out = {"correct": correct, "feedback": str(verdict.get("feedback") or ""), "correct_answer": item["answer"]}
        if done:
            out.update(finished=True, score=f"{score}/{len(q['questions'])}")
        else:
            out.update(finished=False, number=pos + 1, of=len(q["questions"]), next_question=q["questions"][pos]["question"])
        return out
