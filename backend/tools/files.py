"""Read-only file tools (v0.2). Every path goes through the sandbox."""
from __future__ import annotations

from ..security.sandbox import resolve_safe_path
from .registry import Tool, ToolContext, ToolError

HARD_MAX_BYTES = 200_000
BINARY_EXTENSIONS = {
    ".exe", ".dll", ".so", ".dylib", ".bin", ".msi", ".iso", ".img", ".zip", ".7z", ".rar", ".tar", ".gz",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".pdf", ".docx", ".xlsx", ".pptx", ".mp3",
    ".mp4", ".wav", ".avi", ".mov", ".db", ".sqlite", ".pyc", ".class", ".jar", ".woff", ".woff2", ".ttf",
}


def list_directory(ctx: ToolContext, path: str = ".") -> dict:
    p = resolve_safe_path(path, ctx.workspace)
    if not p.exists():
        raise ToolError(f"'{path}' does not exist.")
    if not p.is_dir():
        raise ToolError(f"'{path}' is not a directory.")
    entries = []
    for child in sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
        try:
            size = child.stat().st_size if child.is_file() else None
        except OSError:
            size = None
        entries.append({"name": child.name, "type": "directory" if child.is_dir() else "file", "size": size})
    ctx.logger.log("tool_read", "list_directory", path=str(p), count=len(entries))
    return {"path": str(p), "entries": entries[:500], "truncated": len(entries) > 500}


def read_file(ctx: ToolContext, path: str, max_bytes: int = 20000) -> dict:
    p = resolve_safe_path(path, ctx.workspace)
    if not p.exists():
        raise ToolError(f"'{path}' does not exist.")
    if not p.is_file():
        raise ToolError(f"'{path}' is not a file.")
    if p.suffix.lower() in BINARY_EXTENSIONS:
        raise ToolError(f"'{p.name}' looks like a binary file ({p.suffix}); I can only read text files.")
    limit = min(max_bytes, HARD_MAX_BYTES)
    size = p.stat().st_size
    with p.open("rb") as f:
        data = f.read(limit)
    if b"\x00" in data:
        raise ToolError(f"'{p.name}' appears to be a binary file; I can only read text files.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        if e.start >= len(data) - 4 and size > limit:  # cut a multibyte char in half
            text = data[: e.start].decode("utf-8", errors="replace")
        else:
            raise ToolError(f"'{p.name}' is not valid UTF-8 text; I can only read text files.") from None
    ctx.logger.log("tool_read", "read_file", path=str(p), size=size, returned_bytes=len(data))
    return {"path": str(p), "content": text, "size": size, "truncated": size > limit}


TOOLS = [
    Tool(
        name="list_directory",
        description="List files and folders inside the workspace. Path is relative to the workspace root.",
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Directory path; '.' for the workspace root."}},
            "additionalProperties": False,
        },
        risk="read",
        handler=list_directory,
    ),
    Tool(
        name="read_file",
        description="Read a text file inside the workspace. Binary files are rejected.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "max_bytes": {"type": "integer", "minimum": 1, "maximum": HARD_MAX_BYTES, "default": 20000},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        risk="read",
        handler=read_file,
    ),
]
