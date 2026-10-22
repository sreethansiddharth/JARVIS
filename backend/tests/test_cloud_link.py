"""v1.5 Cloud + laptop: a real cloud server (uvicorn on a free port) and a real laptop app linked over WebSocket."""
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from backend.api.auth import hash_token
from backend.api.main import create_app
from backend.core.approvals import ApprovalError, _basename
from backend.core.config import ConfigError, Settings

from .conftest import TOKEN

LINK = "link-secret-for-pytest-0123456789abcdefghij"
H = {"Authorization": f"Bearer {TOKEN}"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(cond, timeout=15.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def cloud_settings(tmp_path, **kw):
    (tmp_path / "cloud-ws").mkdir(exist_ok=True)
    return Settings(_env_file=None, jarvis_token_hash=hash_token(TOKEN), jarvis_workspace=tmp_path / "cloud-ws",
                    jarvis_log_dir=tmp_path / "cloud-logs", jarvis_db_path=tmp_path / "cloud" / "jarvis.db",
                    jarvis_role="cloud", jarvis_link_token_hash=hash_token(LINK), **kw)


def laptop_settings(tmp_path, url, token=LINK):
    (tmp_path / "laptop-ws").mkdir(exist_ok=True)
    return Settings(_env_file=None, jarvis_token_hash=hash_token(TOKEN), jarvis_workspace=tmp_path / "laptop-ws",
                    jarvis_log_dir=tmp_path / "laptop-logs", jarvis_db_path=tmp_path / "laptop" / "jarvis.db",
                    jarvis_cloud_url=url, jarvis_link_token=token)


@pytest.fixture
def cloud(tmp_path):
    app = create_app(cloud_settings(tmp_path))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    assert wait_for(lambda: server.started)
    yield app, f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(10)


def laptop(tmp_path, url, token=LINK):
    return TestClient(create_app(laptop_settings(tmp_path, url, token)))


def status(url):
    return httpx.get(url + "/api/status", headers=H).json()


def test_laptop_links_and_runs_an_approved_change(tmp_path, cloud):
    app, url = cloud
    with laptop(tmp_path, url) as lap:
        assert wait_for(lambda: status(url)["laptop"]["connected"])
        assert lap.get("/api/status", headers=H).json()["cloud_link"]["connected"]
        svc = app.state.approvals
        r = svc.propose("create_folder", {"path": "notes"})
        assert r["status"] == "awaiting_approval" and r["tier"] in (1, 2), r
        assert not (tmp_path / "laptop-ws" / "notes").exists()  # nothing happens before approval
        rec = httpx.post(f"{url}/api/approvals/{r['action_id']}/approve", headers=H, json={}).json()["approval"]
        assert rec["status"] == "executed", rec
        assert (tmp_path / "laptop-ws" / "notes").is_dir()
        assert not (tmp_path / "cloud-ws" / "notes").exists()


def test_reads_run_on_the_laptop_and_cloud_tools_stay_in_the_cloud(tmp_path, cloud):
    app, url = cloud
    (tmp_path / "laptop-ws").mkdir()
    (tmp_path / "laptop-ws" / "hello.txt").write_text("from the laptop", encoding="utf-8")
    reg, ctx = app.state.approvals.registry, app.state.approvals.ctx
    assert reg.needs_laptop("read_file") and not reg.needs_laptop("web_search") and not reg.needs_laptop("remember")
    assert "offline" in reg.execute("read_file", {"path": "hello.txt"}, ctx)["error"]
    with laptop(tmp_path, url):
        assert wait_for(lambda: reg.laptop_online())
        assert "from the laptop" in str(reg.execute("read_file", {"path": "hello.txt"}, ctx))
        assert reg.execute("read_file", {"path": "../escape.txt"}, ctx)["ok"] is False  # the laptop's sandbox decides
        assert reg.execute("get_current_time", {}, ctx)["ok"]


def test_changes_asked_while_offline_are_queued_then_proposed(tmp_path, cloud):
    app, url = cloud
    svc = app.state.approvals
    r = svc.propose("create_folder", {"path": "later"})
    assert r["status"] == "queued_for_laptop", r
    assert svc.list("pending") == []
    assert status(url)["laptop"]["queued"] == 1
    bad = svc.propose("create_folder", {"nope": 1})
    assert bad["ok"] is False  # schema-checked before queueing
    with laptop(tmp_path, url):
        assert wait_for(lambda: len(svc.list("pending")) == 1)
        assert status(url)["laptop"]["queued"] == 0
        assert not (tmp_path / "laptop-ws" / "later").exists()  # proposed, NOT run: it still needs approval
        aid = svc.list("pending")[0]["id"]
        assert svc.approve(aid)["status"] == "executed"
        assert (tmp_path / "laptop-ws" / "later").is_dir()


def test_approving_while_the_laptop_is_offline_is_refused_and_stays_pending(tmp_path, cloud):
    app, url = cloud
    svc = app.state.approvals
    with laptop(tmp_path, url):
        assert wait_for(lambda: svc.registry.laptop_online())
        aid = svc.propose("create_folder", {"path": "x"})["action_id"]
    assert wait_for(lambda: not svc.registry.laptop_online())
    with pytest.raises(ApprovalError) as e:
        svc.approve(aid)
    assert e.value.status == 503
    assert svc.get(aid)["status"] == "pending"


def test_delete_needs_the_typed_name_across_the_link(tmp_path, cloud):
    app, url = cloud
    svc = app.state.approvals
    (tmp_path / "laptop-ws").mkdir()
    (tmp_path / "laptop-ws" / "old.txt").write_text("x", encoding="utf-8")
    with laptop(tmp_path, url):
        assert wait_for(lambda: svc.registry.laptop_online())
        r = svc.propose("delete_path", {"path": "old.txt"})
        assert r["tier"] == 3 and r["mode"] == "safe"
        assert svc.get(r["action_id"])["confirm_target"] == "old.txt"
        with pytest.raises(ApprovalError):
            svc.approve(r["action_id"], confirm_name="wrong")
        assert svc.approve(r["action_id"], confirm_name="old.txt")["status"] == "executed"
        assert not (tmp_path / "laptop-ws" / "old.txt").exists()


def test_sensitive_folders_from_the_cloud_raise_the_tier_on_the_laptop(tmp_path, cloud):
    app, url = cloud
    svc = app.state.approvals
    with laptop(tmp_path, url):
        assert wait_for(lambda: svc.registry.laptop_online())
        r = httpx.post(url + "/api/settings/sensitive-folders", headers=H, json={"path": "secret"})
        assert r.status_code == 200, r.text
        assert str(tmp_path / "laptop-ws" / "secret") == r.json()["folder"]
        assert svc.propose("create_folder", {"path": "secret/inner"})["tier"] == 3


def test_wrong_link_secret_is_rejected_and_logged(tmp_path, cloud):
    app, url = cloud
    with laptop(tmp_path, url, token="wrong-secret-wrong-secret-wrong-secret-xx") as lap:
        assert wait_for(lambda: lap.app.state.cloud_link.last_error is not None)
        assert "rejected" in lap.app.state.cloud_link.last_error
        assert not app.state.link.connected
    assert any(e["type"] == "auth_failed" and e["data"].get("path") == "/ws/laptop"
               for e in app.state.logger.recent(50))


def test_project_builder_and_wake_word_are_off_in_the_cloud(tmp_path, cloud):
    app, _ = cloud
    assert app.state.builder is None and app.state.wake is None and app.state.whatsapp is None


def test_basename_handles_windows_paths_on_linux():
    assert _basename(r"C:\Users\me\agent-workspace\old.txt") == "old.txt"
    assert _basename("/opt/x/y/") == "y"


def test_config_rules(tmp_path):
    with pytest.raises(Exception):
        cloud_settings(tmp_path, jarvis_link_token_hash="")
    with pytest.raises(Exception):
        laptop_settings(tmp_path, "http://example.com")  # plain http only to this PC
    with pytest.raises(Exception):
        laptop_settings(tmp_path, "https://cloud.example.ts.net", token="short")
    assert laptop_settings(tmp_path, "https://cloud.example.ts.net/").jarvis_cloud_url == "https://cloud.example.ts.net"
    assert ConfigError
