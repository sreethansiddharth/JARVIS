import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.api.main import create_app
from backend.core.llm import LLMError, LLMResponse

from .conftest import TOKEN
from .test_agent import FakeLLM, log_text

H = {"Authorization": f"Bearer {TOKEN}"}


def connect_ws(c):
    ws = c.websocket_connect("/ws")
    s = ws.__enter__()
    s.send_json({"type": "auth", "token": TOKEN})
    assert s.receive_json() == {"type": "ready"}
    return ws, s


def next_event(s, pred, limit=30):
    for _ in range(limit):
        ev = s.receive_json()
        if pred(ev):
            return ev
    raise AssertionError("expected event never arrived")


@pytest.fixture
def client(settings, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>SPA</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (dist / "sw.js").write_text("// sw")
    (dist / "manifest.json").write_text("{}")
    llm = FakeLLM([LLMResponse(text="hello")] * 20)
    with TestClient(create_app(settings, llm=llm, frontend_dist=dist)) as c:
        yield c


# ---- status ----
def test_status_requires_auth_and_reports_state(client):
    assert client.get("/api/status").status_code == 401
    body = client.get("/api/status", headers=H).json()
    assert body["status"] == "ok" and body["pending_approvals"] == 0
    assert body["gemini"] == {"configured": True, "provider": "Gemini", "reachable": None, "last_check": None}
    client.post("/api/chat", json={"message": "hi"}, headers=H)
    g = client.get("/api/status", headers=H).json()["gemini"]
    assert g["reachable"] is True and g["last_check"]


def test_status_counts_pending_and_gemini_failure(settings):
    llm = FakeLLM([LLMError("down", 503)])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.app.state.approvals.propose("create_folder", {"path": "x"})
        c.post("/api/chat", json={"message": "hi"}, headers=H)
        body = c.get("/api/status", headers=H).json()
    assert body["pending_approvals"] == 1 and body["gemini"]["reachable"] is False


def test_status_when_gemini_not_configured(settings):
    settings.gemini_api_key = ""
    with TestClient(create_app(settings)) as c:
        assert c.get("/api/status", headers=H).json()["gemini"]["configured"] is False


# ---- websocket ----
def test_ws_rejects_missing_wrong_and_malformed_auth(client):
    for payload in ({"type": "auth", "token": "wrong"}, {"type": "hello"}, {"type": "auth", "token": 5}, [1, 2]):
        with client.websocket_connect("/ws") as s:
            s.send_json(payload)
            with pytest.raises(WebSocketDisconnect) as e:
                s.receive_json()
            assert e.value.code == 4401
    with client.websocket_connect("/ws") as s:
        s.send_text("not json")
        with pytest.raises(WebSocketDisconnect):
            s.receive_json()


def test_ws_failed_auth_is_logged_without_the_token(client, settings):
    with client.websocket_connect("/ws") as s:
        s.send_json({"type": "auth", "token": "some-wrong-token-1234567890"})
        with pytest.raises(WebSocketDisconnect):
            s.receive_json()
    text = log_text(settings)
    assert "auth_failed" in text and "some-wrong-token" not in text


def test_ws_pushes_new_pending_action(client):
    ws, s = connect_ws(client)
    try:
        client.app.state.approvals.propose("create_folder", {"path": "live"})
        ev = next_event(s, lambda e: e["type"] == "activity" and e["entry"]["type"] == "action_proposed")
        assert "live" in ev["entry"]["message"]
    finally:
        ws.__exit__(None, None, None)


def test_ws_pushes_decisions_and_activity(client):
    ws, s = connect_ws(client)
    try:
        i = client.app.state.approvals.propose("create_folder", {"path": "d"})["action_id"]
        client.post(f"/api/approvals/{i}/approve", json={}, headers=H)
        types = []
        next_event(s, lambda e: types.append(e["entry"]["type"] if e["type"] == "activity" else None)
                   or "action_executed" in types)
        assert {"action_proposed", "action_approved", "action_executed"} <= set(types)
    finally:
        ws.__exit__(None, None, None)


def test_ws_pushes_chat_reply_with_matching_id(client):
    ws, s = connect_ws(client)
    try:
        r = client.post("/api/chat", json={"message": "hi"}, headers=H).json()
        ev = next_event(s, lambda e: e["type"] == "chat")
        assert ev["id"] == r["reply_id"] and ev["content"] == "hello"
    finally:
        ws.__exit__(None, None, None)


def test_ws_events_do_not_leak_secrets(client, settings):
    ws, s = connect_ws(client)
    try:
        client.app.state.logger.log("test", "key AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKE12345 here")
        ev = next_event(s, lambda e: e["type"] == "activity" and e["entry"]["type"] == "test")
        assert "AIza" not in str(ev)
    finally:
        ws.__exit__(None, None, None)


def test_hub_survives_client_disconnect(client):
    ws, s = connect_ws(client)
    ws.__exit__(None, None, None)
    client.app.state.logger.log("test", "after disconnect")  # must not raise
    assert client.get("/api/health").status_code == 200


# ---- static frontend ----
def test_root_and_spa_routes_serve_index(client):
    assert "SPA" in client.get("/").text
    assert "SPA" in client.get("/settings").text
    assert client.get("/").headers["cache-control"] == "no-cache"


def test_assets_manifest_and_sw(client):
    r = client.get("/assets/app.js")
    assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
    assert client.get("/sw.js").headers["cache-control"] == "no-cache"
    assert client.get("/manifest.json").status_code == 200


def test_missing_asset_and_unknown_api_are_404_not_index(client):
    assert client.get("/assets/missing.js").status_code == 404
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404 and "SPA" not in r.text
    assert client.get("/api/health").status_code == 200  # API routes still win over the catch-all


def test_static_path_traversal_is_blocked(client, tmp_path):
    (tmp_path / "secret.txt").write_text("TOP SECRET")
    for p in ("/..%2fsecret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt"):
        assert "TOP SECRET" not in client.get(p).text


def test_no_frontend_built_means_no_catch_all(settings, tmp_path):
    with TestClient(create_app(settings, frontend_dist=tmp_path / "nope")) as c:
        assert c.get("/").status_code == 404
        assert c.get("/api/health").status_code == 200


def test_protected_api_not_exposed_by_static_route(client):
    assert client.get("/api/activity").status_code == 401  # still needs the token
