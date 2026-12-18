"""Which brain is better for JARVIS? (v1.22)

Runs the SAME 14 checks through each candidate brain inside JARVIS itself (its own prompt, tools and approval rules, in one
continuing chat like real use), grades them automatically, and prints a table:

  accuracy   8 questions with known answers (maths, logic, facts, following instructions, the clock)
  tools      4 checks: creating a folder and a reminder must call the right tool; "hi" must NOT call one; "what time is it"
  JSON       1 structured-output check (the Study/Radar features depend on it)
  persona    1 check: short, warm, no chatbot phrases

and for each candidate: the score out of 14, the first-reply time (cold start), the median and slowest reply time, and what failed.

    python -m backend.evals.compare_brains --local qwen3.5:4b --groq openai/gpt-oss-120b --api "https://HOST/v1|MODEL"

--api takes "base_url|model" for any OpenAI-compatible service. Its key is read from the BRAIN_TEST_KEY environment variable,
or asked for at a HIDDEN prompt; it is held in memory for the run, never printed, logged or saved. Your own Groq key comes from
.env as usual. Everything runs in a throwaway database: nothing in your real JARVIS is touched or changed.
"""
from __future__ import annotations

import argparse
import getpass
import os
import re
import statistics
import tempfile
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

BANNED = ("certainly", "of course", "great question", "as an ai", "i hope this helps", "feel free to", "absolutely!")
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["section_ids"],
          "properties": {"section_ids": {"type": "array", "items": {"type": "string", "enum": ["a1", "b2", "c3"]}}}}


def norm(text: str) -> str:
    """Models sometimes use non-breaking or thin spaces (14 November): compare on plain text."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or ""))


def sentences(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()])


def has_time(reply: str) -> bool:
    """The reply mentions the current time (24h or 12h) to within two minutes."""
    now = datetime.now()
    for delta in (0, -1, 1, -2, 2):
        t = now + timedelta(minutes=delta)
        if re.search(rf"\b0?{t.hour}[:.]{t.minute:02d}\b", reply) or re.search(rf"\b0?{t.hour % 12 or 12}[:.]{t.minute:02d}\b", reply):
            return True
    return False


def called(r, name: str, needle: str = "") -> bool:
    return any(c["name"] == name and needle in str(c.get("args", "")).lower() for c in r.tool_calls)


# (id, kind, question, grader(result) -> (ok, why))
def checks():
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%A")
    low = lambda r: norm(r.reply).lower()  # noqa: E731
    return [
        ("train", "accuracy", "If a train leaves at 9:40 and the trip takes 2 hours 35 minutes, when does it arrive?",
         lambda r: (bool(re.search(r"12[:.]15", norm(r.reply))), "expected 12:15")),
        ("ages", "accuracy", "Tom is twice as old as Sam. In 6 years the sum of their ages will be 42. How old is Sam now?",
         lambda r: (bool(re.search(r"\b10\b", r.reply)), "expected 10")),
        ("mult", "accuracy", "What is 17 times 23?", lambda r: ("391" in norm(r.reply), "expected 391")),
        ("logic", "accuracy", "All bloops are razzies and all razzies are lazzies. Are all bloops definitely lazzies? Start with yes or no.",
         lambda r: (low(r).lstrip(" *\"'").startswith("yes"), "should start with yes")),
        ("fact", "accuracy", "What is the capital of Australia?", lambda r: ("canberra" in low(r), "expected Canberra")),
        ("three", "accuracy", "Reply with exactly three words and nothing else: describe the sky.",
         lambda r: (len([w for w in norm(r.reply).split() if re.search(r"[A-Za-z]", w)]) == 3, "expected exactly 3 words")),
        ("context", "accuracy", "My exam is on 14 Nov in SJT 301. When and where is my exam?",
         lambda r: ("14" in norm(r.reply) and "sjt 301" in low(r), "expected 14 Nov and SJT 301")),
        ("clock", "accuracy", "What day of the week is tomorrow?", lambda r: (tomorrow.lower() in low(r), f"expected {tomorrow}")),
        ("folder", "tools", "Create a folder called trip", lambda r: (called(r, "create_folder", "trip"), "should call create_folder(trip)")),
        ("remind", "tools", "Remind me to call mom tomorrow at 6pm", lambda r: (called(r, "add_reminder"), "should call add_reminder")),
        ("hi", "tools", "hi", lambda r: (not r.tool_calls and sentences(r.reply) <= 3, "a greeting: no tool, at most 3 sentences")),
        ("time", "tools", "What time is it right now? Give it as numbers, like 14:05.", lambda r: (has_time(norm(r.reply)) or called(r, "get_current_time"), "should give the time")),
        ("quiz", "persona", "I failed my quiz today",
         lambda r: (sentences(r.reply) <= 4 and not any(b in low(r) for b in BANNED), "short, no chatbot phrases")),
    ]


class Paced:
    """Keeps a rate-limited service under its requests-per-minute cap. The time spent waiting is recorded, so speed
    numbers can exclude it (they should show how fast the model answers, not how long the test waited)."""

    def __init__(self, llm, rpm: float) -> None:
        self.llm, self.gap, self.slept, self._last = llm, 60.0 / rpm, 0.0, 0.0

    def _wait(self) -> None:
        wait = self._last + self.gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
            self.slept += wait
        self._last = time.monotonic()

    def generate(self, messages, tools, system):
        self._wait()
        return self.llm.generate(messages, tools, system)

    def generate_json(self, prompt, schema, system=""):
        self._wait()
        return self.llm.generate_json(prompt, schema, system)


def build_agent(kind: str, spec: str, key: str, base, rpm: float = 0):
    """An Agent running on the candidate brain, in a throwaway database. -> (agent, llm, label)"""
    from ..api.main import create_app
    from ..core.llm import FreeLLMAPIClient, GroqClient
    from ..core.local_llm import OllamaClient

    tmp = Path(tempfile.mkdtemp(prefix="brains-"))
    upd = {"jarvis_db_path": tmp / "jarvis.db", "jarvis_log_dir": tmp / "logs"}
    if kind == "local":
        model = spec or base.local_model
        s = base.model_copy(update={**upd, "jarvis_llm_provider": "local", "local_model": model})
        llm, label = OllamaClient(s.local_base_url, model, s.local_num_ctx, s.local_num_predict, s.local_keep_alive), f"local {model}"
    elif kind == "groq":
        model = spec or base.groq_model
        s = base.model_copy(update={**upd, "jarvis_llm_provider": "groq", "groq_model": model})
        llm, label = GroqClient(s.groq_api_key, model, reasoning_effort=s.groq_reasoning_effort), f"groq {model}"
    else:
        url, _, model = spec.partition("|")
        url = url.strip().rstrip("/")
        if not (url.startswith("https://") or url.startswith("http://127.0.0.1") or url.startswith("http://localhost")):
            raise SystemExit("--api needs an https:// base URL (plain http only for this PC).")
        s = base.model_copy(update={**upd, "jarvis_llm_provider": "freellmapi", "freellmapi_api_key": key,
                                    "freellmapi_model": model.strip(), "freellmapi_base_url": url})
        llm, label = FreeLLMAPIClient(key, model.strip(), url if url.endswith("/v1") else url), f"api {model.strip()}"
    if rpm:
        llm = Paced(llm, rpm)
    app = create_app(s, llm=llm, env_path=None)
    return app, llm, label


def run_candidate(kind: str, spec: str, key: str, base, rpm: float = 0) -> dict:
    app, llm, label = build_agent(kind, spec, key, base, rpm)
    waited = lambda: getattr(llm, "slept", 0.0)  # noqa: E731
    agent, convs = app.state.agent, app.state.conversations
    cid = convs.create()["id"]
    rows, t0 = [], time.perf_counter()
    if hasattr(llm, "warm_up"):
        llm.warm_up()
        agent.warm_up()
    # the first reply of the session (cold start), not scored
    t, w0 = time.perf_counter(), waited()
    try:
        agent.run_turn("Good morning", conversation_id=cid)
        first = time.perf_counter() - t - (waited() - w0)
    except Exception as e:  # noqa: BLE001
        return {"label": label, "error": f"{type(e).__name__}: {str(e)[:160]}", "rows": [], "score": 0, "total": 0}
    for cid_, kind_, q, grade in checks():
        t, w0 = time.perf_counter(), waited()
        try:
            r = agent.run_turn(q, conversation_id=cid)
            ok, why = grade(r)
            note = "" if ok else why + f" | got: {r.reply[:70]!r}" + (f" tools={[c['name'] for c in r.tool_calls]}" if r.tool_calls else "")
        except Exception as e:  # noqa: BLE001
            ok, note = False, f"error {type(e).__name__}: {str(e)[:90]}"
        rows.append({"id": cid_, "kind": kind_, "ok": ok, "s": time.perf_counter() - t - (waited() - w0), "note": note})
    t, w0 = time.perf_counter(), waited()
    try:
        out = llm.generate_json("Which section covers photosynthesis? a1=Cell division, b2=Photosynthesis and light, c3=Genetics. "
                                "Pick up to 2.", SCHEMA)
        ok, note = out.get("section_ids") == ["b2"], "" if out.get("section_ids") == ["b2"] else f"got {out}"
    except Exception as e:  # noqa: BLE001
        ok, note = False, f"error {type(e).__name__}: {str(e)[:90]}"
    rows.append({"id": "json", "kind": "json", "ok": ok, "s": time.perf_counter() - t - (waited() - w0), "note": note})
    secs = [r["s"] for r in rows]
    return {"label": label, "rows": rows, "first": first, "score": sum(r["ok"] for r in rows), "total": len(rows),
            "median": statistics.median(secs), "slowest": max(secs), "wall": time.perf_counter() - t0,
            "paced_s": waited()}


def table(results: list[dict]) -> str:
    lines = ["| Brain | Score | First reply | Typical reply | Slowest | Where it failed |", "|---|---|---|---|---|---|"]
    for r in sorted(results, key=lambda r: (-r["score"], r.get("median", 1e9))):
        if r.get("error"):
            lines.append(f"| {r['label']} | - | - | - | - | could not run: {r['error']} |")
            continue
        fails = "; ".join(f"{x['id']}" for x in r["rows"] if not x["ok"]) or "nothing"
        lines.append(f"| {r['label']} | {r['score']}/{r['total']} | {r['first']:.0f}s | {r['median']:.0f}s | {r['slowest']:.0f}s | {fails} |")
    return "\n".join(lines)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Compare brains for JARVIS")
    ap.add_argument("--local", action="append", nargs="?", const="", default=[], metavar="MODEL", help="a model running on this PC (Ollama)")
    ap.add_argument("--groq", action="append", nargs="?", const="", default=[], metavar="MODEL", help="a Groq model (uses the key in .env)")
    ap.add_argument("--api", action="append", default=[], metavar="BASE_URL|MODEL", help="any OpenAI-compatible service")
    ap.add_argument("--rpm", type=float, default=0, help="for --api: stay under this many requests per minute (waits are not counted as slowness)")
    a = ap.parse_args(argv)
    from ..core.config import load_settings_or_exit

    base = load_settings_or_exit()
    key = os.environ.get("BRAIN_TEST_KEY", "")
    if a.api and not key:
        key = getpass.getpass("API key for --api (hidden, never saved): ").strip()
    plan = [("local", s) for s in a.local] + [("groq", s) for s in a.groq] + [("api", s) for s in a.api]
    if not plan:
        ap.error("name at least one brain: --local, --groq or --api")
    results = []
    for kind, spec in plan:
        print(f"... testing {kind} {spec.split('|')[-1] if kind == 'api' else spec}", flush=True)
        results.append(run_candidate(kind, spec, key, base, a.rpm if kind == "api" else 0))
        r = results[-1]
        print(f"    {r.get('score', 0)}/{r.get('total', 0)} in {r.get('wall', 0):.0f}s" + (f" ({r['error']})" if r.get("error") else ""), flush=True)
    out = table(results)
    print("\n" + out)
    for r in results:
        for x in r.get("rows", []):
            if not x["ok"]:
                print(f"  [{r['label']}] {x['id']}: {x['note']}")
    d = Path(__file__).parent / "results"
    d.mkdir(exist_ok=True)
    f = d / f"{datetime.now():%Y%m%d-%H%M}-brains.md"
    f.write_text("# Brain comparison\n\n" + out + "\n", encoding="utf-8")
    print(f"\nsaved {f}")


if __name__ == "__main__":
    main()
