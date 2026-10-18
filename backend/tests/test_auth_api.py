from backend.api.auth import hash_token, token_matches

from .conftest import TOKEN


def test_hash_and_match():
    h = hash_token("abc")
    assert len(h) == 64
    assert token_matches("abc", h)
    assert not token_matches("abd", h)


def test_health_needs_no_token(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and "version" in body and "uptime_seconds" in body


def test_activity_requires_token(client):
    assert client.get("/api/activity").status_code == 401


def test_activity_rejects_wrong_token_and_scheme(client):
    assert client.get("/api/activity", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/activity", headers={"Authorization": f"Basic {TOKEN}"}).status_code == 401
    assert client.get("/api/activity", headers={"Authorization": "Bearer "}).status_code == 401


def test_activity_with_token(client):
    r = client.get("/api/activity", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    types = [e["type"] for e in r.json()["entries"]]
    assert "startup" in types


def test_failed_auth_is_logged_without_token(client, settings):
    client.get("/api/activity", headers={"Authorization": "Bearer super-secret-wrong-token-value"})
    text = "".join(p.read_text(encoding="utf-8") for p in settings.jarvis_log_dir.glob("*.jsonl"))
    assert "auth_failed" in text
    assert "super-secret-wrong-token-value" not in text


def test_workspace_created_on_startup(client, settings):
    assert settings.jarvis_workspace.is_dir()
