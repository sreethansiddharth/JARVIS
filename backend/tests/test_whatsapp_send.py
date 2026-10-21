"""Sending WhatsApp messages from the user's own account (opt-in). The browser is faked; real WhatsApp is never used."""
import threading
import time

from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.llm import LLMResponse, ToolCall
from backend.security import policy
from backend.tools.registry import Prepared
from backend.tools.whatsapp_web import WhatsAppError, WhatsAppService

from .conftest import TOKEN
from .test_agent import FakeLLM, log_text

H = {"Authorization": f"Bearer {TOKEN}"}
PNG = b"\x89PNG\r\n\x1a\nfake-qr"


class FakeRunner:
    def __init__(self, link_ok=True, send_error=None):
        self.link_ok, self.send_error = link_ok, send_error
        self.sent = []
        self.warmed = 0
        self.release = threading.Event()

    def warm(self, profile):
        self.warmed += 1

    def link(self, profile, on_qr, should_stop):
        on_qr(PNG)
        self.release.wait(5)  # "the user is scanning"
        return self.link_ok and not should_stop()

    def send(self, profile, number, text):
        if self.send_error:
            raise WhatsAppError(self.send_error)
        self.sent.append((number, text))
        return {"sent": True, "confirmed": True}


def service(tmp_path, runner, cap=30, linked=True):
    svc = WhatsAppService(tmp_path / "wa", daily_cap=cap, runner=runner)
    if linked:
        svc.dir.mkdir(parents=True, exist_ok=True)
        svc.marker.write_text('{"linked_at": "2026-10-19T00:00:00+00:00"}', encoding="utf-8")
    return svc


def chat_send(settings, svc, phone="8096780999", message="Hi amma", final="Approve it to send."):
    settings.jarvis_phone_country_code = "91"
    llm = FakeLLM([LLMResponse(calls=[ToolCall("send_whatsapp", {"phone": phone, "message": message})]),
                   LLMResponse(text=final), LLMResponse(text="Sent.")])
    c = TestClient(create_app(settings, llm=llm, whatsapp=svc))
    c.__enter__()
    r = c.post("/api/chat", json={"message": f"whatsapp {phone} {message}"}, headers=H).json()
    return c, r, llm


def test_off_by_default_no_send_tool_and_no_routes_doing_anything(settings):
    llm = FakeLLM([LLMResponse(text="hi")])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.post("/api/chat", json={"message": "hi"}, headers=H)
        assert c.get("/api/whatsapp", headers=H).json() == {"enabled": False}
        assert c.post("/api/whatsapp/link", headers=H).status_code == 404
    assert "send_whatsapp" not in {t["name"] for t in llm.seen[0][1]}


def test_routes_need_auth(settings, tmp_path):
    with TestClient(create_app(settings, whatsapp=service(tmp_path, FakeRunner()))) as c:
        assert c.get("/api/whatsapp").status_code == 401
        assert c.post("/api/whatsapp/link").status_code == 401


def test_sending_is_always_tier3_safe_mode_and_never_batched():
    p = Prepared("send_message", "Send a WhatsApp message", [], preview="x", content="hello")
    cls = policy.classify(p, workspace=__import__("pathlib").Path("."))
    assert cls.tier == 3 and cls.mode == "safe" and "sends a message to another person" in cls.reasons


def test_nothing_is_sent_until_approved_then_it_is_sent_exactly(settings, tmp_path):
    runner = FakeRunner()
    svc = service(tmp_path, runner)
    c, r, _ = chat_send(settings, svc)
    try:
        pending = c.app.state.approvals.list("pending")
        assert len(pending) == 1 and pending[0]["tool"] == "send_whatsapp"
        a = pending[0]
        assert a["tier"] == 3 and a["mode"] == "safe"
        assert a["preview"] == "To: +918096780999\n\nHi amma"  # the card shows exactly who and what
        assert runner.sent == []  # proposing sends nothing
        assert runner.warmed == 1  # ...but starts loading WhatsApp Web so Approve is fast
        # Safe mode: batch approval is refused
        b = c.post("/api/approvals/batch/approve", json={"ids": [a["id"]]}, headers=H)
        assert b.status_code >= 400 and runner.sent == []
        d = c.post(f"/api/approvals/{a['id']}/approve", headers=H)
        assert d.status_code == 200, d.text
        assert runner.sent == [("918096780999", "Hi amma")]
        assert c.app.state.approvals.get(a["id"])["status"] == "executed"
        assert svc.status()["sent_today"] == 1
    finally:
        c.__exit__(None, None, None)
    logs = log_text(settings)
    assert "8096780999" not in logs and "Hi amma" not in logs  # masked in the activity log


def test_rejecting_sends_nothing(settings, tmp_path):
    runner = FakeRunner()
    c, _, _ = chat_send(settings, service(tmp_path, runner))
    try:
        a = c.app.state.approvals.list("pending")[0]
        c.post(f"/api/approvals/{a['id']}/reject", headers=H)
    finally:
        c.__exit__(None, None, None)
    assert runner.sent == []


def test_not_linked_means_no_proposal_and_a_clear_reason(settings, tmp_path):
    c, r, llm = chat_send(settings, service(tmp_path, FakeRunner(), linked=False))
    try:
        assert c.app.state.approvals.list("pending") == []
        tool_result = [m for m in llm.seen[1][0] if m["role"] == "tool"][-1]["result"]
        assert tool_result["ok"] is False and "not linked" in tool_result["error"]
    finally:
        c.__exit__(None, None, None)


def test_daily_cap_survives_a_restart(tmp_path):
    runner = FakeRunner()
    svc = service(tmp_path, runner, cap=2)
    svc.send("918096780999", "one")
    svc.send("918096780999", "two")
    again = service(tmp_path, runner, cap=2)  # a fresh service = JARVIS restarted
    assert "daily limit" in again.check_can_send()
    try:
        again.send("918096780999", "three")
        raise AssertionError("expected the cap to stop it")
    except WhatsAppError as e:
        assert "daily limit" in str(e)
    assert len(runner.sent) == 2


def test_logged_out_session_is_detected_and_reported(settings, tmp_path):
    svc = service(tmp_path, FakeRunner(send_error="NOT_LINKED"))
    c, _, _ = chat_send(settings, svc)
    try:
        a = c.app.state.approvals.list("pending")[0]
        c.post(f"/api/approvals/{a['id']}/approve", headers=H)
        rec = c.app.state.approvals.get(a["id"])
        assert rec["status"] == "failed" and "no longer linked" in rec["result"]["error"]
        assert not svc.linked()
    finally:
        c.__exit__(None, None, None)


def test_linking_shows_a_qr_then_becomes_linked(settings, tmp_path):
    runner = FakeRunner()
    svc = service(tmp_path, runner, linked=False)
    with TestClient(create_app(settings, whatsapp=svc)) as c:
        r = c.post("/api/whatsapp/link", headers=H).json()
        assert r["enabled"] and r["linking"]
        deadline = time.time() + 5
        while not c.get("/api/whatsapp", headers=H).json().get("qr") and time.time() < deadline:
            time.sleep(0.02)
        s = c.get("/api/whatsapp", headers=H).json()
        assert s["qr"].startswith("data:image/png;base64,") and not s["linked"]
        runner.release.set()  # scanned
        while c.get("/api/whatsapp", headers=H).json()["linking"] and time.time() < deadline:
            time.sleep(0.02)
        s = c.get("/api/whatsapp", headers=H).json()
        assert s["linked"] and s["linked_at"] and s["qr"] is None
        s = c.post("/api/whatsapp/unlink", headers=H).json()
        assert not s["linked"] and not svc.profile.exists()


def test_browser_worker_runs_jobs_in_order_and_closes_when_idle():
    from backend.tools.whatsapp_web import PlaywrightRunner

    r = PlaywrightRunner(idle=0.2)
    seen = []
    assert r._submit(lambda: seen.append(threading.get_ident()) or 1).result(5) == 1
    assert r._submit(lambda: seen.append(threading.get_ident()) or 2).result(5) == 2
    assert len(set(seen)) == 1  # one thread does all browser work
    with __import__("pytest").raises(WhatsAppError):
        r._submit(lambda: (_ for _ in ()).throw(WhatsAppError("x"))).result(5)
    deadline = time.time() + 3
    while r._queue is not None and time.time() < deadline:
        time.sleep(0.05)
    assert r._queue is None  # idle: worker (and its browser) gone; the next job starts a fresh one
    assert r._submit(lambda: 3).result(5) == 3
