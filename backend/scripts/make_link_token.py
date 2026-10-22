"""Create the laptop link secret (v1.5). The laptop keeps the secret in .env; the cloud server keeps only its hash.

Usage (from the project root, on the laptop):  python -m backend.scripts.make_link_token [--force]
Prints the line to put in the CLOUD server's .env (scripts/push_cloud.ps1 does that for you).
"""
from __future__ import annotations

import re
import secrets
import sys
from pathlib import Path

from backend.api.auth import hash_token

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
KEY = "JARVIS_LINK_TOKEN"


def set_env_value(env_path: Path, key: str, value: str) -> None:
    text = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    line = f"{key}={value}"
    pattern = re.compile(rf"^{key}=.*$", re.MULTILINE)
    if pattern.search(text):
        text = pattern.sub(lambda _: line, text)
    else:
        text = (text.rstrip("\n") + "\n" if text else "") + line + "\n"
    env_path.write_text(text, encoding="utf-8")


def read_env_value(env_path: Path, key: str) -> str:
    if not env_path.exists():
        return ""
    m = re.search(rf"^{key}=(\S*)\s*$", env_path.read_text(encoding="utf-8"), re.MULTILINE)
    return m.group(1) if m else ""


def main() -> int:
    existing = read_env_value(ENV_PATH, KEY)
    if existing and "--force" not in sys.argv:
        print(f"JARVIS_LINK_TOKEN_HASH={hash_token(existing)}")
        return 0
    token = secrets.token_urlsafe(32)
    set_env_value(ENV_PATH, KEY, token)
    print(f"JARVIS_LINK_TOKEN_HASH={hash_token(token)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
