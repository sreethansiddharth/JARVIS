from backend.api.auth import hash_token
from backend.scripts.make_token import write_hash


def test_write_hash_creates_and_replaces(tmp_path):
    p = tmp_path / ".env"
    write_hash(p, hash_token("a"))
    assert p.read_text().strip() == f"JARVIS_TOKEN_HASH={hash_token('a')}"
    p.write_text("GEMINI_API_KEY=k\nJARVIS_TOKEN_HASH=old\nJARVIS_PORT=5000\n")
    write_hash(p, hash_token("b"))
    text = p.read_text()
    assert "old" not in text and hash_token("b") in text
    assert "GEMINI_API_KEY=k" in text and "JARVIS_PORT=5000" in text
