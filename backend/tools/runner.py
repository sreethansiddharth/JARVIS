"""Running programs on behalf of the Project Builder (checks, installs, screenshots).

Everything here uses argument lists (never a shell), a minimal environment (no API keys, no JARVIS settings), a
working directory chosen by code, a timeout, and truncated output.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

MAX_HEAD = 2000
MAX_TAIL = 4000

# Environment variables that are passed through. Everything else (GEMINI_API_KEY, JARVIS_*, tokens...) is dropped.
_PASS = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "USERPROFILE", "HOMEDRIVE",
         "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "COMMONPROGRAMFILES",
         "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "HOME", "LANG", "LC_ALL")


def safe_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() in _PASS}
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "CI": "1", "NO_COLOR": "1",
                "PIP_DISABLE_PIP_VERSION_CHECK": "1", "NPM_CONFIG_UPDATE_NOTIFIER": "false", "NPM_CONFIG_FUND": "false"})
    if extra:
        env.update(extra)
    return env


def truncate(text: str) -> str:
    """Keep the start and (more of) the end of long output: failures usually show up last."""
    if len(text) <= MAX_HEAD + MAX_TAIL:
        return text
    return text[:MAX_HEAD] + f"\n... [{len(text) - MAX_HEAD - MAX_TAIL} characters truncated] ...\n" + text[-MAX_TAIL:]


def run_capture(argv: list[str], cwd: Path, timeout: float, env: dict[str, str] | None = None) -> tuple[int, str, bool]:
    """Run argv in cwd. Returns (exit_code, combined_output_truncated, timed_out)."""
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argument list, shell=False, minimal environment
            argv, cwd=str(cwd), env=env if env is not None else safe_env(), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, shell=False, stdin=subprocess.DEVNULL)
        out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
        return proc.returncode, truncate(out.strip()), False
    except subprocess.TimeoutExpired as e:
        partial = ((e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or ""))
        return -9, truncate((partial + f"\n[timed out after {int(timeout)}s]").strip()), True
    except OSError as e:
        return -1, f"Could not start the program ({type(e).__name__}: {e})", False
