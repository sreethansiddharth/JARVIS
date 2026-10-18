"""Git tools (v0.7): status (read), init / add / commit (write, via the approval gate). There is NO push.

Safety design
- Fixed command wrapper: `subprocess.run([git, ...], shell=False)`; only an allow-list of sub-commands.
- Runs only inside the workspace, and only in a directory that is itself a repository root (a `.git` directly in it).
- Repo-controlled code is neutralised on every call: hooks are redirected to an empty directory, fsmonitor and
  pagers/editors/GPG are disabled, pathspec magic is off, and discovery cannot climb above the workspace.
- Paths that would be staged/committed are enumerated up-front and shown for approval; they are what policy checks.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..security.sandbox import SandboxError, resolve_safe_path
from .registry import Prepared, Tool, ToolContext, ToolError

ALLOWED_SUBCOMMANDS = {"status", "init", "add", "commit", "diff", "rev-parse", "config", "switch", "merge", "branch"}
# Branch names the Project Builder may create or switch to. Nothing else is ever passed to switch/merge.
BRANCH_RE = re.compile(r"^(main|(version|integration)/[a-z0-9][a-z0-9-]{0,40})$")
TIMEOUT_SECONDS = 30
MAX_OUTPUT_CHARS = 200_000
MAX_FILES = 500
MIN_MESSAGE, MAX_MESSAGE = 5, 200
# Environment variables that may be inherited. Everything else starting with GIT_ is dropped.
_KEEP_GIT_ENV = {"GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"}
_DEFAULT_IDENTITY = ["-c", "user.name=JARVIS", "-c", "user.email=jarvis@localhost"]

# An empty directory: pointing core.hooksPath here means no hook can ever run.
_NO_HOOKS_DIR = tempfile.mkdtemp(prefix="jarvis-nohooks-")


def _git_exe() -> str:
    exe = shutil.which("git")
    if not exe:
        raise ToolError("git is not installed or not on PATH.")
    return exe


def _base_config() -> list[str]:
    return [
        "--literal-pathspecs",
        "-c", f"core.hooksPath={_NO_HOOKS_DIR}",
        "-c", "core.fsmonitor=false",
        "-c", "core.pager=cat",
        "-c", "core.editor=true",
        "-c", "commit.gpgsign=false",
        "-c", "core.quotepath=false",
    ]


def _git_env(workspace: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_") or k.upper() in _KEEP_GIT_ENV}
    env.update({
        "GIT_CEILING_DIRECTORIES": str(Path(workspace).resolve().parent),  # never discover a repo above the workspace
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_PAGER": "cat",
        "GIT_EDITOR": "true",
        "GIT_OPTIONAL_LOCKS": "0",
        "LC_ALL": "C",
    })
    return env


def run_git(workspace: Path, repo: Path, args: list[str], extra_config: list[str] | None = None) -> str:
    """The ONLY place git is executed. Returns stdout; raises ToolError on failure."""
    if not args or args[0] not in ALLOWED_SUBCOMMANDS:
        raise ToolError(f"git {args[0] if args else ''} is not an allowed command.")
    if args[0] == "config" and args[1:2] != ["--get"]:
        raise ToolError("Only reading git config is allowed.")
    _check_arg_shape(args)
    ws = Path(workspace).resolve()
    cwd = Path(repo).resolve()
    if not (cwd == ws or ws in cwd.parents):  # defence in depth: callers already ran the sandbox
        raise SandboxError("Git can only run inside the workspace.")
    cmd = [_git_exe(), *_base_config(), *(extra_config or []), *args]
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argument list, shell=False, allow-listed sub-command
            cmd, cwd=str(cwd), env=_git_env(ws), capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=TIMEOUT_SECONDS, shell=False, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise ToolError(f"git {args[0]} timed out after {TIMEOUT_SECONDS}s.") from None
    except OSError as e:
        raise ToolError(f"Could not run git ({type(e).__name__}).") from None
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise ToolError(f"git {args[0]} failed: {detail[-1][:300] if detail else 'unknown error'}")
    return proc.stdout[:MAX_OUTPUT_CHARS]


def _check_arg_shape(args: list[str]) -> None:
    """switch / merge / branch are only allowed in these exact shapes (no other flags, no free-form refs)."""
    sub, rest = args[0], args[1:]
    if sub == "switch":
        ok = (len(rest) == 2 and rest[0] == "-c" and BRANCH_RE.match(rest[1])) or (len(rest) == 1 and BRANCH_RE.match(rest[0]))
    elif sub == "merge":
        ok = rest == ["--abort"] or (
            len(rest) == 4 and rest[0] == "--no-ff" and rest[1] == "-m" and BRANCH_RE.match(rest[3])
            and 0 < len(rest[2]) <= 200 and "\n" not in rest[2] and "\x00" not in rest[2])
    elif sub == "branch":
        ok = rest in (["--list"], ["--show-current"])
    else:
        return
    if not ok:
        raise ToolError(f"git {sub} was called with arguments that are not allowed.")


def identity_config(ctx_workspace: Path, repo: Path) -> list[str]:
    """Extra `-c user.*` options when no git identity is configured (commits and merges need one)."""
    extra: list[str] = []
    for key in ("user.name", "user.email"):
        try:
            if not run_git(ctx_workspace, repo, ["config", "--get", key]).strip():
                extra = _DEFAULT_IDENTITY
        except ToolError:
            extra = _DEFAULT_IDENTITY
    return extra


# ---------------- helpers ----------------
def _project_dir(ctx: ToolContext, path: str) -> Path:
    p = resolve_safe_path(path, ctx.workspace)
    ws = ctx.workspace.resolve()
    if p == ws:
        raise ToolError("Choose a project folder inside the workspace, not the workspace root.")
    if not p.exists():
        raise ToolError(f"'{path}' does not exist.")
    if not p.is_dir():
        raise ToolError(f"'{path}' is not a folder.")
    return p


def _repo(ctx: ToolContext, path: str) -> Path:
    p = _project_dir(ctx, path)
    if not (p / ".git").exists():
        raise ToolError(f"'{path}' is not a git repository yet. Propose git_init first.")
    return p


def _inside(repo: Path, p: Path) -> bool:
    return p == repo or repo in p.parents


def _status_entries(ctx: ToolContext, repo: Path, pathspecs: list[str] | None = None) -> tuple[str, list[tuple[str, str]]]:
    """(branch, [(XY, path)]) from `git status --porcelain=v1 -z -b`."""
    args = ["status", "--porcelain=v1", "-z", "-b", "--untracked-files=all"]
    if pathspecs:
        args += ["--", *pathspecs]
    out = run_git(ctx.workspace, repo, args)
    toks = out.split("\0")
    branch, entries, i = "", [], 0
    while i < len(toks):
        t = toks[i]
        i += 1
        if not t:
            continue
        if t.startswith("## "):
            m = re.match(r"## (?:No commits yet on |Initial commit on )?(.+?)(?:\.\.\.|$)", t)
            branch = m.group(1).strip() if m else t[3:]
            continue
        xy, path = t[:2], t[3:]
        if xy[0] in "RC":
            i += 1  # the next token is the original name
        entries.append((xy, path))
    return branch, entries


def _to_abs(repo: Path, rel: str) -> str:
    return str((repo / rel).resolve())


# ---------------- tools ----------------
def git_status(ctx: ToolContext, path: str) -> dict:
    p = _project_dir(ctx, path)
    if not (p / ".git").exists():
        return {"path": str(p), "is_repo": False, "message": "Not a git repository yet (git_init would create one)."}
    branch, entries = _status_entries(ctx, p)
    files = [{"status": xy.strip() or xy, "path": f} for xy, f in entries[:200]]
    ctx.logger.log("tool_read", "git_status", path=str(p), changes=len(entries))
    return {"path": str(p), "is_repo": True, "branch": branch, "clean": not entries, "changes": len(entries),
            "files": files, "truncated": len(entries) > 200}


def prepare_git_init(ctx: ToolContext, path: str) -> Prepared:
    p = _project_dir(ctx, path)
    if (p / ".git").exists():
        raise ToolError(f"'{path}' is already a git repository.")
    _git_exe()
    return Prepared("git_init", f"Initialise a new git repository (branch 'main') in `{p}`", [str(p)])


def do_git_init(ctx: ToolContext, path: str) -> dict:
    p = _project_dir(ctx, path)
    if (p / ".git").exists():
        raise ToolError(f"'{path}' is already a git repository.")
    run_git(ctx.workspace, p, ["init", "-b", "main"])
    return {"path": str(p), "branch": "main"}


def _resolve_add_files(ctx: ToolContext, repo: Path, files: list[str]) -> list[str]:
    specs: list[str] = []
    for spec in files:
        s = spec.strip()
        if not s or s.startswith(("-", ":")) or any(c in s for c in "*?[]\x00"):
            raise ToolError(f"'{spec}' is not allowed: no options, pathspec magic or wildcards; name files explicitly "
                            "or use '.' for everything.")
        if s == ".":
            specs.append(".")
            continue
        target = resolve_safe_path(s if os.path.isabs(s) else str(repo / s), ctx.workspace)
        if not _inside(repo, target):
            raise SandboxError("File is outside the repository.")
        rel = target.relative_to(repo)
        if ".git" in (part.lower() for part in rel.parts):
            raise ToolError("Files inside .git cannot be staged.")
        specs.append(rel.as_posix())
    return specs


def prepare_git_add(ctx: ToolContext, path: str, files: list[str]) -> Prepared:
    repo = _repo(ctx, path)
    specs = _resolve_add_files(ctx, repo, files)
    _, entries = _status_entries(ctx, repo, specs)
    to_stage = [(xy, f) for xy, f in entries if xy[1] != " "]  # worktree changes and untracked files
    if not to_stage:
        raise ToolError("Nothing to stage: those files are unchanged, ignored, already staged, or missing.")
    if len(to_stage) > MAX_FILES:
        raise ToolError(f"Too many files to stage at once ({len(to_stage)}; limit {MAX_FILES}). Stage a subfolder.")
    label = {"?": "new", "M": "modified", "D": "deleted", "A": "added", "R": "renamed", "T": "type changed"}
    preview = "\n".join(f"{label.get(xy[1], xy[1]):>9}  {f}" for xy, f in to_stage)
    return Prepared(
        "git_add", f"Stage {len(to_stage)} file(s) in `{repo}` (git add)", [str(repo), *[_to_abs(repo, f) for _, f in to_stage]],
        preview=preview)


def do_git_add(ctx: ToolContext, path: str, files: list[str]) -> dict:
    repo = _repo(ctx, path)
    specs = _resolve_add_files(ctx, repo, files)
    run_git(ctx.workspace, repo, ["add", "--", *specs])
    return {"path": str(repo), "staged": specs}


def _staged(ctx: ToolContext, repo: Path) -> list[tuple[str, str]]:
    out = run_git(ctx.workspace, repo, ["diff", "--cached", "--name-status", "-z"])
    toks = [t for t in out.split("\0")]
    items, i = [], 0
    while i < len(toks) and toks[i]:
        status = toks[i]
        i += 1
        if status[0] in "RC":
            i += 1  # skip the old name; the new name follows
        if i < len(toks):
            items.append((status[0], toks[i]))
            i += 1
    return items


def _check_message(message: str) -> str:
    msg = message.strip()
    if "\x00" in msg:
        raise ToolError("Commit message contains an invalid character.")
    if not (MIN_MESSAGE <= len(msg) <= MAX_MESSAGE):
        raise ToolError(f"Commit message must be {MIN_MESSAGE}-{MAX_MESSAGE} characters (got {len(msg)}).")
    return msg


def prepare_git_commit(ctx: ToolContext, path: str, message: str) -> Prepared:
    repo = _repo(ctx, path)
    msg = _check_message(message)
    staged = _staged(ctx, repo)
    if not staged:
        raise ToolError("Nothing is staged. Stage files with git_add first.")
    if len(staged) > MAX_FILES:
        raise ToolError(f"Too many staged files ({len(staged)}; limit {MAX_FILES}).")
    label = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed", "C": "copied", "T": "type changed"}
    preview = "\n".join(f"{label.get(s, s):>9}  {f}" for s, f in staged)
    return Prepared(
        "git_commit", f'Commit {len(staged)} staged file(s) in `{repo}` with message: "{msg}"',
        [str(repo), *[_to_abs(repo, f) for _, f in staged]], preview=preview, content=msg)


def do_git_commit(ctx: ToolContext, path: str, message: str) -> dict:
    repo = _repo(ctx, path)
    msg = _check_message(message)
    if not _staged(ctx, repo):
        raise ToolError("Nothing is staged.")
    extra = identity_config(ctx.workspace, repo)  # JARVIS identity only if none is configured
    run_git(ctx.workspace, repo, ["commit", "-m", msg, "--no-verify", "--cleanup=strip"], extra_config=extra)
    short = run_git(ctx.workspace, repo, ["rev-parse", "--short", "HEAD"]).strip()
    return {"path": str(repo), "commit": short, "message": msg}


_PATH = {"type": "string", "minLength": 1}


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


TOOLS = [
    Tool("git_status", "Show the git status of a project folder (branch and changed files). Read-only.",
         _schema({"path": _PATH}, ["path"]), "read", git_status),
    Tool("git_init", "Propose creating a git repository in an existing project folder. Needs approval.",
         _schema({"path": _PATH}, ["path"]), "write", do_git_init, prepare_git_init),
    Tool("git_add",
         "Propose staging files in a project's git repository (use '.' for all changes). The repository must "
         "already exist. Needs approval.",
         _schema({"path": _PATH, "files": {"type": "array", "items": _PATH, "minItems": 1, "maxItems": 200}},
                 ["path", "files"]),
         "write", do_git_add, prepare_git_add),
    Tool("git_commit",
         "Propose committing the currently staged files (message 5-200 characters). Stage first with git_add. "
         "Needs approval. There is no push.",
         _schema({"path": _PATH, "message": {"type": "string", "minLength": MIN_MESSAGE, "maxLength": MAX_MESSAGE}},
                 ["path", "message"]),
         "write", do_git_commit, prepare_git_commit),
]
