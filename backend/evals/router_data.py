"""Data for a small local router model (v1.17) - the atlas's Qwen3 / FunctionGemma + QLoRA project.

OFF by default. With JARVIS_ROUTER_LOG=true in .env, every chat request is appended to data/router/requests.jsonl
(local only): your message (sensitive values redacted by the scanner), which tools JARVIS's model chose, and how it was
entered. After a few weeks, export it for fine-tuning, REVIEW the file (fix wrong tool choices, delete anything
private), and train a small model on a free Colab GPU; then compare its accuracy with the big model on held-out
requests.

    .venv\\Scripts\\python -m backend.evals.router_data export --out router_train.jsonl [--min-count 1]
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from ..brain import scanner


def log_request(path: Path, text: str, tools: list[str], input_mode: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"ts": datetime.now(timezone.utc).isoformat(), "text": scanner.redact(text)[:2000], "tools": tools,
           "input": input_mode}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def export(src: Path, out: Path, min_count: int = 1) -> dict:
    """requests.jsonl -> chat-format training rows: the user's request -> the tool route (or 'chat' when none)."""
    rows = [json.loads(line) for line in Path(src).read_text(encoding="utf-8").splitlines() if line.strip()]
    routes = Counter("|".join(r["tools"]) or "chat" for r in rows)
    keep = [r for r in rows if routes["|".join(r["tools"]) or "chat"] >= min_count]
    with open(out, "w", encoding="utf-8") as f:
        for r in keep:
            target = {"tools": r["tools"]} if r["tools"] else {"tools": [], "route": "chat"}
            f.write(json.dumps({"messages": [{"role": "user", "content": r["text"]},
                                             {"role": "assistant", "content": json.dumps(target)}]}, ensure_ascii=False) + "\n")
    return {"requests": len(rows), "exported": len(keep), "routes": dict(routes.most_common())}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Export JARVIS request logs for a local router model")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--out", required=True)
    e.add_argument("--min-count", type=int, default=1, help="drop routes seen fewer times than this")
    a = ap.parse_args(argv)
    from ..core.config import load_settings_or_exit

    src = load_settings_or_exit().jarvis_db_path.parent / "router" / "requests.jsonl"
    if not src.exists():
        raise SystemExit("No requests logged yet. Set JARVIS_ROUTER_LOG=true in .env, restart JARVIS and use it a while.")
    stats = export(src, Path(a.out), a.min_count)
    print(f"Exported {stats['exported']} of {stats['requests']} requests -> {a.out}. Review it before training.")
    print("Routes:", stats["routes"])


if __name__ == "__main__":
    main()
