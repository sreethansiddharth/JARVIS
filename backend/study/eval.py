"""Evaluate Study Retrieval (v1.16) - BM25 vs LLM-on-ToC vs the hybrid, on YOUR questions.

    # 1. draft candidate questions per section (then REVIEW AND CORRECT them by hand)
    .venv\\Scripts\\python -m backend.study.eval draft --doc "Politics" --out study_questions.json
    # 2. run the three systems and write a markdown table to backend/study/results/
    .venv\\Scripts\\python -m backend.study.eval run --doc "Politics" --questions study_questions.json

Questions file: a JSON list of {"question": ..., "gold_section_id": ...} (ids as listed on the Study page / ToC API).

Metrics per system:
- Recall@1 / Recall@3: the gold section is the first / among the first three returned.
- Invalid-section rate: share of questions where the MODEL answered with a section id that doesn't exist among the ids
  it was offered (before the code rejects it and falls back). BM25 can't be invalid. The constrained enum should keep
  this near 0; the code guarantees nothing invalid is ever returned regardless.
- Fallback rate: share of questions where the hybrid had to fall back to BM25's top 3.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from ..core.llm import LLMError
from .retrieve import Retriever

SYSTEMS = (("bm25", "BM25 only"), ("toc", "LLM on ToC only (no shortlist)"), ("hybrid", "Hybrid: BM25 top-15 -> LLM picks"))
RESULTS_DIR = Path(__file__).resolve().parent / "results"
DRAFT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["questions"],
                "properties": {"questions": {"type": "array", "items": {"type": "string"}}}}


class PatientLLM:
    """Waits out rate limits instead of failing, so a free-tier quota doesn't masquerade as a retrieval failure."""

    def __init__(self, llm, sleep=time.sleep, tries: int = 6) -> None:
        self.llm, self.sleep, self.tries = llm, sleep, tries
        self.calls = 0

    def generate_json(self, prompt, schema, system=""):
        for attempt in range(self.tries):
            try:
                self.calls += 1
                return self.llm.generate_json(prompt, schema, system)
            except LLMError as e:
                if not e.retryable or attempt == self.tries - 1:
                    raise
                self.sleep(min(max(e.retry_after or 5 * (attempt + 1), 2), 65))
        raise AssertionError("unreachable")

    def __getattr__(self, name):
        return getattr(self.llm, name)


def load_questions(path: Path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data["items"] if isinstance(data, dict) else data
    out = [{"question": str(q["question"]), "gold_section_id": str(q["gold_section_id"])} for q in items
           if q.get("question") and q.get("gold_section_id")]
    if not out:
        raise ValueError("No {question, gold_section_id} items in that file.")
    return out


def evaluate(retriever: Retriever, doc_id: str, questions: list[dict], systems=SYSTEMS, delay: float = 0.0,
             sleep=time.sleep) -> dict:
    """-> {system_key: {"label", "n", "recall@1", "recall@3", "invalid_rate", "fallback_rate", "rows": [...]}}"""
    valid = {s["id"] for s in retriever.store.sections(doc_id, leaves_only=True)}
    unknown = [q["gold_section_id"] for q in questions if q["gold_section_id"] not in valid]
    if unknown:
        raise ValueError(f"These gold ids are not leaf sections of the document: {unknown[:5]}")
    report = {}
    for key, label in systems:
        rows, h1, h3, invalid, fallback = [], 0, 0, 0, 0
        for q in questions:
            res = retriever.retrieve(q["question"], [doc_id], mode=key)
            ids = [r["section_id"] for r in res["results"]]
            assert all(i in valid for i in ids), "an invalid section was returned"  # the guarantee, checked again
            hit1, hit3 = ids[:1] == [q["gold_section_id"]], q["gold_section_id"] in ids[:3]
            bad = res["info"].get("invalid", 0) > 0
            fb = bool(res["results"]) and res["results"][0]["score_source"] == "bm25_fallback"
            h1, h3, invalid, fallback = h1 + hit1, h3 + hit3, invalid + bad, fallback + fb
            rows.append({"question": q["question"], "gold": q["gold_section_id"], "returned": ids, "hit@1": hit1,
                         "hit@3": hit3, "invalid": bad, "fallback": fb})
            if delay and key != "bm25":
                sleep(delay)
        n = len(questions)
        report[key] = {"label": label, "n": n, "recall@1": h1 / n, "recall@3": h3 / n, "invalid_rate": invalid / n,
                       "fallback_rate": fallback / n, "rows": rows}
    return report


def to_markdown(report: dict, doc_name: str, model: str, when: datetime | None = None) -> str:
    when = when or datetime.now()
    n = next(iter(report.values()))["n"] if report else 0
    lines = [f"# Study Retrieval evaluation: {doc_name}", "",
             f"{when:%Y-%m-%d %H:%M} · {n} questions · model: `{model}`", "",
             "| System | Recall@1 | Recall@3 | Invalid-section rate | BM25 fallback |",
             "|---|---:|---:|---:|---:|"]
    for key, r in report.items():
        fb = f"{r['fallback_rate']:.0%}" if key == "hybrid" else "-"
        inv = "0% (n/a)" if key == "bm25" else f"{r['invalid_rate']:.0%}"
        lines.append(f"| {r['label']} | {r['recall@1']:.0%} | {r['recall@3']:.0%} | {inv} | {fb} |")
    lines += ["", "Invalid-section rate = the model named a section id that wasn't among the ids it was offered (it is "
              "then rejected and retried / replaced by BM25, so no invalid section is ever returned).", "",
              "## Misses (Recall@3)", ""]
    for key, r in report.items():
        misses = [x for x in r["rows"] if not x["hit@3"]]
        lines.append(f"**{r['label']}**: {len(misses)} miss(es)")
        lines += [f"- {x['question']} -> gold `{x['gold']}`, got {', '.join(f'`{i}`' for i in x['returned']) or 'nothing'}"
                  for x in misses[:15]]
        lines.append("")
    return "\n".join(lines)


def draft_questions(llm, store, doc_id: str, per_section: int = 2, limit: int = 40) -> list[dict]:
    """Candidate test questions per leaf section, for YOU to review and correct before using them."""
    out = []
    for s in store.sections(doc_id, leaves_only=True)[:limit]:
        if len(s["text"]) < 80:
            continue
        try:
            data = llm.generate_json(
                f"Write {per_section} questions a student might ask that are answered by THIS section specifically "
                "(not by the rest of the book). Use the student's own words, not the section title. One line each.\n\n"
                f"SECTION: {s['path_str']}\n{s['text'][:4000]}", DRAFT_SCHEMA)
        except LLMError:
            continue
        for q in (data.get("questions") or [])[:per_section]:
            out.append({"question": str(q).strip(), "gold_section_id": s["id"], "section": s["path_str"],
                        "needs_review": True})
    return out


def _setup(doc: str):
    from ..core.config import load_settings_or_exit
    from ..core.db import init_db
    from ..core.llm import make_llm
    from .store import StudyStore

    settings = load_settings_or_exit()
    init_db(settings.jarvis_db_path)
    store = StudyStore(settings.jarvis_db_path)
    matches = [d for d in store.documents() if d["id"] == doc or doc.lower() in d["name"].lower()]
    if len(matches) != 1:
        sys.exit(f"Name exactly one study document (found {len(matches)}): " + ", ".join(d["name"] for d in store.documents()))
    llm = make_llm(settings)
    if llm is None:
        sys.exit("No AI model configured in .env.")
    model = settings.groq_model if settings.jarvis_llm_provider == "groq" else settings.gemini_model
    return store, matches[0], PatientLLM(llm), f"{settings.jarvis_llm_provider}:{model}"


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Study Retrieval evaluation")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("draft", help="draft candidate questions per section (review them by hand!)")
    d.add_argument("--doc", required=True)
    d.add_argument("--out", required=True)
    d.add_argument("--per-section", type=int, default=2)
    r = sub.add_parser("run", help="run BM25 / LLM-on-ToC / hybrid and write a markdown table")
    r.add_argument("--doc", required=True)
    r.add_argument("--questions", required=True)
    r.add_argument("--delay", type=float, default=0.0, help="seconds between LLM questions (free-tier rate limits)")
    a = ap.parse_args(argv)
    store, doc, llm, model = _setup(a.doc)
    if a.cmd == "draft":
        qs = draft_questions(llm, store, doc["id"], a.per_section)
        Path(a.out).write_text(json.dumps(qs, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Drafted {len(qs)} questions -> {a.out}. Review them: fix wording, correct gold_section_id, delete bad ones.")
        return
    report = evaluate(Retriever(store, llm), doc["id"], load_questions(Path(a.questions)), delay=a.delay)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"{datetime.now():%Y%m%d-%H%M}-{Path(doc['name']).stem[:40].replace(' ', '_')}.md"
    out.write_text(to_markdown(report, doc["name"], model), encoding="utf-8")
    for key, x in report.items():
        print(f"{x['label']:40} R@1 {x['recall@1']:.0%}  R@3 {x['recall@3']:.0%}  invalid {x['invalid_rate']:.0%}")
    print(f"Saved {out}  ({llm.calls} model calls)")


if __name__ == "__main__":
    main()
