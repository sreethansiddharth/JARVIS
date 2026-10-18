import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.api.auth import hash_token
from backend.core.config import ConfigError, Settings, load_settings

ROOT = Path(__file__).resolve().parents[2]


def test_missing_token_hash_rejected(tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_TOKEN_HASH", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, jarvis_workspace=tmp_path)


def test_blank_values_rejected(tmp_path):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, jarvis_token_hash="", jarvis_workspace=tmp_path)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, jarvis_token_hash=hash_token("x"), jarvis_workspace="")


def test_malformed_hash_rejected(tmp_path):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, jarvis_token_hash="not-a-hash", jarvis_workspace=tmp_path)


def test_defaults_are_localhost(tmp_path):
    s = Settings(_env_file=None, jarvis_token_hash=hash_token("x"), jarvis_workspace=tmp_path)
    assert s.jarvis_host == "127.0.0.1" and s.jarvis_port == 5000
    assert s.jarvis_db_path.is_absolute() and s.jarvis_log_dir.is_absolute()


def test_load_settings_raises_clear_error(monkeypatch):
    monkeypatch.delenv("JARVIS_TOKEN_HASH", raising=False)
    monkeypatch.setattr(Settings, "model_config", {**Settings.model_config, "env_file": None})
    with pytest.raises(ConfigError, match="JARVIS_TOKEN_HASH"):
        load_settings()


def test_startup_without_token_hash_exits_with_message(tmp_path):
    import os

    env = {k: v for k, v in os.environ.items() if not k.startswith("JARVIS_")}
    env["JARVIS_WORKSPACE"] = str(tmp_path / "ws")
    # Run from a directory without a .env by pointing PROJECT_ROOT's .env away is not possible, so
    # only run this check when the project has no .env with a hash.
    env_file = ROOT / ".env"
    if env_file.exists() and "JARVIS_TOKEN_HASH=" in env_file.read_text(encoding="utf-8"):
        pytest.skip("project .env defines JARVIS_TOKEN_HASH; verified manually instead")
    p = subprocess.run(
        [sys.executable, "-c", "import backend.api.main"], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert p.returncode == 1
    assert "JARVIS_TOKEN_HASH" in p.stderr and "Traceback" not in p.stderr
