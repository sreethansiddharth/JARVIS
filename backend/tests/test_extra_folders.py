"""Folders outside the workspace the owner allowed (JARVIS_EXTRA_FOLDERS), e.g. Downloads."""
import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.llm import LLMResponse, ToolCall
from backend.security.sandbox import SandboxError, resolve_user_path

from .conftest import TOKEN
from .test_agent import FakeLLM

H = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def dirs(tmp_path):
    ws, dl, other = tmp_path / "ws", tmp_path / "Downloads", tmp_path / "Secret"
    for d in (ws, dl, other, dl / "jarvis"):
        d.mkdir()
    return ws, dl, other


def test_full_paths_inside_an_allowed_folder_resolve(dirs):
    ws, dl, _ = dirs
    assert resolve_user_path(str(dl / "Sreethan"), ws, [dl]) == (dl / "Sreethan").resolve()
    assert resolve_user_path("notes/a.txt", ws, [dl]) == (ws / "notes/a.txt").resolve()  # relative = workspace


@pytest.mark.parametrize("bad", ["Secret/x", "Downloads/../Secret/x"])
def test_other_folders_and_traversal_are_refused(dirs, bad):
    ws, dl, other = dirs
    with pytest.raises(SandboxError):
        resolve_user_path(str(dl.parent / bad), ws, [dl])


def test_jarvis_own_folder_is_refused_even_inside_an_allowed_folder(dirs):
    ws, dl, _ = dirs
    with pytest.raises(SandboxError, match="own code"):
        resolve_user_path(str(dl / "jarvis" / ".env"), ws, [dl], blocked=[dl / "jarvis"])


def test_creating_a_folder_in_downloads_needs_its_own_approval(settings, dirs):
    _, dl, _ = dirs
    settings.jarvis_extra_folders = str(dl)
    target = dl / "Sreethan"
    llm = FakeLLM([LLMResponse(calls=[ToolCall("create_folder", {"path": str(target)})]),
                   LLMResponse(text="I proposed creating it; tap Approve."),
                   LLMResponse(text="Created.")])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.post("/api/chat", json={"message": "create folder Sreethan in my Downloads"}, headers=H)
        assert str(dl) in llm.seen[0][2]  # the model is told which folders it may use
        [a] = c.app.state.approvals.list("pending")
        assert a["tool"] == "create_folder" and a["tier"] == 3 and a["mode"] == "safe"
        assert not target.exists()  # nothing happens before Approve
        assert c.post(f"/api/approvals/{a['id']}/approve", headers=H).status_code == 200
    assert target.is_dir()


def test_without_the_setting_downloads_is_refused(settings, dirs):
    _, dl, _ = dirs
    llm = FakeLLM([LLMResponse(calls=[ToolCall("create_folder", {"path": str(dl / "x")})]),
                   lambda m: LLMResponse(text=str(m[-1]["result"]))])
    with TestClient(create_app(settings, llm=llm)) as c:
        reply = c.post("/api/chat", json={"message": "x"}, headers=H).json()["reply"]
        assert c.app.state.approvals.list("pending") == []
    assert "outside" in reply and not (dl / "x").exists()
