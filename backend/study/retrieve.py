"""Find the section(s) that answer a question (v1.16).

Stage A - BM25 over leaf sections (title + text) -> top 15 candidates. One index per document, cached, rebuilt when
          the document is (re)ingested.
Stage B - one LLM call sees the question, the whole Table of Contents (path strings, for structure) and each
          candidate's id + path + first ~300 characters, and picks up to 3 ids, best first. The answer is CONSTRAINED:
          the JSON schema's `enum` lists only the candidate ids (the provider's structured output), and the code then
          checks every id again. Invalid or failed -> retry once -> BM25's top 3. A section that doesn't exist is
          never returned.

Modes (for the evaluation): "hybrid" (A then B), "bm25" (A only), "toc" (B over ALL leaf sections, no shortlist).
"""
from __future__ import annotations

import re
import threading

SHORTLIST = 15
PICK = 3
SNIPPET = 300
MAX_TOC_LINES = 600
STOP = set("a an the of to in on for and or is are was were be by with as at from that this it its what which who how "
           "why when where does do did can could should would about into than then there their they them i me my".split())


def tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in STOP and len(w) > 1]


def pages_label(s: dict) -> str:
    a, b = s["page_start"], s["page_end"]
    return f"p.{a}" if a == b else f"p.{a}-{b}"


class Retriever:
    def __init__(self, store, llm=None) -> None:
        self.store, self.llm = store, llm
        self._cache: dict[str, tuple] = {}  # doc_id -> (BM25Okapi, leaves)
        self._lock = threading.Lock()

    def invalidate(self, doc_id: str) -> None:
        with self._lock:
            self._cache.pop(doc_id, None)

    def _index(self, doc_id: str):
        with self._lock:
            hit = self._cache.get(doc_id)
        if hit:
            return hit
        from rank_bm25 import BM25Okapi

        leaves = self.store.sections(doc_id, leaves_only=True)
        corpus = [tokens(s["title"] + " " + s["title"] + " " + s["text"]) or ["_"] for s in leaves]  # title counts double
        idx = (BM25Okapi(corpus), leaves) if leaves else (None, [])
        with self._lock:
            self._cache[doc_id] = idx
        return idx

    def _docs(self, doc_ids) -> list[dict]:
        docs = self.store.documents()
        return [d for d in docs if not doc_ids or d["id"] in doc_ids]

    # ---------------- stage A ----------------
    def bm25(self, question: str, doc_ids=None, k: int = SHORTLIST) -> list[tuple[dict, float]]:
        q = tokens(question)
        scored: list[tuple[dict, float]] = []
        for d in self._docs(doc_ids):
            idx, leaves = self._index(d["id"])
            if idx is None or not q:
                continue
            for s, sc in zip(leaves, idx.get_scores(q)):
                scored.append(({**s, "doc_name": d["name"]}, float(sc)))
        scored.sort(key=lambda x: -x[1])
        return scored[:k]

    # ---------------- stage B ----------------
    def _toc_lines(self, docs: list[dict]) -> str:
        lines = []
        for d in docs:
            prefix = f"[{d['name']}] " if len(docs) > 1 else ""
            for s in self.store.sections(d["id"]):
                lines.append(f"{prefix}{s['path_str']} ({pages_label(s)})")
        if len(lines) > MAX_TOC_LINES:
            lines = lines[:MAX_TOC_LINES] + [f"... ({len(lines) - MAX_TOC_LINES} more)"]
        return "\n".join(lines)

    def pick(self, question: str, candidates: list[dict], docs: list[dict], snippets: bool = True) -> tuple[list[str], dict]:
        """Ask the LLM to choose up to 3 candidate ids. -> (valid ids, {"attempts", "invalid": count of bad answers})."""
        info = {"attempts": 0, "invalid": 0, "error": None}
        if self.llm is None or not candidates:
            return [], info
        allowed = [c["id"] for c in candidates]
        schema = {"type": "object", "additionalProperties": False, "required": ["section_ids"],
                  "properties": {"section_ids": {"type": "array", "items": {"type": "string", "enum": allowed}}}}
        if snippets:
            listing = "\n\n".join(f"id: {c['id']}\npath: {c['path_str']} ({pages_label(c)})\n"
                                  f"starts: {' '.join(c['text'][:SNIPPET].split())}" for c in candidates)
        else:
            listing = "\n".join(f"id: {c['id']} | {c['path_str']} ({pages_label(c)})" for c in candidates)
        prompt = ("Pick the section(s) of the document most likely to contain the answer to the question. Use the Table "
                  "of Contents to understand the structure. Answer with up to 3 section ids from the candidate list, "
                  "best first, and nothing else.\n\n"
                  f"QUESTION: {question}\n\nTABLE OF CONTENTS:\n{self._toc_lines(docs)}\n\nCANDIDATE SECTIONS:\n{listing}")
        for _ in range(2):  # one retry
            info["attempts"] += 1
            try:
                data = self.llm.generate_json(prompt, schema)
            except Exception as e:  # noqa: BLE001 - counted, then retried / fallen back
                info["error"] = type(e).__name__
                continue
            raw = data.get("section_ids") if isinstance(data, dict) else None
            ids = [i for i in raw if isinstance(i, str)] if isinstance(raw, list) else []
            if not ids or any(i not in allowed for i in ids):
                info["invalid"] += 1
                continue
            return list(dict.fromkeys(ids))[:PICK], info
        return [], info

    # ---------------- the whole thing ----------------
    def retrieve(self, question: str, doc_ids=None, mode: str = "hybrid", k: int = PICK, exclude=()) -> dict:
        """-> {"results": [{section_id, doc_id, doc_name, path, pages, text, score_source}], "info": {...}}
        `exclude`: section ids already tried (v1.18 corrective retry) - they are left out of the candidates."""
        docs = self._docs(doc_ids)
        skip = set(exclude)
        names = {d["id"]: d["name"] for d in docs}
        if mode == "toc":
            candidates = [{**s, "doc_name": names[d["id"]]} for d in docs
                          for s in self.store.sections(d["id"], leaves_only=True) if s["id"] not in skip]
            ids, info = self.pick(question, candidates, docs, snippets=False)
            chosen, source = ([c for i in ids for c in candidates if c["id"] == i], "llm") if ids else ([], "none")
        else:
            shortlist = self.bm25(question, doc_ids, k=SHORTLIST + len(skip))
            candidates = [s for s, _ in shortlist if s["id"] not in skip][:SHORTLIST]
            info = {"attempts": 0, "invalid": 0, "error": None}
            if mode == "hybrid" and candidates:
                ids, info = self.pick(question, candidates, docs)
                if ids:
                    chosen, source = [c for i in ids for c in candidates if c["id"] == i], "llm"
                else:
                    chosen, source = candidates[:k], "bm25_fallback"
            else:
                chosen, source = candidates[:k], "bm25"
        results = [{"section_id": c["id"], "doc_id": c["doc_id"], "doc_name": c["doc_name"], "path": c["path_str"],
                    "title": c["title"], "pages": pages_label(c), "page_start": c["page_start"], "page_end": c["page_end"],
                    "text": c["text"], "score_source": source} for c in chosen[:k]]
        # belt and braces: everything returned really exists
        results = [r for r in results if self.store.section(r["section_id"]) is not None]
        return {"results": results, "info": {**info, "mode": mode, "candidates": len(candidates)}}
