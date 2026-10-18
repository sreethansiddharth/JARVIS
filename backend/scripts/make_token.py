"""Generate an access token, print it once, and store only its SHA-256 hash in .env.

Usage (from the project root):  python -m backend.scripts.make_token [--force]
"""
from __future__ import annotations

import re
import secrets
import sys
from pathlib import Path

from backend.api.auth import hash_token

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
KEY = "JARVIS_TOKEN_HASH"


def write_hash(env_path: Path, digest: str) -> None:
    text = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    line = f"{KEY}={digest}"
    pattern = re.compile(rf"^{KEY}=.*$", re.MULTILINE)
    if pattern.search(text):
        text = pattern.sub(line, text)
    else:
        text = (text.rstrip("\n") + "\n" if text else "") + line + "\n"
    env_path.write_text(text, encoding="utf-8")


def main() -> int:
    if ENV_PATH.exists() and re.search(rf"^{KEY}=\S+", ENV_PATH.read_text(encoding="utf-8"), re.MULTILINE):
        if "--force" not in sys.argv:
            print("A token hash already exists in .env. Re-run with --force to replace it (the old token stops working).")
            return 1
    token = secrets.token_urlsafe(32)
    write_hash(ENV_PATH, hash_token(token))
    print("Your JARVIS access token (shown ONCE - save it in a password manager):\n")
    print(f"    {token}\n")
    print(f"Only its SHA-256 hash was written to {ENV_PATH}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
