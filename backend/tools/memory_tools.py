"""Memory tools. remember/forget change stored state, so they go through approval (Tier 3, Safe mode)."""
from __future__ import annotations

from ..memory.store import CATEGORIES, MAX_CHARS, MIN_CHARS, MemoryRejected, check_content
from .registry import Prepared, Tool, ToolContext, ToolError


def _store(ctx: ToolContext):
    if ctx.memory is None:
        raise ToolError("Memory is not available.")
    return ctx.memory


def prepare_remember(ctx: ToolContext, category: str, content: str) -> Prepared:
    store = _store(ctx)
    try:
        text = check_content(content)
    except MemoryRejected as e:
        raise ToolError(str(e)) from None
    dup = store.find_duplicate(text)
    if dup:
        raise ToolError(f"Already remembered (memory #{dup['id']}).")
    return Prepared("remember", f'Remember ({category}): "{text}"', [], preview=text, content=text)


def do_remember(ctx: ToolContext, category: str, content: str) -> dict:
    try:
        m = _store(ctx).add(category, content, source="agent")
    except MemoryRejected as e:
        raise ToolError(str(e)) from None
    return {"memory_id": m["id"], "category": m["category"], "content": m["content"]}


def prepare_forget(ctx: ToolContext, memory_id: int) -> Prepared:
    m = _store(ctx).get(memory_id)
    if m is None:
        raise ToolError(f"There is no memory #{memory_id}.")
    if not m["active"]:
        raise ToolError(f"Memory #{memory_id} is already forgotten.")
    return Prepared("forget", f'Forget memory #{memory_id} ({m["category"]}): "{m["content"]}"', [],
                    preview=m["content"])


def do_forget(ctx: ToolContext, memory_id: int) -> dict:
    try:
        m = _store(ctx).forget(memory_id)
    except MemoryRejected as e:
        raise ToolError(str(e)) from None
    return {"memory_id": m["id"], "forgotten": True}


def recall(ctx: ToolContext, query: str) -> dict:
    results = _store(ctx).search(query, limit=10)
    ctx.logger.log("tool_read", "recall", query=query, count=len(results))
    return {"query": query, "count": len(results),
            "memories": [{"id": m["id"], "category": m["category"], "content": m["content"],
                          "created_at": m["created_at"]} for m in results]}


TOOLS = [
    Tool("remember",
         "Propose saving a short note about the user (a preference, project, decision or fact) to long-term memory. "
         "Only when the user asks you to remember something or states a lasting preference. Never include "
         "passwords, tokens, account numbers, IDs or contact details. Needs the user's approval.",
         {"type": "object",
          "properties": {"category": {"type": "string", "enum": list(CATEGORIES)},
                         "content": {"type": "string", "minLength": MIN_CHARS, "maxLength": MAX_CHARS * 2}},
          "required": ["category", "content"], "additionalProperties": False},
         "write", do_remember, prepare_remember),
    Tool("forget", "Propose forgetting a saved memory by its id (shown in your memory notes). Needs approval.",
         {"type": "object", "properties": {"memory_id": {"type": "integer", "minimum": 1}},
          "required": ["memory_id"], "additionalProperties": False},
         "write", do_forget, prepare_forget),
    Tool("recall", "Search long-term memory by keyword. Returns matching saved notes.",
         {"type": "object", "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 200}},
          "required": ["query"], "additionalProperties": False},
         "read", recall),
]
