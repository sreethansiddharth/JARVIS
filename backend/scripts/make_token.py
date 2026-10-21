"""Generate an access token, print it once, and store only its SHA-256 hash in .env.

Usage (from the project root):  python -m backend.scripts.make_token [--force] [--choose]
  --choose  type a token of your own instead of a random one
"""
from __future__ import annotations

import getpass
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
    if "--choose" in sys.argv:  # a token you pick yourself (typed twice, not echoed)
        token = getpass.getpass("New token: ")
        if token != getpass.getpass("Type it again: "):
            print("The two entries differ. Nothing was changed.")
            return 1
        if len(token) < 8 or any(c.isspace() for c in token):
            print("The token must be at least 8 characters with no spaces. Nothing was changed.")
            return 1
        write_hash(ENV_PATH, hash_token(token))
        print(f"Token set. Only its SHA-256 hash was written to {ENV_PATH}. Restart JARVIS to use it.")
        return 0
    token = secrets.token_urlsafe(32)
    write_hash(ENV_PATH, hash_token(token))
    print("Your JARVIS access token (shown ONCE - save it in a password manager):\n")
    print(f"    {token}\n")
    print(f"Only its SHA-256 hash was written to {ENV_PATH}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
