"""Write tools (v0.3). Each tool has:
  prepare_*  - no side effects; validates, checks preconditions, builds the human-readable summary/preview
  do_*       - executes; only ever called from ToolRegistry.run_approved, after the user approved.
"""
from __future__ import annotations

import difflib
import os
import shutil
from pathlib import Path

from ..security.sandbox import resolve_safe_path
from .files import BINARY_EXTENSIONS
from .registry import Prepared, Tool, ToolContext, ToolError

MAX_WRITE_CHARS = 200_000
PREVIEW_LINES = 40
DIFF_LINES = 80
_BAD_NAME_CHARS = set('/\\:*?"<>|\x00')


def _line_count(text: str) -> int:
    return len(text.splitlines()) if text else 0


def _preview(text: str, n: int = PREVIEW_LINES) -> str:
    lines = text.splitlines()
    out = "\n".join(lines[:n])
    return out + (f"\n... ({len(lines) - n} more lines)" if len(lines) > n else "")


def _root(ctx: ToolContext) -> Path:
    return ctx.workspace.resolve()


def _not_git_internals(ctx: ToolContext, p: Path) -> None:
    """Hooks and config inside .git can make git run programs, so file tools never create or change them."""
    try:
        parts = p.relative_to(_root(ctx)).parts
    except ValueError:
        return
    if any(part.lower() == ".git" for part in parts):
        raise ToolError("Files inside .git directories cannot be created, changed or moved by JARVIS.")


# ---- create_folder ----
def prepare_create_folder(ctx: ToolContext, path: str) -> Prepared:
    p = resolve_safe_path(path, ctx.workspace)
    _not_git_internals(ctx, p)
    if p == _root(ctx):
        raise ToolError("The workspace root already exists.")
    if p.exists():
        raise ToolError(f"'{path}' already exists.")
    return Prepared("create_folder", f"Create folder `{p}`", [str(p)])


def do_create_folder(ctx: ToolContext, path: str) -> dict:
    p = resolve_safe_path(path, ctx.workspace)
    p.mkdir(parents=True, exist_ok=False)
    return {"path": str(p), "created": True}


# ---- write_file ----
def prepare_write_file(ctx: ToolContext, path: str, content: str, overwrite: bool = False) -> Prepared:
    p = resolve_safe_path(path, ctx.workspace)
    _not_git_internals(ctx, p)
    if p == _root(ctx) or p.is_dir():
        raise ToolError(f"'{path}' is a folder, not a file.")
    if p.suffix.lower() in BINARY_EXTENSIONS:
        raise ToolError(f"Refusing to write '{p.suffix}' files; only text files can be written.")
    if len(content) > MAX_WRITE_CHARS:
        raise ToolError(f"Content is too large ({len(content)} characters; limit {MAX_WRITE_CHARS}).")
    exists = p.exists()
    if exists and not overwrite:
        raise ToolError(f"'{path}' already exists. Set overwrite=true to replace it (this needs approval).")
    if exists:
        try:
            old = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            raise ToolError(f"Existing '{p.name}' is not readable text; will not overwrite it.") from None
        diff = list(difflib.unified_diff(old.splitlines(), content.splitlines(), "current", "proposed", lineterm=""))
        shown = "\n".join(diff[:DIFF_LINES])
        if len(diff) > DIFF_LINES:
            shown += f"\n... ({len(diff) - DIFF_LINES} more diff lines)"
        return Prepared("modify_file", f"OVERWRITE existing file `{p}` ({_line_count(content)} lines)",
                        [str(p)], preview=shown or "(no changes)", content=content)
    note = "" if p.parent.exists() else " (creating missing folders)"
    return Prepared("create_file", f"Create file `{p}` ({_line_count(content)} lines){note}",
                    [str(p)], preview=_preview(content), content=content)


def do_write_file(ctx: ToolContext, path: str, content: str, overwrite: bool = False) -> dict:
    p = resolve_safe_path(path, ctx.workspace)
    if p.exists() and not overwrite:
        raise ToolError(f"'{path}' already exists and overwrite was not approved.")
    p.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8")
    p.write_bytes(data)
    return {"path": str(p), "bytes_written": len(data)}


# ---- move_path ----
def prepare_move_path(ctx: ToolContext, source: str, destination: str) -> Prepared:
    src = resolve_safe_path(source, ctx.workspace)
    dst = resolve_safe_path(destination, ctx.workspace)
    _not_git_internals(ctx, src)
    _not_git_internals(ctx, dst)
    if src == _root(ctx):
        raise ToolError("Cannot move the workspace root.")
    if not src.exists():
        raise ToolError(f"'{source}' does not exist.")
    if dst.exists():
        raise ToolError(f"Destination '{destination}' already exists.")
    if dst == src or src in dst.parents:
        raise ToolError("Cannot move a folder into itself.")
    return Prepared("move", f"Move `{src}` to `{dst}`", [str(src), str(dst)])


def do_move_path(ctx: ToolContext, source: str, destination: str) -> dict:
    src = resolve_safe_path(source, ctx.workspace)
    dst = resolve_safe_path(destination, ctx.workspace)
    if dst.exists():
        raise ToolError(f"Destination '{destination}' already exists.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return {"from": str(src), "to": str(dst)}


# ---- rename_path ----
def _rename_target(ctx: ToolContext, path: str, new_name: str) -> tuple[Path, Path]:
    p = resolve_safe_path(path, ctx.workspace)
    name = new_name.strip()
    if not name or name in (".", "..") or len(name) > 255 or any(c in _BAD_NAME_CHARS for c in name):
        raise ToolError("new_name must be a plain file or folder name (no slashes or special characters).")
    return p, resolve_safe_path(str(p.parent / name), ctx.workspace)


def prepare_rename_path(ctx: ToolContext, path: str, new_name: str) -> Prepared:
    p, dst = _rename_target(ctx, path, new_name)
    _not_git_internals(ctx, p)
    _not_git_internals(ctx, dst)
    if p == _root(ctx):
        raise ToolError("Cannot rename the workspace root.")
    if not p.exists():
        raise ToolError(f"'{path}' does not exist.")
    if dst.exists():
        raise ToolError(f"'{dst.name}' already exists in that folder.")
    return Prepared("rename", f"Rename `{p}` to `{dst.name}`", [str(p), str(dst)])


def do_rename_path(ctx: ToolContext, path: str, new_name: str) -> dict:
    p, dst = _rename_target(ctx, path, new_name)
    if dst.exists():
        raise ToolError(f"'{dst.name}' already exists in that folder.")
    p.rename(dst)
    return {"from": str(p), "to": str(dst)}


# ---- delete_path (dangerous) ----
def _count_files(p: Path, cap: int = 10_000) -> int:
    n = 0
    for _r, _d, files in os.walk(p):
        n += len(files)
        if n >= cap:
            return cap
    return n


def prepare_delete_path(ctx: ToolContext, path: str) -> Prepared:
    p = resolve_safe_path(path, ctx.workspace)
    if p == _root(ctx):
        raise ToolError("Cannot delete the workspace root.")
    if not p.exists():
        raise ToolError(f"'{path}' does not exist.")
    if p.is_dir():
        n = _count_files(p)
        what = f"DELETE folder `{p}` and everything inside it ({n}{'+' if n >= 10_000 else ''} files)"
    else:
        what = f"DELETE file `{p}` ({p.stat().st_size} bytes)"
    return Prepared("delete", what + ". This cannot be undone.", [str(p)], confirm_name=p.name)


def do_delete_path(ctx: ToolContext, path: str) -> dict:
    p = resolve_safe_path(path, ctx.workspace)
    if p == _root(ctx):
        raise ToolError("Cannot delete the workspace root.")
    if p.is_dir():
        shutil.rmtree(p)
    else:
        p.unlink()
    return {"deleted": str(p)}


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


_PATH = {"type": "string", "minLength": 1}

WRITE_TOOLS = [
    Tool("create_folder", "Propose creating a folder inside the workspace. Nothing happens until the user approves.",
         _schema({"path": _PATH}, ["path"]), "write", do_create_folder, prepare_create_folder),
    Tool("write_file",
         "Propose creating a text file (or replacing one with overwrite=true). Nothing happens until the user approves.",
         _schema({"path": _PATH, "content": {"type": "string"}, "overwrite": {"type": "boolean", "default": False}},
                 ["path", "content"]),
         "write", do_write_file, prepare_write_file),
    Tool("move_path", "Propose moving a file or folder inside the workspace. Needs approval.",
         _schema({"source": _PATH, "destination": _PATH}, ["source", "destination"]),
         "write", do_move_path, prepare_move_path),
    Tool("rename_path", "Propose renaming a file or folder (new_name is a name, not a path). Needs approval.",
         _schema({"path": _PATH, "new_name": _PATH}, ["path", "new_name"]),
         "write", do_rename_path, prepare_rename_path),
    Tool("delete_path",
         "Propose deleting a file or folder. Dangerous: the user must type the exact name to approve.",
         _schema({"path": _PATH}, ["path"]), "dangerous", do_delete_path, prepare_delete_path),
]
