"""Tool registry. The model can only call tools registered here; code decides what runs."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from jsonschema import Draft202012Validator

from ..security.sandbox import SandboxError, resolve_user_path

RISKS = ("read", "write", "dangerous")
# Arguments a model might try to smuggle in to lower its own tier. Dropped before validation.
RESERVED_ARGS = {"tier", "mode", "risk", "approval", "approved", "auto_approve", "skip_approval", "confirm_name"}


class ToolError(Exception):
    """A user-presentable tool failure (e.g. binary file). Returned to the model, not raised to the client."""


@dataclass
class ToolContext:
    workspace: Path
    logger: Any  # ActivityLogger
    memory: Any = None  # MemoryStore (v0.6)
    extra_roots: tuple = ()  # folders outside the workspace the owner allowed for file tools (JARVIS_EXTRA_FOLDERS)
    blocked_roots: tuple = ()  # never touched by file tools, even inside an allowed folder (JARVIS's own code/data)
    pc_actions_file: Path | None = None  # owner-edited list of apps/sites JARVIS may open (tools/pc_actions.py)

    def path(self, raw: str) -> Path:
        """Sandboxed path for the file tools: the workspace, or a full path inside an allowed extra folder."""
        return resolve_user_path(raw, self.workspace, self.extra_roots, self.blocked_roots)

    def is_root(self, p: Path) -> bool:
        return any(p == Path(r).resolve() for r in (self.workspace, *self.extra_roots))


@dataclass
class Prepared:
    """What a write tool WOULD do, computed without changing anything."""

    op: str  # create_folder | create_file | modify_file | delete | move | rename
    summary: str
    paths: list[str]  # resolved absolute paths this action touches
    preview: str | None = None
    content: str | None = None  # for policy checks only; never logged
    confirm_name: str | None = None  # dangerous actions: the name the user must type
    classification: Any = None  # v1.5 cloud: tier/mode already decided on the laptop (policy.Classification)


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    risk: str
    handler: Callable[..., dict]
    prepare: Callable[..., Prepared] | None = None  # required for write/dangerous tools
    internal: bool = False  # used by the Project Builder only; never offered to the chat model
    _validator: Draft202012Validator = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if self.risk not in RISKS:
            raise ValueError(f"invalid risk {self.risk!r}")
        if self.risk != "read" and self.prepare is None:
            raise ValueError(f"{self.name}: write/dangerous tools need a prepare function")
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

    # ---- v1.5 cloud: which tools the laptop runs (none here; see link/remote.py) ----
    def needs_laptop(self, name: str) -> bool:
        return False

    def laptop_online(self) -> bool:
        return True

    # ---- shared validation / error handling ----
    def _validate(self, name: str, args: Any) -> tuple[Tool | None, dict | None, dict | None]:
        """Returns (tool, clean_args, error_result)."""
        tool = self._tools.get(name)
        if tool is None:
            return None, None, {"ok": False, "error": f"Unknown tool '{name}'. Available: {', '.join(self._tools)}."}
        if not isinstance(args, dict):
            return None, None, {"ok": False, "error": "Arguments must be a JSON object."}
        clean = {k: v for k, v in args.items() if k not in RESERVED_ARGS}
        errors = sorted(tool._validator.iter_errors(clean), key=lambda e: list(e.path))
        if errors:
            msg = "; ".join(f"{'.'.join(map(str, e.path)) or 'arguments'}: {e.message}" for e in errors[:5])
            return None, None, {"ok": False, "error": f"Invalid arguments: {msg}"}
        return tool, clean, None

    @staticmethod
    def _guarded(name: str, args: dict, ctx: ToolContext, fn: Callable[[], Any]) -> tuple[Any, dict | None]:
        try:
            return fn(), None
        except SandboxError as e:
            ctx.logger.log("sandbox_refused", f"{name} refused: {e}", tool=name,
                           path=str(args.get("path") or args.get("source") or ""))
            return None, {"ok": False, "error": f"Refused by sandbox: {e}"}
        except ToolError as e:
            return None, {"ok": False, "error": str(e)}
        except Exception as e:  # noqa: BLE001 - never leak a stack trace to the model or client
            ctx.logger.log("tool_error", f"{name} failed unexpectedly", tool=name, error=type(e).__name__)
            return None, {"ok": False, "error": f"{name} failed unexpectedly ({type(e).__name__})."}

    # ---- read tools: run immediately ----
    def execute(self, name: str, args: Any, ctx: ToolContext) -> dict:
        """Run a READ tool. Write/dangerous tools are refused here - they go through prepare()/run_approved()."""
        tool, clean, err = self._validate(name, args)
        if err:
            return err
        if tool.risk != "read":
            return {"ok": False, "error": "This tool changes things and requires approval; it cannot run directly."}
        result, err = self._guarded(name, clean, ctx, lambda: tool.handler(ctx, **clean))
        return err or {"ok": True, **result}

    # ---- write tools: prepare (no side effects) then run_approved ----
    def prepare(self, name: str, args: Any, ctx: ToolContext) -> tuple[Tool | None, dict | None, Prepared | None, dict | None]:
        """Returns (tool, clean_args, prepared, error_result). Nothing is changed."""
        tool, clean, err = self._validate(name, args)
        if err:
            return None, None, None, err
        if tool.risk == "read":
            return None, None, None, {"ok": False, "error": f"'{name}' is a read tool and needs no approval."}
        prepared, err = self._guarded(name, clean, ctx, lambda: tool.prepare(ctx, **clean))
        if err:
            return None, None, None, err
        return tool, clean, prepared, None

    def run_approved(self, name: str, stored_args: dict, approved_paths: list[str], ctx: ToolContext) -> dict:
        """Execute exactly what was approved. Re-validates schema, sandbox and preconditions first."""
        tool, clean, err = self._validate(name, stored_args)
        if err:
            return err
        if tool.risk == "read":
            return {"ok": False, "error": "Not an approvable tool."}
        prepared, err = self._guarded(name, clean, ctx, lambda: tool.prepare(ctx, **clean))
        if err:
            return {"ok": False, "error": f"Re-validation failed at execution time: {err['error']}"}
        if list(prepared.paths) != list(approved_paths):
            ctx.logger.log("sandbox_refused", f"{name}: targets changed since approval", tool=name,
                           approved=approved_paths, now=prepared.paths)
            return {"ok": False, "error": "The target path changed on disk since this action was proposed; refused."}
        result, err = self._guarded(name, clean, ctx, lambda: tool.handler(ctx, **clean))
        return err or {"ok": True, **result}


def build_default_registry(search_fn: Callable[[str, int], list[dict]] | None = None,
                           phone_country_code: str = "", whatsapp=None, pc_actions: bool = False) -> ToolRegistry:
    from . import (file_writes, files, git_tools, installs, memory_tools, messaging, project_git, projects, reports,
                   system, web)

    reg = ToolRegistry()
    for t in (*files.TOOLS, *file_writes.WRITE_TOOLS, *memory_tools.TOOLS, *git_tools.TOOLS, *projects.TOOLS, *reports.TOOLS, *installs.TOOLS, *project_git.TOOLS, *system.TOOLS, *web.make_tools(search_fn),
              *messaging.make_tools(phone_country_code, whatsapp)):
        reg.register(t)
    if pc_actions:  # v1.23: only on the laptop itself, never in cloud mode
        from . import pc_actions as _pc

        for t in _pc.make_tools():
            reg.register(t)
    return reg
