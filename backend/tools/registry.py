"""Tool registry. The model can only call tools registered here; code decides what runs."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from jsonschema import Draft202012Validator

from ..security.sandbox import SandboxError

RISKS = ("read", "write", "dangerous")


class ToolError(Exception):
    """A user-presentable tool failure (e.g. binary file). Returned to the model, not raised to the client."""


@dataclass
class ToolContext:
    workspace: Path
    logger: Any  # ActivityLogger


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    risk: str
    handler: Callable[..., dict]
    _validator: Draft202012Validator = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if self.risk not in RISKS:
            raise ValueError(f"invalid risk {self.risk!r}")
        Draft202012Validator.check_schema(self.parameters)
        self._validator = Draft202012Validator(self.parameters)


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def execute(self, name: str, args: Any, ctx: ToolContext) -> dict:
        """Validate and run a tool. Always returns a dict with ok=True/False; never raises for tool-level problems."""
        tool = self._tools.get(name)
        if tool is None:
            return {"ok": False, "error": f"Unknown tool '{name}'. Available: {', '.join(self._tools)}."}
        if not isinstance(args, dict):
            return {"ok": False, "error": "Arguments must be a JSON object."}
        errors = sorted(tool._validator.iter_errors(args), key=lambda e: list(e.path))
        if errors:
            msg = "; ".join(f"{'.'.join(map(str, e.path)) or 'arguments'}: {e.message}" for e in errors[:5])
            return {"ok": False, "error": f"Invalid arguments: {msg}"}
        if tool.risk != "read":
            # Fail closed: write/dangerous tools need the approval gate (v0.3), which does not exist yet.
            return {"ok": False, "error": "This tool requires approval, which is not available."}
        try:
            result = tool.handler(ctx, **args)
        except SandboxError as e:
            ctx.logger.log("sandbox_refused", f"{name} refused: {e}", tool=name, path=str(args.get("path", "")))
            return {"ok": False, "error": f"Refused by sandbox: {e}"}
        except ToolError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:  # noqa: BLE001 - never leak a stack trace to the model or client
            ctx.logger.log("tool_error", f"{name} failed unexpectedly", tool=name, error=type(e).__name__)
            return {"ok": False, "error": f"{name} failed unexpectedly ({type(e).__name__})."}
        return {"ok": True, **result}


def build_default_registry(search_fn: Callable[[str, int], list[dict]] | None = None) -> ToolRegistry:
    from . import files, system, web

    reg = ToolRegistry()
    for t in (*files.TOOLS, *system.TOOLS, *web.make_tools(search_fn)):
        reg.register(t)
    return reg
