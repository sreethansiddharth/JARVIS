"""draft_report: write a Markdown report file (write tool, needs approval; the approval shows a preview)."""
from __future__ import annotations

from ..security.sandbox import resolve_safe_path
from .file_writes import MAX_WRITE_CHARS, do_write_file, prepare_write_file
from .registry import Prepared, Tool, ToolContext, ToolError

MAX_SECTIONS = 30
MAX_BODY_CHARS = 20_000


def build_markdown(title: str, sections: list[dict]) -> str:
    t = " ".join(title.split())
    if not t:
        raise ToolError("A report needs a title.")
    parts = [f"# {t}", ""]
    for s in sections:
        heading = " ".join(str(s.get("heading", "")).split())
        if not heading:
            raise ToolError("Every section needs a heading.")
        parts += [f"## {heading}", "", str(s.get("body", "")).strip(), ""]
    text = "\n".join(parts).rstrip() + "\n"
    if len(text) > MAX_WRITE_CHARS:
        raise ToolError(f"The report is too large ({len(text)} characters; limit {MAX_WRITE_CHARS}).")
    return text


def prepare_draft_report(ctx: ToolContext, path: str, title: str, sections: list[dict]) -> Prepared:
    p = resolve_safe_path(path, ctx.workspace)
    if p.suffix.lower() != ".md":
        raise ToolError("Reports are Markdown: the file name must end in .md.")
    if p.exists():
        raise ToolError(f"'{path}' already exists. Pick a new file name (a draft never overwrites).")
    content = build_markdown(title, sections)
    base = prepare_write_file(ctx, path, content, overwrite=False)  # reuses all write_file checks and the preview
    n_lines = len(content.splitlines())
    return Prepared(base.op, f"Draft report `{p}` - \"{' '.join(title.split())}\" ({len(sections)} sections, {n_lines} lines)",
                    base.paths, preview=base.preview, content=content)


def do_draft_report(ctx: ToolContext, path: str, title: str, sections: list[dict]) -> dict:
    out = do_write_file(ctx, path, build_markdown(title, sections), overwrite=False)
    return {**out, "title": title, "sections": len(sections)}


TOOLS = [
    Tool("draft_report",
         "Propose writing a Markdown report file (title plus sections with heading and body). The file must end in "
         ".md and must not exist yet. Put it inside a project folder. Needs approval; the card previews the text.",
         {"type": "object",
          "properties": {
              "path": {"type": "string", "minLength": 1},
              "title": {"type": "string", "minLength": 1, "maxLength": 200},
              "sections": {"type": "array", "minItems": 1, "maxItems": MAX_SECTIONS, "items": {
                  "type": "object",
                  "properties": {"heading": {"type": "string", "minLength": 1, "maxLength": 200},
                                 "body": {"type": "string", "maxLength": MAX_BODY_CHARS}},
                  "required": ["heading", "body"], "additionalProperties": False}}},
          "required": ["path", "title", "sections"], "additionalProperties": False},
         "write", do_draft_report, prepare_draft_report),
]
