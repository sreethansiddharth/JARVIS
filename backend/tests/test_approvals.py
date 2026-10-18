import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.api.ratelimit import RateLimiter
from backend.core.llm import LLMResponse, ToolCall

from .conftest import TOKEN
from .test_agent import FakeLLM, last_tool_result, log_text
from .test_sandbox import make_link

H = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def env(settings):
    with TestClient(create_app(settings, llm=FakeLLM([LLMResponse(text="ack")] * 50))) as c:
        yield c, c.app.state.approvals, settings.jarvis_workspace, settings


def pending_ids(c):
    return [a["id"] for a in c.get("/api/approvals", headers=H).json()["approvals"]]


def approve(c, i, **body):
    return c.post(f"/api/approvals/{i}/approve", json=body, headers=H)


def reject(c, i):
    return c.post(f"/api/approvals/{i}/reject", headers=H)


def propose(svc, tool, **args):
    r = svc.propose(tool, args)
    assert r["ok"], r
    return r["action_id"]


# ---- propose / approve / reject ----
def test_create_folder_is_pending_until_approved(env):
    c, svc, ws, _ = env
    i = propose(svc, "create_folder", path="test-project")
    assert not (ws / "test-project").exists()
    rec = c.get(f"/api/approvals/{i}", headers=H).json()
    assert rec["status"] == "pending" and rec["tier"] == 1 and rec["mode"] == "batch"
    assert str(ws / "test-project") in rec["summary"] and rec["paths"] == [str(ws / "test-project")]
    r = approve(c, i)
    assert r.status_code == 200 and r.json()["approval"]["status"] == "executed"
    assert (ws / "test-project").is_dir()


def test_reject_leaves_nothing(env):
    c, svc, ws, _ = env
    i = propose(svc, "create_folder", path="nope")
    r = reject(c, i)
    assert r.json()["approval"]["status"] == "rejected" and not (ws / "nope").exists()
    assert approve(c, i).status_code == 409  # cannot approve after rejecting


def test_cannot_approve_twice(env):
    c, svc, ws, _ = env
    i = propose(svc, "write_file", path="p/a.txt", content="one")
    assert approve(c, i).status_code == 200
    (ws / "p" / "a.txt").write_text("changed")
    assert approve(c, i).status_code == 409
    assert (ws / "p" / "a.txt").read_text() == "changed"


def test_write_file_runs_stored_args_and_shows_preview(env):
    c, svc, ws, _ = env
    content = "\n".join(f"line {n}" for n in range(100))
    i = propose(svc, "write_file", path="proj/big.txt", content=content)
    rec = c.get(f"/api/approvals/{i}", headers=H).json()
    assert rec["preview"].splitlines()[39] == "line 39" and "60 more lines" in rec["preview"]
    assert "100 lines" in rec["summary"] and rec["arguments"]["content"] == "[%d chars]" % len(content)
    approve(c, i)
    assert (ws / "proj" / "big.txt").read_text() == content  # full stored content, not the preview


def test_write_file_refuses_overwrite_without_flag(env):
    c, svc, ws, _ = env
    (ws / "p").mkdir()
    (ws / "p" / "a.txt").write_text("old")
    r = svc.propose("write_file", {"path": "p/a.txt", "content": "new"})
    assert r["ok"] is False and "overwrite" in r["error"]
    assert pending_ids(c) == [] and (ws / "p" / "a.txt").read_text() == "old"


def test_overwrite_is_tier2_with_diff(env):
    c, svc, ws, _ = env
    (ws / "p").mkdir()
    (ws / "p" / "a.txt").write_text("old\nsame\n")
    i = propose(svc, "write_file", path="p/a.txt", content="new\nsame\n", overwrite=True)
    rec = c.get(f"/api/approvals/{i}", headers=H).json()
    assert rec["tier"] == 2 and rec["mode"] == "batch" and "-old" in rec["preview"] and "+new" in rec["preview"]
    assert (ws / "p" / "a.txt").read_text() == "old\nsame\n"
    approve(c, i)
    assert (ws / "p" / "a.txt").read_text() == "new\nsame\n"


def test_binary_and_oversized_writes_rejected(env):
    _, svc, _, _ = env
    assert not svc.propose("write_file", {"path": "p/a.exe", "content": "x"})["ok"]
    assert not svc.propose("write_file", {"path": "p/a.txt", "content": "x" * 200_001})["ok"]


def test_move_and_rename_are_tier3_safe_and_work(env):
    c, svc, ws, _ = env
    (ws / "p").mkdir()
    (ws / "p" / "a.txt").write_text("a")
    m = propose(svc, "move_path", source="p/a.txt", destination="p/sub/a.txt")
    r = propose(svc, "rename_path", path="p/a.txt", new_name="b.txt")
    for i in (m, r):
        rec = c.get(f"/api/approvals/{i}", headers=H).json()
        assert (rec["tier"], rec["mode"]) == (3, "safe")
    approve(c, m)
    assert (ws / "p" / "sub" / "a.txt").exists() and not (ws / "p" / "a.txt").exists()
    # the rename's source is gone now: re-validation at execution refuses it
    assert approve(c, r).json()["approval"]["status"] == "failed"


@pytest.mark.parametrize("bad", ["../x", "a/b", "a\\b", "..", ".", "", "C:x"])
def test_rename_rejects_non_plain_names(env, bad):
    _, svc, ws, _ = env
    (ws / "p").mkdir()
    (ws / "p" / "a.txt").write_text("a")
    assert not svc.propose("rename_path", {"path": "p/a.txt", "new_name": bad})["ok"]


# ---- delete ----
def test_delete_requires_exact_name(env):
    c, svc, ws, _ = env
    (ws / "p").mkdir()
    (ws / "p" / "victim.txt").write_text("x")
    i = propose(svc, "delete_path", path="p/victim.txt")
    rec = c.get(f"/api/approvals/{i}", headers=H).json()
    assert rec["requires_confirmation"] and rec["confirm_target"] == "victim.txt"
    assert (rec["tier"], rec["mode"]) == (3, "safe")
    for body in ({}, {"confirm_name": ""}, {"confirm_name": "Victim.txt"}, {"confirm_name": "wrong"}):
        assert approve(c, i, **body).status_code == 400
    assert (ws / "p" / "victim.txt").exists() and pending_ids(c) == [i]
    assert approve(c, i, confirm_name="victim.txt").json()["approval"]["status"] == "executed"
    assert not (ws / "p" / "victim.txt").exists()


def test_delete_folder_and_workspace_root_guard(env):
    c, svc, ws, _ = env
    (ws / "p" / "sub").mkdir(parents=True)
    (ws / "p" / "sub" / "f.txt").write_text("x")
    i = propose(svc, "delete_path", path="p")
    assert "1 files" in c.get(f"/api/approvals/{i}", headers=H).json()["summary"]
    approve(c, i, confirm_name="p")
    assert not (ws / "p").exists()
    assert not svc.propose("delete_path", {"path": "."})["ok"]


# ---- re-validation at execution time ----
def test_target_replaced_by_escaping_link_is_refused(env, tmp_path):
    c, svc, ws, _ = env
    (ws / "proj").mkdir()
    i = propose(svc, "write_file", path="proj/link/f.txt", content="payload")
    outside = tmp_path / "outside"
    outside.mkdir()
    make_link(ws / "proj" / "link", outside)
    r = approve(c, i).json()["approval"]
    assert r["status"] == "failed"
    assert not (outside / "f.txt").exists()
    assert "sandbox_refused" in log_text(env[3])


def test_target_created_between_proposal_and_approval_is_refused(env):
    c, svc, ws, _ = env
    i = propose(svc, "write_file", path="proj/new.txt", content="mine")
    (ws / "proj").mkdir()
    (ws / "proj" / "new.txt").write_text("theirs")
    assert approve(c, i).json()["approval"]["status"] == "failed"
    assert (ws / "proj" / "new.txt").read_text() == "theirs"


def test_redirect_to_other_location_inside_workspace_is_refused(env):
    c, svc, ws, _ = env
    (ws / "proj" / "real_a").mkdir(parents=True)
    (ws / "proj" / "real_b").mkdir()
    i = propose(svc, "write_file", path="proj/link/f.txt", content="x")
    make_link(ws / "proj" / "link", ws / "proj" / "real_b")
    r = approve(c, i).json()["approval"]
    assert r["status"] == "failed" and "changed" in r["result"]["error"]
    assert not (ws / "proj" / "real_b" / "f.txt").exists()


# ---- expiry / restart ----
def _age(settings, action_id, hours):
    con = sqlite3.connect(settings.jarvis_db_path)
    con.execute("UPDATE pending_actions SET created_at=? WHERE id=?",
                ((datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(), action_id))
    con.commit()
    con.close()


def test_expired_action_cannot_be_approved(env):
    c, svc, ws, settings = env
    i = propose(svc, "create_folder", path="late")
    _age(settings, i, 25)
    assert approve(c, i).status_code == 410
    assert not (ws / "late").exists()
    assert c.get(f"/api/approvals/{i}", headers=H).json()["status"] == "expired"
    assert "action_expired" in log_text(settings)
    assert pending_ids(c) == []


def test_fresh_action_within_24h_still_approvable(env):
    c, svc, _, settings = env
    i = propose(svc, "create_folder", path="ontime")
    _age(settings, i, 23)
    assert approve(c, i).status_code == 200


def test_pending_actions_survive_restart(settings):
    with TestClient(create_app(settings, llm=FakeLLM())) as c1:
        i = propose(c1.app.state.approvals, "create_folder", path="persist")
    with TestClient(create_app(settings, llm=FakeLLM([LLMResponse(text="ok")]))) as c2:
        assert pending_ids(c2) == [i]
        assert approve(c2, i).status_code == 200
    assert (settings.jarvis_workspace / "persist").is_dir()


# ---- logging ----
def test_activity_log_shows_full_lifecycle(env):
    c, svc, _, settings = env
    a = propose(svc, "create_folder", path="one")
    b = propose(svc, "create_folder", path="two")
    approve(c, a)
    reject(c, b)
    types = [e["type"] for e in c.get("/api/activity?limit=100", headers=H).json()["entries"]][::-1]
    assert types.index("action_proposed") < types.index("action_approved") < types.index("action_executed")
    assert "action_rejected" in types
    entries = [json.loads(line) for line in log_text(settings).splitlines()]
    prop = next(e for e in entries if e["type"] == "action_proposed")
    assert prop["data"]["tier"] == 1 and prop["data"]["mode"] == "batch"
    assert next(e for e in entries if e["type"] == "action_approved")["data"]["tier"] == 1


def test_failed_execution_is_logged_as_failed(env):
    c, svc, ws, settings = env
    i = propose(svc, "create_folder", path="dup")
    (ws / "dup").mkdir()
    assert approve(c, i).json()["approval"]["status"] == "failed"
    assert "action_failed" in log_text(settings)


def test_file_contents_never_logged(env):
    c, svc, _, settings = env
    marker = "UNIQUE_BODY_MARKER_" + "z" * 300
    i = propose(svc, "write_file", path="proj/x.txt", content=marker)
    approve(c, i)
    assert "UNIQUE_BODY_MARKER" not in log_text(settings)


# ---- tiers via the full path ----
def test_model_cannot_lower_tier_through_arguments(env):
    c, svc, _, _ = env
    r = svc.propose("write_file", {"path": "proj/.env", "content": "A=1", "tier": 1, "mode": "batch"})
    assert r["tier"] == 3 and r["mode"] == "safe"


def test_sensitive_content_and_sensitive_folder_are_safe_mode(env):
    c, svc, ws, _ = env
    r = svc.propose("write_file", {"path": "proj/k.txt", "content": "AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKE12345"})
    assert (r["tier"], r["mode"]) == (3, "safe")
    assert c.post("/api/settings/sensitive-folders", json={"path": "taxes"}, headers=H).status_code == 200
    assert svc.propose("create_folder", {"path": "taxes/2025"})["tier"] == 3
    assert svc.propose("create_folder", {"path": "fun/2025"})["tier"] == 1
    assert c.post("/api/settings/sensitive-folders", json={"path": "../x"}, headers=H).status_code == 400
    c.request("DELETE", "/api/settings/sensitive-folders", json={"path": "taxes"}, headers=H)
    assert svc.propose("create_folder", {"path": "taxes/2026"})["tier"] == 1


# ---- batch mode ----
def test_batch_approves_group_in_one_call(env):
    c, svc, ws, _ = env
    ids = [propose(svc, "write_file", path="app/a.py", content="a = 1"),
           propose(svc, "create_folder", path="app/tests"),
           propose(svc, "write_file", path="app/tests/t.py", content="t = 1")]
    r = c.post("/api/approvals/batch/approve", json={"ids": ids}, headers=H)
    assert r.status_code == 200 and [a["status"] for a in r.json()["approvals"]] == ["executed"] * 3
    assert (ws / "app" / "a.py").exists() and (ws / "app" / "tests" / "t.py").exists()


def test_batch_rejects_safe_mode_mixed_projects_and_oversize(env):
    c, svc, ws, _ = env
    (ws / "app").mkdir()
    (ws / "app" / "x.txt").write_text("x")
    t1 = propose(svc, "write_file", path="app/a.py", content="a")
    t3 = propose(svc, "rename_path", path="app/x.txt", new_name="y.txt")
    other = propose(svc, "write_file", path="other/a.py", content="a")
    assert c.post("/api/approvals/batch/approve", json={"ids": [t1, t3]}, headers=H).status_code == 400
    assert c.post("/api/approvals/batch/approve", json={"ids": [t1, other]}, headers=H).status_code == 400
    assert c.post("/api/approvals/batch/approve", json={"ids": [t1, t1]}, headers=H).status_code == 400
    assert c.post("/api/approvals/batch/approve", json={"ids": [f"i{n}" for n in range(51)]}, headers=H).status_code in (400, 422)
    assert not (ws / "app" / "a.py").exists()  # a refused batch runs nothing


# ---- guards ----
def test_approval_endpoints_are_rate_limited(env):
    c, _, _, _ = env
    c.app.state.approval_limiter = RateLimiter(3, 60)
    codes = [reject(c, "nope").status_code for _ in range(5)]
    assert codes == [404, 404, 404, 429, 429]


def test_approvals_require_auth(env):
    c, svc, _, _ = env
    i = propose(svc, "create_folder", path="auth")
    assert c.get("/api/approvals").status_code == 401
    assert c.post(f"/api/approvals/{i}/approve").status_code == 401


def test_approval_system_error_fails_closed(env, monkeypatch):
    c, svc, ws, _ = env
    i = propose(svc, "create_folder", path="closed")
    monkeypatch.setattr(svc.registry, "run_approved", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert approve(c, i).json()["approval"]["status"] == "failed"
    assert not (ws / "closed").exists()
    monkeypatch.setattr(svc, "expire_stale", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert approve(c, i).status_code == 500


# ---- agent integration ----
def test_chat_write_request_creates_pending_not_folder(settings):
    llm = FakeLLM([
        LLMResponse(calls=[ToolCall("create_folder", {"path": "test-project"})]),
        lambda m: LLMResponse(text="Proposed. " + last_tool_result(m)["status"]),
    ])
    with TestClient(create_app(settings, llm=llm)) as c:
        r = c.post("/api/chat", json={"message": "create a folder called test-project"}, headers=H).json()
        assert r["tool_calls"][0]["action_id"] and "awaiting_approval" in r["reply"]
        assert not (settings.jarvis_workspace / "test-project").exists()
        assert len(pending_ids(c)) == 1


def test_decision_is_reported_back_to_the_model(settings):
    seen = []
    llm = FakeLLM([
        LLMResponse(calls=[ToolCall("create_folder", {"path": "alpha"}), ToolCall("create_folder", {"path": "beta"})]),
        LLMResponse(text="proposed both"),
        lambda m: (seen.append(m[-1]["text"]) or LLMResponse(text="Done, alpha exists.")),
        lambda m: (seen.append(m[-1]["text"]) or LLMResponse(text="Okay, skipping beta.")),
    ])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.post("/api/chat", json={"message": "make alpha and beta"}, headers=H)
        a, b = pending_ids(c)
        r1 = approve(c, a).json()
        r2 = reject(c, b).json()
        hist = c.get("/api/chat/history", headers=H).json()["messages"]
    assert r1["assistant_reply"] == "Done, alpha exists." and r2["assistant_reply"] == "Okay, skipping beta."
    assert seen[0].startswith("[System notice]") and "executed successfully" in seen[0]
    assert "REJECTED" in seen[1]
    assert any(h["role"] == "event" for h in hist)


def test_agent_logs_do_not_contain_proposed_file_content(settings):
    secret_body = "BODY_" + "q" * 400
    llm = FakeLLM([LLMResponse(calls=[ToolCall("write_file", {"path": "p/a.txt", "content": secret_body})]),
                   LLMResponse(text="proposed")])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.post("/api/chat", json={"message": "write it"}, headers=H)
    assert "BODY_qqq" not in log_text(settings)
