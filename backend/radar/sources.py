"""Where the AI Radar looks (v1.19). Fixed URLs only: nothing about the user is ever sent out, and everything that
comes back is UNTRUSTED text (data, never instructions)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from html import unescape

ARXIV = ("https://export.arxiv.org/api/query?search_query=cat:cs.AI+OR+cat:cs.CL+OR+cat:cs.LG+OR+cat:cs.HC"
         "&sortBy=submittedDate&sortOrder=descending&max_results=60")
HF_PAPERS = "https://huggingface.co/api/daily_papers"
FEEDS = {  # frontier labs and model news
    "OpenAI": "https://openai.com/news/rss.xml",
    "Google DeepMind": "https://deepmind.google/blog/rss.xml",
    "Google AI": "https://blog.google/technology/ai/rss/",
    "Hugging Face": "https://huggingface.co/blog/feed.xml",
}
# fixed queries (never built from the user's data), for granted/published patents and new model features
PATENT_QUERIES = ("new patent granted AI assistant language model", "patent application LLM agent memory voice assistant")
MAX_TEXT = 1500
ATOM = "{http://www.w3.org/2005/Atom}"


def clean(text: str, limit: int = MAX_TEXT) -> str:
    t = unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return " ".join(t.split())[:limit]


def parse_arxiv(xml: str) -> list[dict]:
    out = []
    for e in ET.fromstring(xml).iter(f"{ATOM}entry"):
        url = (e.findtext(f"{ATOM}id") or "").strip()
        if url:
            out.append({"source": "arXiv", "url": url.replace("http://", "https://"),
                        "title": clean(e.findtext(f"{ATOM}title") or "", 300),
                        "text": clean(e.findtext(f"{ATOM}summary") or ""),
                        "published": (e.findtext(f"{ATOM}published") or "")[:10]})
    return out


def parse_hf(data) -> list[dict]:
    out = []
    for row in data if isinstance(data, list) else []:
        p = row.get("paper") if isinstance(row, dict) else None
        if isinstance(p, dict) and p.get("id"):
            out.append({"source": "Hugging Face papers", "url": f"https://huggingface.co/papers/{p['id']}",
                        "title": clean(str(p.get("title") or ""), 300), "text": clean(str(p.get("summary") or "")),
                        "published": str(p.get("publishedAt") or "")[:10]})
    return out


def parse_feed(xml: str, source: str) -> list[dict]:
    root = ET.fromstring(xml)
    out = []
    for it in root.iter("item"):  # RSS
        link = (it.findtext("link") or "").strip()
        if link.startswith("https://"):
            out.append({"source": source, "url": link, "title": clean(it.findtext("title") or "", 300),
                        "text": clean(it.findtext("description") or ""), "published": (it.findtext("pubDate") or "")[:16]})
    for e in root.iter(f"{ATOM}entry"):  # Atom
        el = e.find(f"{ATOM}link")
        link = (el.get("href") if el is not None else "") or ""
        if link.startswith("https://"):
            out.append({"source": source, "url": link, "title": clean(e.findtext(f"{ATOM}title") or "", 300),
                        "text": clean(e.findtext(f"{ATOM}summary") or e.findtext(f"{ATOM}content") or ""),
                        "published": (e.findtext(f"{ATOM}updated") or "")[:10]})
    return out[:30]


def fetch_all(http, search_fn=None, logger=None) -> list[dict]:
    """Everything new from every source; one failing source never stops the rest."""
    items: list[dict] = []

    def attempt(name, fn):
        try:
            items.extend(fn())
        except Exception as e:  # noqa: BLE001
            if logger:
                logger.log("radar_source_error", f"AI Radar couldn't read {name}", source=name, error=type(e).__name__)

    def get(url):
        r = http.get(url, follow_redirects=True)
        r.raise_for_status()
        return r

    attempt("arXiv", lambda: parse_arxiv(get(ARXIV).text))
    attempt("Hugging Face papers", lambda: parse_hf(get(HF_PAPERS).json()))
    for name, url in FEEDS.items():
        attempt(name, lambda url=url, name=name: parse_feed(get(url).text, name))
    if search_fn is not None:
        for q in PATENT_QUERIES:
            attempt("patents", lambda q=q: [
                {"source": "Patents / web", "url": str(r.get("href") or r.get("link") or ""),
                 "title": clean(str(r.get("title") or ""), 300), "text": clean(str(r.get("body") or r.get("snippet") or "")),
                 "published": ""}
                for r in search_fn(q, 6) if str(r.get("href") or r.get("link") or "").startswith("https://")])
    seen, unique = set(), []
    for it in items:
        if it["url"] and it["title"] and it["url"] not in seen:
            seen.add(it["url"])
            unique.append(it)
    return unique
