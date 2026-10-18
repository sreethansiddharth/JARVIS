from __future__ import annotations

from datetime import datetime

from .registry import Tool, ToolContext


def get_current_time(ctx: ToolContext) -> dict:
    now = datetime.now().astimezone()
    return {"iso": now.isoformat(timespec="seconds"), "weekday": now.strftime("%A"), "timezone": str(now.tzinfo)}


TOOLS = [
    Tool(
        name="get_current_time",
        description="Get the current local date and time.",
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
        risk="read",
        handler=get_current_time,
    )
]
