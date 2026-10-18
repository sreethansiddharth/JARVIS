"""Git actions for the Project Builder (v1.4, R1.4.12): one branch per version, merges into main, never a push.

Internal tools (hidden from the chat model). Both go through the normal approval gate:
  project_commit  Tier 2: create branch `version/<folder>` (or `integration/...`) and commit one folder's changes
  project_merge   Tier 3 / Safe mode: merge a branch into main, each merge approved on its own
"""
from __future__ import annotations

from pathlib import Path

from .git_tools import (BRANCH_RE, _check_message, _repo, _resolve_add_files, _status_entries, _to_abs, identity_config,
                        run_git)
from .registry import Prepared, Tool, ToolContext, ToolError


def _check_branch(branch: str, allow_main: bool = False) -> str:
    b = branch.strip()
    if not BRANCH_RE.match(b) or (b == "main" and not allow_main):
        raise ToolError("Branch names must look like version/<name> or integration/<name>.")
    return b


def _branch_exists(ctx: ToolContext, repo: Path, branch: str) -> bool:
    try:
        run_git(ctx.workspace, repo, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"])
        return True
    except ToolError:
        return False


def _changes(ctx: ToolContext, repo: Path, folder: str) -> list[tuple[str, str]]:
    specs = _resolve_add_files(ctx, repo, [folder])
    _, entries = _status_entries(ctx, repo, specs)
    return [(xy, f) for xy, f in entries]


def prepare_project_commit(ctx: ToolContext, path: str, branch: str, folder: str, message: str) -> Prepared:
    repo = _repo(ctx, path)
    b = _check_branch(branch)
    msg = _check_message(message)
    if _branch_exists(ctx, repo, b):
        raise ToolError(f"Branch '{b}' already exists.")
    changes = _changes(ctx, repo, folder)
    if not changes:
        raise ToolError(f"There is nothing to commit in '{folder}'.")
    label = {"?": "new", "M": "modified", "D": "deleted", "A": "added", "R": "renamed"}
    preview = "\n".join(f"{label.get(xy.strip()[:1] or xy[1], xy.strip() or xy):>9}  {f}" for xy, f in changes[:200])
    return Prepared(
        "git_commit", f'Create branch `{b}` and commit {len(changes)} file(s) from `{folder}`: "{msg}" (no push)',
        [str(repo), *[_to_abs(repo, f) for _, f in changes]], preview=preview, content=msg)


def do_project_commit(ctx: ToolContext, path: str, branch: str, folder: str, message: str) -> dict:
    repo = _repo(ctx, path)
    b = _check_branch(branch)
    msg = _check_message(message)
    if _branch_exists(ctx, repo, b):
        raise ToolError(f"Branch '{b}' already exists.")
    specs = _resolve_add_files(ctx, repo, [folder])
    run_git(ctx.workspace, repo, ["add", "--", *specs])
    run_git(ctx.workspace, repo, ["switch", "-c", b])  # the staged files come along
    run_git(ctx.workspace, repo, ["commit", "-m", msg, "--no-verify", "--cleanup=strip"],
            extra_config=identity_config(ctx.workspace, repo))
    short = run_git(ctx.workspace, repo, ["rev-parse", "--short", "HEAD"]).strip()
    return {"path": str(repo), "branch": b, "commit": short}


def prepare_project_merge(ctx: ToolContext, path: str, branch: str) -> Prepared:
    repo = _repo(ctx, path)
    b = _check_branch(branch)
    if not _branch_exists(ctx, repo, b):
        raise ToolError(f"Branch '{b}' does not exist.")
    if not _branch_exists(ctx, repo, "main"):
        raise ToolError("This repository has no 'main' branch.")
    _, dirty = _status_entries(ctx, repo)
    if any(not xy.startswith("??") for xy, _ in dirty):
        raise ToolError("There are uncommitted changes to tracked files; commit or discard them before merging.")
    names = run_git(ctx.workspace, repo, ["diff", "--name-status", "-z", "main", b]).split("\0")
    pairs = [(names[i], names[i + 1]) for i in range(0, len(names) - 1, 2) if names[i]]
    preview = "\n".join(f"{s:>3}  {f}" for s, f in pairs[:200]) or "(no file changes)"
    return Prepared("merge", f"Merge branch `{b}` into `main` in `{repo}` (no push)", [str(repo)], preview=preview)


def do_project_merge(ctx: ToolContext, path: str, branch: str) -> dict:
    repo = _repo(ctx, path)
    b = _check_branch(branch)
    current = run_git(ctx.workspace, repo, ["branch", "--show-current"]).strip()
    if current != "main":
        run_git(ctx.workspace, repo, ["switch", "main"])
    try:
        run_git(ctx.workspace, repo, ["merge", "--no-ff", "-m", f"Merge {b}", b],
                extra_config=identity_config(ctx.workspace, repo))
    except ToolError as e:
        try:
            run_git(ctx.workspace, repo, ["merge", "--abort"])
        except ToolError:
            pass
        raise ToolError(f"Merge of '{b}' failed and was undone: {e}") from None
    short = run_git(ctx.workspace, repo, ["rev-parse", "--short", "HEAD"]).strip()
    return {"path": str(repo), "merged": b, "into": "main", "commit": short}


_PATH = {"type": "string", "minLength": 1}
TOOLS = [
    Tool("project_commit",
         "Create a version branch and commit one folder's changes (internal, Project Builder). Needs approval.",
         {"type": "object",
          "properties": {"path": _PATH, "branch": {"type": "string", "maxLength": 60}, "folder": _PATH,
                         "message": {"type": "string", "minLength": 5, "maxLength": 200}},
          "required": ["path", "branch", "folder", "message"], "additionalProperties": False},
         "write", do_project_commit, prepare_project_commit, internal=True),
    Tool("project_merge", "Merge a version branch into main (internal, Project Builder). Safe-mode approval each.",
         {"type": "object", "properties": {"path": _PATH, "branch": {"type": "string", "maxLength": 60}},
          "required": ["path", "branch"], "additionalProperties": False},
         "write", do_project_merge, prepare_project_merge, internal=True),
]
