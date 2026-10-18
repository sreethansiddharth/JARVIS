"""create_project: scaffold a new project folder from a template (write tool, needs approval)."""
from __future__ import annotations

import re
import shutil
from datetime import date
from pathlib import Path

from ..security.sandbox import resolve_safe_path
from .registry import Prepared, Tool, ToolContext, ToolError

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"
TEMPLATE_NAMES = ("python-basic", "report", "web-basic")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_RESERVED = {"data", "memory", "logs", "node_modules", "con", "prn", "aux", "nul",
             *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def load_template(template: str) -> dict[str, str]:
    """relative posix path -> file text, for every file in the template (sorted, deterministic)."""
    root = TEMPLATES_DIR / template
    if template not in TEMPLATE_NAMES or not root.is_dir():
        raise ToolError(f"Unknown template '{template}'. Available: {', '.join(TEMPLATE_NAMES)}.")
    files: dict[str, str] = {}
    for f in sorted(p for p in root.rglob("*") if p.is_file()):
        files[f.relative_to(root).as_posix()] = f.read_text(encoding="utf-8")
    return files


def render(files: dict[str, str], name: str) -> dict[str, str]:
    subs = {"{{name}}": name, "{{date}}": date.today().isoformat()}
    out = {}
    for rel, text in files.items():
        for k, v in subs.items():
            text = text.replace(k, v)
        out[rel] = text
    return out


def _tree(name: str, rels: list[str]) -> str:
    lines, seen = [f"{name}/"], set()
    for rel in rels:
        parts = rel.split("/")
        for depth in range(1, len(parts)):
            d = "/".join(parts[:depth])
            if d not in seen:
                seen.add(d)
                lines.append("  " * depth + parts[depth - 1] + "/")
        lines.append("  " * len(parts) + parts[-1])
    return "\n".join(lines)


def _project_root(ctx: ToolContext, name: str) -> Path:
    n = name.strip()
    if not NAME_RE.match(n) or n.endswith(".") or n.lower() in _RESERVED or n.lower().startswith(".git"):
        raise ToolError("Project name must be 1-64 letters, digits, '.', '-' or '_' (starting with a letter or digit), "
                        "and not a reserved name.")
    root = resolve_safe_path(n, ctx.workspace)
    if root.parent != ctx.workspace.resolve():
        raise ToolError("A project folder must sit directly inside the workspace.")
    return root


def prepare_create_project(ctx: ToolContext, name: str, template: str) -> Prepared:
    root = _project_root(ctx, name)
    if root.exists():
        raise ToolError(f"'{root.name}' already exists in the workspace.")
    files = render(load_template(template), root.name)
    rels = sorted(files)
    folders = {"/".join(r.split("/")[:i]) for r in rels for i in range(1, len(r.split("/")))}
    paths = [str(root), *[str(root / rel) for rel in rels]]
    return Prepared(
        "create_project",
        f"Create project `{root.name}` from the `{template}` template: {len(rels)} files in "
        f"{len(folders) + 1} folders, at `{root}`",
        paths, preview=_tree(root.name, rels))


def do_create_project(ctx: ToolContext, name: str, template: str) -> dict:
    root = _project_root(ctx, name)
    if root.exists():
        raise ToolError(f"'{root.name}' already exists in the workspace.")
    files = render(load_template(template), root.name)
    try:
        root.mkdir(parents=False, exist_ok=False)
        for rel, text in files.items():
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode("utf-8"))
    except Exception as e:  # noqa: BLE001 - leave nothing half-built behind
        shutil.rmtree(root, ignore_errors=True)
        raise ToolError(f"Could not create the project ({type(e).__name__}); nothing was left behind.") from None
    return {"path": str(root), "template": template, "files": sorted(files)}


TOOLS = [
    Tool("create_project",
         "Propose creating a new project folder in the workspace from a template: python-basic (src/, tests/, "
         "README.md, .gitignore, requirements.txt), report (report.md, figures/) or web-basic (index.html, "
         "style.css, script.js). The approval card lists every file. Needs approval.",
         {"type": "object",
          "properties": {"name": {"type": "string", "minLength": 1, "maxLength": 64},
                         "template": {"type": "string", "enum": list(TEMPLATE_NAMES)}},
          "required": ["name", "template"], "additionalProperties": False},
         "write", do_create_project, prepare_create_project),
]
