"""Check runner (v1.4, R1.4.4): runs ONLY whitelisted check commands from an approved plan."""
from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path
from typing import Callable

from ..security.policy import CheckRejected, parse_check_command
from .runner import run_capture, safe_env

Runner = Callable[[list[str], Path, float], tuple[int, str, bool]]


def project_python(project_root: Path | None) -> str:
    """The project's own virtualenv Python if it has one (created when packages were installed), else JARVIS's."""
    if project_root:
        for rel in (".venv/Scripts/python.exe", ".venv/bin/python"):
            cand = Path(project_root) / rel
            if cand.is_file():
                return str(cand)
    return sys.executable


def build_argv(command: str, python: str) -> list[str]:
    """Map a whitelisted check to an argument list. Raises CheckRejected for anything not on the whitelist."""
    toks = parse_check_command(command)  # the whitelist: raises if not allowed
    if toks[0] == "pytest":
        return [python, "-m", "pytest", "-p", "no:cacheprovider", *toks[1:]]
    if toks[:3] == ["python", "-m", "py_compile"]:
        return [python, "-m", "py_compile", *toks[3:]]
    npm = shutil.which("npm")
    if not npm:
        raise CheckRejected("npm is not installed or not on PATH.")
    return [npm, *toks[1:]]


def run_check(command: str, cwd: Path, python: str | None = None, timeout: float = 180,
              runner: Runner | None = None) -> dict:
    """Run one check. Always returns a dict: command, ok, exit_code, output (truncated), seconds, refused, timed_out."""
    started = time.monotonic()
    base = {"command": command, "ok": False, "exit_code": None, "output": "", "seconds": 0.0, "refused": False,
            "timed_out": False}
    try:
        argv = build_argv(command, python or sys.executable)
    except CheckRejected as e:
        return {**base, "refused": True, "output": f"Refused: {e}"}
    cwd = Path(cwd)
    if not cwd.is_dir():
        return {**base, "output": f"Check folder does not exist: {cwd.name}"}
    if runner is None:
        code, out, timed_out = run_capture(argv, cwd, timeout, safe_env())
    else:
        code, out, timed_out = runner(argv, cwd, timeout)
    return {**base, "ok": code == 0, "exit_code": code, "output": out, "timed_out": timed_out,
            "seconds": round(time.monotonic() - started, 2)}
