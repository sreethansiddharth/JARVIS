"""Rendering check (v1.4, R1.4.5): screenshot a built web page with a headless browser, for review in the dashboard.

Only local files inside the project are opened (file:// URL of an existing .html file). No network, no JavaScript from
elsewhere. If no browser is installed the check is reported as skipped, not failed.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from .runner import run_capture, safe_env

_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def find_browser() -> str | None:
    env = os.environ.get("JARVIS_BROWSER")
    if env and Path(env).is_file():
        return env
    for c in _CANDIDATES:
        if Path(c).is_file():
            return c
    return shutil.which("msedge") or shutil.which("chrome") or shutil.which("google-chrome") or shutil.which("chromium")


def take_screenshot(html_file: Path, out_png: Path, browser: str | None = None, timeout: float = 45,
                    runner=run_capture) -> dict:
    """Returns {ok, skipped, output, path}."""
    browser = browser or find_browser()
    if not browser:
        return {"ok": True, "skipped": True, "output": "No Edge/Chrome found; rendering check skipped.", "path": None}
    html_file = Path(html_file)
    if not html_file.is_file():
        return {"ok": False, "skipped": False, "output": f"Entry file not found: {html_file.name}", "path": None}
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if out_png.exists():
        out_png.unlink()
    with tempfile.TemporaryDirectory(prefix="jarvis-shot-") as profile:
        argv = [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                "--window-size=1280,800", "--virtual-time-budget=4000", f"--user-data-dir={profile}",
                f"--screenshot={out_png}", html_file.resolve().as_uri()]
        code, out, _ = runner(argv, html_file.parent, timeout, safe_env())
    if out_png.is_file() and out_png.stat().st_size > 0:
        return {"ok": True, "skipped": False, "output": "Screenshot captured.", "path": str(out_png)}
    return {"ok": False, "skipped": False, "output": f"Screenshot failed (exit {code}): {out[-300:]}", "path": None}
