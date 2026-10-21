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


def _app_with_env(settings, tmp_path):
    from fastapi.testclient import TestClient

    from backend.api.main import create_app

    env = tmp_path / ".env"
    env.write_text(f"OTHER=1\nJARVIS_TOKEN_HASH={settings.jarvis_token_hash}\n", encoding="utf-8")
    return TestClient(create_app(settings, env_path=env)), env


def test_change_token_saves_hash_and_takes_effect_at_once(settings, tmp_path):
    client, env = _app_with_env(settings, tmp_path)
    with client:
        auth = {"Authorization": f"Bearer {TOKEN}"}
        r = client.post("/api/settings/token", headers=auth, json={"current_token": TOKEN, "new_token": "Sreethan@13"})
        assert r.status_code == 200
        text = env.read_text(encoding="utf-8")
        assert f"JARVIS_TOKEN_HASH={hash_token('Sreethan@13')}" in text and "OTHER=1" in text
        assert "Sreethan@13" not in text
        assert client.get("/api/activity", headers=auth).status_code == 401
        assert client.get("/api/activity", headers={"Authorization": "Bearer Sreethan@13"}).status_code == 200


def test_change_token_rejects_wrong_current_and_weak_new(settings, tmp_path):
    client, env = _app_with_env(settings, tmp_path)
    before = env.read_text(encoding="utf-8")
    with client:
        auth = {"Authorization": f"Bearer {TOKEN}"}
        for body, msg in (({"current_token": "wrong-token", "new_token": "Sreethan@13"}, "current token is wrong"),
                          ({"current_token": TOKEN, "new_token": "short"}, "at least 8"),
                          ({"current_token": TOKEN, "new_token": "has a space"}, "spaces")):
            r = client.post("/api/settings/token", headers=auth, json=body)
            assert r.status_code == 400 and msg in r.json()["detail"]
        assert client.post("/api/settings/token", json={"current_token": TOKEN, "new_token": "x" * 12}).status_code == 401
    assert env.read_text(encoding="utf-8") == before


def test_change_token_refused_without_env_file(client):
    r = client.post("/api/settings/token", headers={"Authorization": f"Bearer {TOKEN}"},
                    json={"current_token": TOKEN, "new_token": "Sreethan@13"})
    assert r.status_code == 409
