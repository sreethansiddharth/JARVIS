import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.api.auth import hash_token
from backend.api.main import create_app
from backend.api.security import (
    LoginGuard, client_ip, content_security_policy, is_loopback, security_headers, ws_origin_allowed)
from backend.core.config import Settings

from .conftest import TOKEN
from .test_agent import log_text

GOOD = {"Authorization": f"Bearer {TOKEN}"}
ROOT = Path(__file__).resolve().parents[2]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(settings, clock=None, ip="9.9.9.9", dist=None, **app_kw):
    guard = LoginGuard(clock=clock) if clock else LoginGuard()
    app = create_app(settings, guard=guard, frontend_dist=dist, **app_kw)
    return TestClient(app, client=(ip, 5000))


def bad(c, n=1, token="wrong-token-value"):
    return [c.get("/api/activity", headers={"Authorization": f"Bearer {token}"}).status_code for _ in range(n)]


# ---- LoginGuard unit ----
def test_guard_blocks_on_fifth_failure_and_expires_after_15_minutes():
    clk = Clock()
    g = LoginGuard(clock=clk)
    assert [g.record_failure("a")[1] for _ in range(4)] == [False] * 4
    assert g.retry_after("a") == 0
    assert g.record_failure("a") == (5, True)
    assert 890 <= g.retry_after("a") <= 900
    clk.t += 899
    assert g.retry_after("a") > 0
    clk.t += 2
    assert g.retry_after("a") == 0
    assert g.record_failure("a")[0] == 1  # counter starts fresh after the block


def test_guard_window_is_10_minutes():
    clk = Clock()
    g = LoginGuard(clock=clk)
    for _ in range(4):
        g.record_failure("a")
        clk.t += 200  # 4 failures spread over 600s+
    assert g.record_failure("a")[1] is False  # the oldest fell out of the window
    assert g.retry_after("a") == 0


def test_guard_is_per_ip_and_success_resets():
    g = LoginGuard(clock=Clock())
    for _ in range(5):
        g.record_failure("a")
    assert g.retry_after("a") > 0 and g.retry_after("b") == 0
    for _ in range(4):
        g.record_failure("b")
    g.record_success("b")
    assert g.record_failure("b") == (1, False)


def test_guard_bounds_memory():
    g = LoginGuard(clock=Clock())
    for i in range(3000):
        g.record_failure(f"ip{i}")
    g.clock = lambda: 10_000.0
    g.record_failure("late")
    assert len(g._fails) < 3000


# ---- client_ip ----
def test_forwarded_for_only_trusted_from_loopback():
    assert client_ip("127.0.0.1", "100.64.0.9, 10.0.0.1") == "100.64.0.9"
    assert client_ip("::1", "100.64.0.9") == "100.64.0.9"
    assert client_ip("203.0.113.5", "1.2.3.4") == "203.0.113.5"  # forged by a remote caller: ignored
    assert client_ip("127.0.0.1", "not an ip!") == "127.0.0.1"
    assert client_ip(None, None) == "unknown"
    assert is_loopback("localhost") and is_loopback("[::1]") and not is_loopback("0.0.0.0")


# ---- lockout through the API ----
def test_five_wrong_tokens_lock_out_even_the_right_token(settings):
    clk = Clock()
    with make(settings, clk) as c:
        assert bad(c, 5) == [401] * 5
        r = c.get("/api/activity", headers=GOOD)  # the sixth attempt, with the CORRECT token
        assert r.status_code == 429 and int(r.headers["retry-after"]) > 800
        assert "minute" in r.json()["detail"]
        clk.t += 14 * 60
        assert c.get("/api/activity", headers=GOOD).status_code == 429
        clk.t += 61
        assert c.get("/api/activity", headers=GOOD).status_code == 200


def test_lockout_is_per_ip(settings):
    clk = Clock()
    with make(settings, clk, ip="9.9.9.9") as a:
        bad(a, 5)
        guard = a.app.state.guard
        other = TestClient(a.app, client=("8.8.8.8", 1))
        assert other.get("/api/activity", headers=GOOD).status_code == 200
        assert guard.retry_after("9.9.9.9") > 0


def test_failures_are_logged_with_ip_but_never_the_token(settings):
    secret = "my-secret-wrong-guess-123456"
    with make(settings, Clock()) as c:
        bad(c, 5, token=secret)
        c.get("/api/activity", headers=GOOD)
    text = log_text(settings)
    assert text.count('"auth_failed"') == 5 and '"auth_lockout"' in text and '"auth_blocked"' in text
    assert '"ip": "9.9.9.9"' in text and secret not in text


def test_requests_with_no_token_do_not_count_as_guesses(settings):
    with make(settings, Clock()) as c:
        assert [c.get("/api/activity").status_code for _ in range(10)] == [401] * 10
        assert c.get("/api/activity", headers=GOOD).status_code == 200


def test_success_resets_the_failure_count(settings):
    with make(settings, Clock()) as c:
        bad(c, 4)
        assert c.get("/api/activity", headers=GOOD).status_code == 200
        assert bad(c, 4) == [401] * 4  # still not locked


def test_health_and_static_stay_reachable_when_locked_out(settings, tmp_path):
    dist = tmp_path / "d"
    dist.mkdir()
    (dist / "index.html").write_text("SPA")
    with make(settings, Clock(), dist=dist) as c:
        bad(c, 5)
        assert c.get("/api/health").status_code == 200
        assert c.get("/").status_code == 200


def test_lockout_applies_to_the_websocket(settings):
    with make(settings, Clock()) as c:
        for _ in range(5):
            with c.websocket_connect("/ws") as s:
                s.send_json({"type": "auth", "token": "nope"})
                with pytest.raises(WebSocketDisconnect) as e:
                    s.receive_json()
                assert e.value.code == 4401
        with c.websocket_connect("/ws") as s:
            with pytest.raises(WebSocketDisconnect) as e:
                s.receive_json()
            assert e.value.code == 4429
        assert c.get("/api/activity", headers=GOOD).status_code == 429  # same counter as the REST API


def test_lockout_uses_forwarded_ip_behind_a_local_proxy(settings):
    with make(settings, Clock(), ip="127.0.0.1") as c:
        for _ in range(5):
            c.get("/api/activity", headers={"Authorization": "Bearer x" * 8, "X-Forwarded-For": "100.64.0.7"})
        # the attacker is locked out; a different tailnet device behind the same proxy is not
        assert c.get("/api/activity", headers={**GOOD, "X-Forwarded-For": "100.64.0.7"}).status_code == 429
        assert c.get("/api/activity", headers={**GOOD, "X-Forwarded-For": "100.64.0.8"}).status_code == 200


def test_forged_forwarded_for_from_a_remote_peer_cannot_dodge_lockout(settings):
    with make(settings, Clock(), ip="203.0.113.5") as c:
        for i in range(5):
            c.get("/api/activity", headers={"Authorization": "Bearer x" * 8, "X-Forwarded-For": f"10.0.0.{i}"})
        assert c.get("/api/activity", headers={**GOOD, "X-Forwarded-For": "10.9.9.9"}).status_code == 429


# ---- security headers ----
@pytest.fixture
def web(settings, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>SPA</html>")
    with make(settings, dist=dist) as c:
        yield c


@pytest.mark.parametrize("path", ["/", "/api/health", "/api/activity", "/missing.js", "/settings"])
def test_security_headers_on_every_response(web, path):
    r = web.get(path)
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert r.headers["permissions-policy"].count("microphone=(self)") == 1


def test_api_responses_are_not_cacheable_and_hsts_only_over_https(web):
    assert web.get("/api/health").headers["cache-control"] == "no-store"
    assert "strict-transport-security" not in web.get("/api/health").headers
    r = web.get("/api/health", headers={"X-Forwarded-Proto": "https"})
    assert "max-age" in r.headers["strict-transport-security"]


def test_csp_limits_websocket_to_own_host():
    assert "ws://pc.tail.ts.net wss://pc.tail.ts.net" in content_security_policy("pc.tail.ts.net")
    csp = content_security_policy("evil.com; script-src *")  # hostile Host header is not echoed
    assert "evil.com" not in csp
    assert "connect-src 'self';" in csp
    assert security_headers(None, None, "/")["Content-Security-Policy"].startswith("default-src 'self'")


# ---- CORS ----
def test_cross_origin_is_denied_by_default(web):
    evil = {"Origin": "https://evil.example"}
    assert "access-control-allow-origin" not in web.get("/api/health", headers=evil).headers
    pre = web.options("/api/activity", headers={**evil, "Access-Control-Request-Method": "GET",
                                                "Access-Control-Request-Headers": "authorization"})
    assert "access-control-allow-origin" not in pre.headers and pre.status_code in (400, 403)


def test_only_configured_dashboard_origin_is_allowed(settings):
    settings.jarvis_allowed_origins = "https://pc.tail1234.ts.net/, http://localhost:5173"
    assert settings.allowed_origins == ["https://pc.tail1234.ts.net", "http://localhost:5173"]
    with make(settings) as c:
        ok = c.get("/api/health", headers={"Origin": "https://pc.tail1234.ts.net"})
        assert ok.headers["access-control-allow-origin"] == "https://pc.tail1234.ts.net"
        assert "access-control-allow-credentials" not in ok.headers
        no = c.get("/api/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in no.headers
        assert "x-frame-options" in {k.lower() for k in ok.headers}  # headers survive the CORS layer


# ---- websocket origin ----
def test_ws_origin_rules():
    assert ws_origin_allowed(None, "h", None, [])
    assert ws_origin_allowed("https://pc.ts.net", "pc.ts.net", None, [])
    assert ws_origin_allowed("https://pc.ts.net", "127.0.0.1:5000", "pc.ts.net", [])
    assert ws_origin_allowed("https://other.ts.net", "127.0.0.1:5000", None, ["https://other.ts.net"])
    assert not ws_origin_allowed("https://evil.example", "pc.ts.net", None, [])
    assert not ws_origin_allowed("null", "pc.ts.net", None, [])


def test_ws_rejects_cross_site_origin_but_accepts_same_site(settings):
    with make(settings) as c:
        with c.websocket_connect("/ws", headers={"origin": "https://evil.example"}) as s:
            with pytest.raises(WebSocketDisconnect) as e:
                s.receive_json()
            assert e.value.code == 4403
        assert "ws_origin_rejected" in log_text(settings)
        with c.websocket_connect("/ws", headers={"origin": "http://testserver"}) as s:
            s.send_json({"type": "auth", "token": TOKEN})
            assert s.receive_json() == {"type": "ready"}


# ---- network exposure ----
def test_non_loopback_host_logs_a_warning(settings):
    settings.jarvis_host = "0.0.0.0"
    with make(settings):
        pass
    assert "network_exposure_warning" in log_text(settings)


def test_loopback_host_has_no_warning(settings):
    with make(settings):
        pass
    assert "network_exposure_warning" not in log_text(settings)


def test_settings_reject_empty_host(tmp_path):
    with pytest.raises(Exception):
        Settings(_env_file=None, jarvis_token_hash=hash_token("x"), jarvis_workspace=tmp_path, jarvis_host=" ")


def _run_server_with(env_overrides, tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("JARVIS_")}
    env.update({"JARVIS_WORKSPACE": str(tmp_path / "ws"), **env_overrides})
    return subprocess.run([sys.executable, "-m", "backend.run"], cwd=ROOT, env=env, capture_output=True, text=True,
                          timeout=60)


def test_server_refuses_0_0_0_0_without_token_hash(tmp_path):
    # An empty env var overrides any .env value, so this works even though the project has a real .env.
    p = _run_server_with({"JARVIS_HOST": "0.0.0.0", "JARVIS_TOKEN_HASH": ""}, tmp_path)
    assert p.returncode == 1 and "JARVIS_TOKEN_HASH" in p.stderr and "Traceback" not in p.stderr
    assert not (tmp_path / "ws").exists()  # refused before touching anything


def test_server_refuses_without_token_hash_on_loopback_too(tmp_path):
    p = _run_server_with({"JARVIS_HOST": "127.0.0.1", "JARVIS_TOKEN_HASH": ""}, tmp_path)
    assert p.returncode == 1
