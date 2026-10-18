import os
import tempfile
from pathlib import Path

import pytest

from backend.api.auth import hash_token

TOKEN = "test-token-for-pytest-0123456789abcdef"
FAKE_GEMINI_KEY = "AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKE12345"

# main.py builds `app` at import time, so provide a valid environment first.
_boot = Path(tempfile.mkdtemp(prefix="jarvis-boot-"))
os.environ["JARVIS_TOKEN_HASH"] = hash_token(TOKEN)
os.environ["JARVIS_WORKSPACE"] = str(_boot / "ws")
os.environ["JARVIS_LOG_DIR"] = str(_boot / "logs")
os.environ["JARVIS_DB_PATH"] = str(_boot / "db.sqlite")


@pytest.fixture
def settings(tmp_path):
    from backend.core.config import Settings

    (tmp_path / "workspace").mkdir(exist_ok=True)
    return Settings(
        _env_file=None,
        jarvis_token_hash=hash_token(TOKEN),
        jarvis_workspace=tmp_path / "workspace",
        jarvis_log_dir=tmp_path / "logs",
        jarvis_db_path=tmp_path / "jarvis.db",
        gemini_api_key=FAKE_GEMINI_KEY,
    )


@pytest.fixture
def client(settings):
    from fastapi.testclient import TestClient

    from backend.api.main import create_app

    with TestClient(create_app(settings)) as c:
        yield c
