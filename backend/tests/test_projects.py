import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.llm import LLMResponse, ToolCall
from backend.tools import projects
from backend.tools.registry import ToolContext

from .conftest import TOKEN
from .test_agent import FakeLLM, last_tool_result
from .test_approvals import approve, pending_ids

H = {"Authorization": f"Bearer {TOKEN}"}

EXPECTED = {
    "python-basic": {".gitignore", "README.md", "requirements.txt", "src/__init__.py", "src/main.py",
                     "tests/test_main.py"},
    "report": {"report.md", "figures/.gitkeep"},
    "web-basic": {"index.html", "style.css", "script.js"},
}


@pytest.fixture
def env(settings):
    with TestClient(create_app(settings, llm=FakeLLM([LLMResponse(text="ack")] * 50))) as c:
        yield c, c.app.state.approvals, settings.jarvis_workspace, settings


def tree(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


# ---------------- templates ----------------
@pytest.mark.parametrize("template", sorted(EXPECTED))
def test_template_files_match_the_spec(template):
    assert set(projects.load_template(template)) == EXPECTED[template]


@pytest.mark.parametrize("template", sorted(EXPECTED))
def test_no_unfilled_placeholders_and_name_is_substituted(template):
    for rel, text in projects.render(projects.load_template(template), "agri-ai").items():
        assert "{{" not in text, rel
    joined = "".join(projects.render(projects.load_template(template), "agri-ai").values())
    assert "agri-ai" in joined


def test_python_requirements_are_pinned():
    for line in projects.load_template("python-basic")["requirements.txt"].splitlines():
        if line.strip() and not line.startswith("#"):
            assert "==" in line, f"unpinned dependency: {line}"


def test_generated_python_project_passes_its_own_tests(env, tmp_path):
    c, svc, ws, _ = env
    r = svc.propose("create_project", {"name": "selftest", "template": "python-basic"})
    approve(c, r["action_id"])
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=ws / "selftest",
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr


# ---------------- create_project via approvals ----------------
@pytest.mark.parametrize("template", sorted(EXPECTED))
def test_create_project_lists_every_file_then_creates_exactly_those(env, template):
    c, svc, ws, _ = env
    r = svc.propose("create_project", {"name": "agri-ai", "template": template})
    assert r["ok"] and (r["tier"], r["mode"]) == (1, "batch")
    assert not (ws / "agri-ai").exists()  # nothing before approval
    rec = c.get(f"/api/approvals/{r['action_id']}", headers=H).json()
    listed = {Path(p).relative_to(ws / "agri-ai").as_posix() for p in rec["paths"][1:]}
    assert listed == EXPECTED[template]
    assert rec["paths"][0] == str(ws / "agri-ai")
    for rel in EXPECTED[template]:
        assert Path(rel).name in rec["preview"]  # the tree shows every file too
    assert f"{len(EXPECTED[template])} files" in rec["summary"]
    assert approve(c, r["action_id"]).json()["approval"]["status"] == "executed"
    assert tree(ws / "agri-ai") == EXPECTED[template]  # exactly the listed files, nothing more


def test_python_project_scenario_through_the_agent(settings):
    """'Set up a Python project called agri-ai' proposes create_project listing every file."""
    llm = FakeLLM([LLMResponse(calls=[ToolCall("create_project", {"name": "agri-ai", "template": "python-basic"})]),
                   lambda m: LLMResponse(text="Proposed: " + last_tool_result(m)["summary"])])
    with TestClient(create_app(settings, llm=llm)) as c:
        r = c.post("/api/chat", json={"message": "Set up a Python project called agri-ai"}, headers=H).json()
        assert r["tool_calls"][0]["name"] == "create_project" and r["tool_calls"][0]["action_id"]
        assert not (settings.jarvis_workspace / "agri-ai").exists()
        rec = c.get("/api/approvals", headers=H).json()["approvals"][0]
        assert len(rec["paths"]) == 1 + len(EXPECTED["python-basic"])
        assert c.post(f"/api/approvals/{rec['id']}/approve", json={}, headers=H).status_code == 200
    assert tree(settings.jarvis_workspace / "agri-ai") == EXPECTED["python-basic"]


@pytest.mark.parametrize("name", ["", "../evil", "a/b", "a\\b", ".git", ".gitx", "data", "Memory", "CON", "nul", "com1",
                                  "-rf", "has space", "x" * 65, "trailing.", "C:\\x", "..", ".", "a:b"])
def test_bad_project_names_are_refused(env, name):
    c, svc, ws, _ = env
    r = svc.propose("create_project", {"name": name, "template": "report"})
    assert r["ok"] is False and pending_ids(c) == []


def test_unknown_template_and_existing_project_are_refused(env):
    c, svc, ws, _ = env
    assert svc.propose("create_project", {"name": "p", "template": "rust-cli"})["ok"] is False
    (ws / "taken").mkdir()
    assert "already exists" in svc.propose("create_project", {"name": "taken", "template": "report"})["error"]


def test_project_created_by_someone_else_before_approval_is_not_overwritten(env):
    c, svc, ws, _ = env
    r = svc.propose("create_project", {"name": "race", "template": "web-basic"})
    (ws / "race").mkdir()
    (ws / "race" / "index.html").write_text("MINE")
    assert approve(c, r["action_id"]).json()["approval"]["status"] == "failed"
    assert (ws / "race" / "index.html").read_text() == "MINE"


def test_failed_creation_leaves_nothing_behind(env, monkeypatch):
    c, svc, ws, _ = env
    r = svc.propose("create_project", {"name": "halfway", "template": "python-basic"})
    real = Path.write_bytes
    calls = {"n": 0}

    def flaky(self, data):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk full")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", flaky)
    out = approve(c, r["action_id"]).json()["approval"]
    assert out["status"] == "failed" and "nothing was left behind" in out["result"]["error"]
    assert not (ws / "halfway").exists()


def test_project_name_cannot_be_nested_or_escape(env):
    c, svc, ws, _ = env
    for name in ("sub/proj", "..\\proj", str(ws.parent / "outside")):
        assert svc.propose("create_project", {"name": name, "template": "report"})["ok"] is False


# ---------------- draft_report ----------------
SECTIONS = [{"heading": "Introduction", "body": "Why this matters."}, {"heading": "Method", "body": "How we did it."}]


def test_draft_report_previews_then_writes_markdown(env):
    c, svc, ws, _ = env
    (ws / "proj").mkdir()
    r = svc.propose("draft_report", {"path": "proj/report.md", "title": "My  Report", "sections": SECTIONS})
    assert r["ok"] and (r["tier"], r["mode"]) == (1, "batch")
    assert not (ws / "proj" / "report.md").exists()
    rec = c.get(f"/api/approvals/{r['action_id']}", headers=H).json()
    assert rec["preview"].startswith("# My Report") and "## Introduction" in rec["preview"]
    assert "2 sections" in rec["summary"] and rec["paths"] == [str(ws / "proj" / "report.md")]
    approve(c, r["action_id"])
    text = (ws / "proj" / "report.md").read_text()
    assert text == "# My Report\n\n## Introduction\n\nWhy this matters.\n\n## Method\n\nHow we did it.\n"


def test_draft_report_preview_is_capped_at_40_lines(env):
    c, svc, ws, _ = env
    secs = [{"heading": f"S{i}", "body": "text"} for i in range(30)]
    r = svc.propose("draft_report", {"path": "proj/long.md", "title": "Long", "sections": secs})
    prev = c.get(f"/api/approvals/{r['action_id']}", headers=H).json()["preview"]
    assert prev.count("\n") <= 41 and "more lines" in prev


@pytest.mark.parametrize("args", [
    {"path": "proj/r.txt", "title": "t", "sections": SECTIONS},          # not .md
    {"path": "proj/r.md", "title": "   ", "sections": SECTIONS},          # empty title
    {"path": "proj/r.md", "title": "t", "sections": []},                  # no sections
    {"path": "proj/r.md", "title": "t", "sections": [{"heading": "  ", "body": "b"}]},
    {"path": "proj/r.md", "title": "t", "sections": [{"heading": "h"}]},  # missing body
    {"path": "../r.md", "title": "t", "sections": SECTIONS},              # escapes the sandbox
    {"path": "proj/r.md", "title": "t", "sections": [{"heading": "h", "body": "x" * 20_001}]},
])
def test_draft_report_rejects_bad_input(env, args):
    c, svc, ws, _ = env
    assert svc.propose("draft_report", args)["ok"] is False and pending_ids(c) == []


def test_draft_report_never_overwrites(env):
    c, svc, ws, _ = env
    (ws / "proj").mkdir()
    (ws / "proj" / "r.md").write_text("precious")
    assert "already exists" in svc.propose("draft_report", {"path": "proj/r.md", "title": "t", "sections": SECTIONS})["error"]
    assert (ws / "proj" / "r.md").read_text() == "precious"


def test_draft_report_in_workspace_root_or_with_secrets_is_tier3(env):
    c, svc, ws, _ = env
    assert svc.propose("draft_report", {"path": "loose.md", "title": "t", "sections": SECTIONS})["tier"] == 3
    secs = [{"heading": "Keys", "body": "api_key = abcd1234efgh"}]
    r = svc.propose("draft_report", {"path": "proj/k.md", "title": "t", "sections": secs})
    assert (r["tier"], r["mode"]) == (3, "safe")


# ---------------- code-file limits (R0.7.5) ----------------
def test_write_file_enforces_size_limit_and_binary_extensions(env):
    c, svc, ws, _ = env
    assert svc.propose("write_file", {"path": "proj/ok.py", "content": "x" * 200_000})["ok"] is True
    assert svc.propose("write_file", {"path": "proj/big.py", "content": "x" * 200_001})["ok"] is False
    for ext in (".exe", ".dll", ".png", ".zip", ".pdf", ".pyc"):
        assert svc.propose("write_file", {"path": f"proj/f{ext}", "content": "x"})["ok"] is False


def test_tool_context_is_unchanged_by_templates_being_read_only(tmp_path):
    before = {p.relative_to(projects.TEMPLATES_DIR).as_posix() for p in projects.TEMPLATES_DIR.rglob("*") if p.is_file()}
    ctx = ToolContext(tmp_path, None)
    projects.prepare_create_project(ctx, "x", "python-basic")  # preparing never writes anywhere
    after = {p.relative_to(projects.TEMPLATES_DIR).as_posix() for p in projects.TEMPLATES_DIR.rglob("*") if p.is_file()}
    assert before == after and not (tmp_path / "x").exists()
