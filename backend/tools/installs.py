"""Package installs for the Project Builder (v1.4, R1.4.9). Internal tool: only the build agents can propose it.

- Always an exact name AND an exact version (name==version); ranges, 'latest', URLs, extras and flags are refused.
- Reaches the network, so the approval is always Safe mode (one approval each) and the card lists the exact package.
- pip installs go into the PROJECT's own virtualenv (never JARVIS's) and use wheels only (no setup.py code runs);
  npm installs use --save-exact --ignore-scripts (no postinstall scripts).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from ..security.sandbox import resolve_safe_path
from .registry import Prepared, Tool, ToolContext, ToolError
from .runner import run_capture, safe_env

PIP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
NPM_NAME = re.compile(r"^(@[a-z0-9][a-z0-9._-]{0,60}/)?[a-z0-9][a-z0-9._-]{0,80}$")
VERSION = re.compile(r"^\d{1,4}(\.\d{1,5}){0,3}([.-]?(a|b|rc|alpha|beta|dev|post)\.?\d{0,4})?$")
INSTALL_TIMEOUT = 300


def _validate(manager: str, name: str, version: str) -> tuple[str, str]:
    n, v = name.strip(), version.strip()
    if manager not in ("pip", "npm"):
        raise ToolError("manager must be 'pip' or 'npm'.")
    if not (PIP_NAME if manager == "pip" else NPM_NAME).match(n):
        raise ToolError(f"'{name}' is not a valid {manager} package name (no URLs, extras, paths or flags).")
    if not VERSION.match(v):
        raise ToolError(f"Version '{version}' must be an exact version like 1.4.2 (no ranges, 'latest' or wildcards). "
                        "Unpinned installs are not allowed.")
    return n, v


def _project_root(ctx: ToolContext, p: Path) -> Path:
    ws = ctx.workspace.resolve()
    try:
        first = p.relative_to(ws).parts[0]
    except (ValueError, IndexError):
        raise ToolError("Installs must happen inside a project folder.") from None
    return ws / first


def _dir(ctx: ToolContext, path: str) -> Path:
    p = resolve_safe_path(path, ctx.workspace)
    if not p.is_dir():
        raise ToolError(f"'{path}' is not a folder.")
    if p == ctx.workspace.resolve():
        raise ToolError("Installs must happen inside a project folder, not the workspace root.")
    return p


def prepare_install(ctx: ToolContext, path: str, manager: str, name: str, version: str) -> Prepared:
    n, v = _validate(manager, name, version)
    p = _dir(ctx, path)
    if manager == "npm" and not (p / "package.json").is_file():
        raise ToolError("npm installs need a package.json in that folder.")
    spec = f"{n}=={v}" if manager == "pip" else f"{n}@{v}"
    return Prepared("install", f"Install {manager} package {spec} (needs the network) in `{p}`", [str(p)],
                    preview=f"{manager} install {spec}\n" + ("into this project's own .venv, wheels only"
                                                             if manager == "pip" else "with --save-exact --ignore-scripts"))


def _run(argv: list[str], cwd: Path) -> tuple[int, str, bool]:  # a module-level hook so tests can replace it
    return run_capture(argv, cwd, INSTALL_TIMEOUT, safe_env())


def do_install(ctx: ToolContext, path: str, manager: str, name: str, version: str) -> dict:
    n, v = _validate(manager, name, version)
    p = _dir(ctx, path)
    if manager == "pip":
        root = _project_root(ctx, p)
        venv_py = root / ".venv" / "Scripts" / "python.exe"
        if not venv_py.is_file():
            code, out, _ = _run([sys.executable, "-m", "venv", str(root / ".venv")], root)
            if code != 0:
                raise ToolError("Could not create the project's virtual environment: " + out[-300:])
        argv = [str(venv_py), "-m", "pip", "install", "--only-binary=:all:", "--no-input", f"{n}=={v}"]
        cwd = root
    else:
        import shutil

        npm = shutil.which("npm")
        if not npm:
            raise ToolError("npm is not installed or not on PATH.")
        argv, cwd = [npm, "install", "--save-exact", "--ignore-scripts", "--no-audit", "--no-fund", f"{n}@{v}"], p
    code, out, timed_out = _run(argv, cwd)
    if code != 0:
        raise ToolError(f"{manager} install failed{' (timed out)' if timed_out else ''}: {out[-400:]}")
    return {"manager": manager, "package": n, "version": v}


TOOLS = [
    Tool("project_install",
         "Install ONE package at an exact version for a project build (internal). Needs a Safe-mode approval.",
         {"type": "object",
          "properties": {"path": {"type": "string", "minLength": 1}, "manager": {"type": "string", "enum": ["pip", "npm"]},
                         "name": {"type": "string", "minLength": 1, "maxLength": 100},
                         "version": {"type": "string", "minLength": 1, "maxLength": 40}},
          "required": ["path", "manager", "name", "version"], "additionalProperties": False},
         "write", do_install, prepare_install, internal=True),
]
