"""Workspace sandbox. Every file path from any caller must pass through resolve_safe_path."""
from __future__ import annotations

import os
from pathlib import Path


class SandboxError(Exception):
    """Raised when a path is not allowed. Callers must treat this as a refusal."""


def _workspace_root(root: Path | str | None) -> Path:
    if root is None:
        from ..core.config import get_settings  # lazy: keeps this module testable without .env

        root = get_settings().jarvis_workspace
    return Path(root).resolve()


def resolve_safe_path(path: str | os.PathLike, root: Path | str | None = None) -> Path:
    """Return the absolute, symlink-resolved path, or raise SandboxError.

    Relative paths are interpreted relative to the workspace. Rejected: empty paths, NUL bytes,
    any '..' component, UNC/device paths, drive-relative paths, and anything that resolves
    (after following symlinks) outside the workspace.
    """
    ws = _workspace_root(root)
    raw = os.fspath(path)
    if not raw.strip():
        raise SandboxError("Empty path is not allowed.")
    if "\x00" in raw:
        raise SandboxError("Path contains a NUL byte.")
    if raw.startswith(("\\\\", "//")):
        raise SandboxError("UNC and device paths are not allowed.")
    if ".." in raw.replace("\\", "/").split("/"):
        raise SandboxError("Path traversal ('..') is not allowed.")

    candidate = Path(raw)
    if not candidate.is_absolute():
        if candidate.drive or candidate.root:
            raise SandboxError("Drive-relative or rooted-relative paths are not allowed.")
        candidate = ws / candidate
    try:
        resolved = candidate.resolve(strict=False)  # follows symlinks for existing components
    except (OSError, RuntimeError) as e:
        raise SandboxError(f"Path could not be resolved: {e}") from None

    if not resolved.is_relative_to(ws):
        raise SandboxError("Path is outside the workspace.")
    return resolved


def resolve_user_path(path: str | os.PathLike, workspace: Path | str, extra_roots=(), blocked=()) -> Path:
    """Like resolve_safe_path, but a full path (or ~/...) may also point inside one of `extra_roots` (folders the
    owner allowed, e.g. Downloads). Relative paths still mean the workspace. Anything inside `blocked` (JARVIS's
    own code and data) is refused even when an allowed folder contains it."""
    raw = os.fspath(path)
    if raw.startswith(("~/", "~\\")):
        raw = str(Path.home() / raw[2:])
    candidate = Path(raw)
    resolved = None
    if candidate.is_absolute():
        for root in (workspace, *extra_roots):
            try:
                resolved = resolve_safe_path(raw, root)
                break
            except SandboxError:
                continue
        if resolved is None:
            allowed = ", ".join(str(Path(r).resolve()) for r in (workspace, *extra_roots))
            raise SandboxError(f"Path is outside the folders JARVIS may use ({allowed}).")
    else:
        resolved = resolve_safe_path(raw, workspace)
    for b in blocked:
        b = Path(b).resolve()
        if resolved == b or b in resolved.parents:
            raise SandboxError("That is JARVIS's own code or data folder, which JARVIS never changes or reads.")
    return resolved
