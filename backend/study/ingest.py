"""Turn a PDF into a section tree (v1.16, after the STAIR idea: retrieve by Table of Contents).

1. The PDF's own ToC (doc.get_toc() -> [level, title, page]) when it has one.
2. No ToC: headings detected from font size / bold spans (page.get_text("dict")).
3. Slides / flat documents: every page is a leaf titled by its first line; one LLM call groups consecutive pages into
   topics, saved as a generated ToC (toc_source = "generated"; "pages" if the LLM wasn't available).

Each LEAF section gets a page range (its start page to the page before the next heading - or that same page when the
next heading starts on it) and its text. When a heading's title is found on its pages, the text is trimmed to start at
the heading and stop at the next one, so neighbouring sections on a shared page don't bleed into each other.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

MAX_SECTION_CHARS = 60000
MIN_HEADINGS = 2


@dataclass
class Heading:
    level: int
    title: str
    page: int  # 1-based


def _clean_title(t: str) -> str:
    return " ".join(str(t or "").split())[:200]


# ---------------------------------------------------------------- the tree (pure; unit-tested without PDFs)
def build_sections(headings: list[Heading], page_count: int) -> list[dict]:
    """Headings in reading order -> sections with path strings, levels, leaf flags and page ranges (no text yet)."""
    hs = []
    for h in headings:
        title = _clean_title(h.title)
        if not title:
            continue
        hs.append(Heading(max(1, int(h.level)), title, min(max(1, int(h.page)), max(1, page_count))))
    out: list[dict] = []
    stack: list[tuple[int, str]] = []  # (level, title) of the current ancestors
    for i, h in enumerate(hs):
        while stack and stack[-1][0] >= h.level:
            stack.pop()
        path = " > ".join([t for _, t in stack] + [h.title])
        stack.append((h.level, h.title))
        nxt = hs[i + 1] if i + 1 < len(hs) else None
        is_leaf = nxt is None or nxt.level <= h.level
        if nxt is None:
            end = page_count
        else:
            end = max(h.page, nxt.page - 1) if nxt.page > h.page else h.page
        if not is_leaf:  # a parent spans until the next heading at its own level or above
            later = next((x for x in hs[i + 1:] if x.level <= h.level), None)
            end = page_count if later is None else max(h.page, later.page - 1 if later.page > h.page else h.page)
        out.append({"level": h.level, "title": h.title, "path_str": path, "page_start": h.page, "page_end": end,
                    "is_leaf": is_leaf, "_next_title": nxt.title if nxt else None,
                    "_next_page": nxt.page if nxt else None})
    return out


def _find(hay: str, needle: str) -> int:
    """Case/space-insensitive position of a heading title in page text, or -1."""
    if not needle:
        return -1
    pattern = r"\s+".join(re.escape(w) for w in needle.split())
    m = re.search(pattern, hay, re.IGNORECASE)
    return m.start() if m else -1


def fill_text(sections: list[dict], page_texts: list[str]) -> list[dict]:
    """Give each section the text of its pages, trimmed at its own heading and at the next one."""
    for s in sections:
        pages = page_texts[s["page_start"] - 1:s["page_end"]]
        text = "\n".join(pages)
        start = _find(pages[0] if pages else "", s["title"])
        if start > 0:
            text = text[start:]
        nt, np_ = s.pop("_next_title", None), s.pop("_next_page", None)
        if nt and np_ and s["is_leaf"] and np_ <= s["page_end"] + 1:
            # the next heading starts on our last page (or the one after): stop there
            cut = _find(text, nt)
            if cut > 0 and np_ <= s["page_end"]:
                text = text[:cut]
        s["text"] = text.strip()[:MAX_SECTION_CHARS]
    return sections


# ---------------------------------------------------------------- fallback 1: headings from fonts
def detect_headings(page_dicts: list[dict], max_levels: int = 3) -> list[Heading]:
    """`page_dicts[i]` = page.get_text("dict") of page i+1. A line is a heading if it is short and clearly bigger than
    the body text (or bold at body size and on its own); sizes map to levels, biggest = level 1."""
    sizes: Counter = Counter()
    lines = []
    for pno, d in enumerate(page_dicts, start=1):
        for block in d.get("blocks", []):
            for line in block.get("lines", []):
                spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
                if not spans:
                    continue
                text = _clean_title("".join(s["text"] for s in spans))
                size = round(max(s.get("size", 0) for s in spans), 1)
                bold = all((s.get("flags", 0) & 16) or "bold" in s.get("font", "").lower() for s in spans)
                sizes[size] += len(text)
                lines.append((pno, text, size, bold))
    if not sizes:
        return []
    body = sizes.most_common(1)[0][0]
    cand = []
    for pno, text, size, bold in lines:
        words = len(text.split())
        if not (1 <= words <= 14) or len(text) > 100 or text.endswith((".", ",", ";", ":")):
            continue
        if size >= body * 1.15 or (bold and size >= body and words <= 8):
            cand.append((pno, text, size, bold))
    if not cand:
        return []
    levels = sorted({c[2] for c in cand if c[2] >= body * 1.15}, reverse=True)[:max_levels]
    out = []
    for pno, text, size, bold in cand:
        if size in levels:
            lvl = levels.index(size) + 1
        elif size >= body * 1.15:
            continue  # a size beyond the deepest level we keep
        else:
            lvl = min(len(levels) + 1, max_levels + 1)  # bold body-size line: below the sized headings
        out.append(Heading(lvl, text, pno))
    return out


# ---------------------------------------------------------------- fallback 2: slides / flat documents
GROUP_SCHEMA = {"type": "object", "properties": {"topics": {"type": "array", "items": {
    "type": "object", "properties": {"title": {"type": "string"}, "start_page": {"type": "integer"}},
    "required": ["title", "start_page"], "additionalProperties": False}}},
    "required": ["topics"], "additionalProperties": False}


def first_line(text: str, page: int) -> str:
    for ln in (text or "").splitlines():
        t = _clean_title(ln)
        if len(t) >= 2:
            return t[:100]
    return f"Page {page}"


def group_pages(page_titles: list[str], llm) -> list[Heading] | None:
    """One LLM call: consecutive pages -> topics. Returns level-1 topic headings + level-2 page headings, or None."""
    if llm is None or not page_titles:
        return None
    listing = "\n".join(f"{i}: {t}" for i, t in enumerate(page_titles, start=1))
    prompt = ("These are the pages of a slide deck or flat document, each with its first line. Group CONSECUTIVE pages "
              "into topics (usually 3-15 topics). Return each topic's short title and the page it starts on. The first "
              "topic starts on page 1; start pages strictly increase.\n\n" + listing)
    try:
        data = llm.generate_json(prompt, GROUP_SCHEMA)
    except Exception:  # noqa: BLE001 - no grouping, just pages
        return None
    topics, last = [], 0
    for t in data.get("topics", []):
        try:
            sp = int(t.get("start_page"))
        except (TypeError, ValueError):
            return None
        title = _clean_title(t.get("title", ""))
        if not title or sp <= last or sp > len(page_titles):
            return None  # not consecutive / out of range: don't trust it
        topics.append((sp, title))
        last = sp
    if not topics or topics[0][0] != 1:
        return None
    out = []
    starts = {sp: title for sp, title in topics}
    for page, title in enumerate(page_titles, start=1):
        if page in starts:
            out.append(Heading(1, starts[page], page))
        out.append(Heading(2, title, page))
    return out


# ---------------------------------------------------------------- the whole thing
def ingest_pdf(path: Path, llm=None) -> dict:
    """-> {"name", "pages", "toc_source", "sections": [...]} (nothing is stored here)."""
    import pymupdf

    doc = pymupdf.open(str(path))
    try:
        n = doc.page_count
        texts = [doc[i].get_text() for i in range(n)]
        toc = [Heading(lvl, title, page) for lvl, title, page, *_ in doc.get_toc(simple=True) if page and page > 0]
        source = "pdf"
        if len(toc) < MIN_HEADINGS:
            toc = detect_headings([doc[i].get_text("dict") for i in range(n)])
            source = "headings"
        if len(toc) < MIN_HEADINGS:
            titles = [first_line(t, i) for i, t in enumerate(texts, start=1)]
            grouped = group_pages(titles, llm)
            toc = grouped or [Heading(1, t, i) for i, t in enumerate(titles, start=1)]
            source = "generated" if grouped else "pages"
    finally:
        doc.close()
    sections = fill_text(build_sections(toc, n), texts)
    return {"name": Path(path).name, "pages": n, "toc_source": source, "sections": sections}
