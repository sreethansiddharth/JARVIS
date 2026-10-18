import inspect
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import backend.tools.git_tools as gt
from backend.api.main import create_app
from backend.core.llm import LLMResponse, ToolCall
from backend.security.policy import classify
from backend.security.sandbox import SandboxError
from backend.tools.registry import ToolContext, build_default_registry

from .conftest import TOKEN
from .test_agent import FakeLLM, last_tool_result
from .test_approvals import approve, pending_ids

H = {"Authorization": f"Bearer {TOKEN}"}

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


@pytest.fixture(autouse=True)
def isolated_git_config(monkeypatch, tmp_path):
    """No user/system git config, so results do not depend on this machine's identity or settings."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def env(settings):
    with TestClient(create_app(settings, llm=FakeLLM([LLMResponse(text="ack")] * 50))) as c:
        yield c, c.app.state.approvals, settings.jarvis_workspace, settings


@pytest.fixture
def ctx(settings):
    class L:
        def log(self, *a, **k):
            pass

    settings.jarvis_workspace.mkdir(exist_ok=True)
    return ToolContext(settings.jarvis_workspace, L())


def plain_git(repo, *args):
    """Unprotected git, for setting up fixtures and for the 'control' experiments."""
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True,
                          env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})


def make_repo(ws, name="proj", files=None):
    d = ws / name
    d.mkdir(parents=True, exist_ok=True)
    for rel, text in (files or {"README.md": "# hi\n"}).items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text)
    assert plain_git(d, "init", "-b", "main").returncode == 0
    return d


def propose(svc, tool, **args):
    r = svc.propose(tool, args)
    assert r["ok"], r
    return r["action_id"]


# ---------------- the command wrapper ----------------
def test_wrapper_uses_argument_lists_and_never_a_shell(monkeypatch, ctx):
    d = make_repo(ctx.workspace)  # set up BEFORE spying: subprocess is one shared module
    seen = []
    real = subprocess.run

    def spy(cmd, **kw):
        seen.append((cmd, kw))
        return real(cmd, **kw)

    monkeypatch.setattr(gt.subprocess, "run", spy)
    gt.git_status(ctx, "proj")
    assert seen
    for cmd, kw in seen:
        assert isinstance(cmd, list) and all(isinstance(a, str) for a in cmd)
        assert kw.get("shell") is False
        assert kw["stdin"] == subprocess.DEVNULL and kw["timeout"] <= 60
        assert Path(kw["cwd"]).resolve() == d.resolve()
        assert any(a.startswith("core.hooksPath=") for a in cmd) and "core.fsmonitor=false" in cmd
        assert "--literal-pathspecs" in cmd
    assert "shell=True" not in inspect.getsource(gt)


def test_wrapper_environment_is_sanitised(monkeypatch, ctx):
    monkeypatch.setenv("GIT_DIR", "C:/elsewhere")
    monkeypatch.setenv("GIT_WORK_TREE", "C:/elsewhere")
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "evil")
    env = gt._git_env(ctx.workspace)
    assert not {"GIT_DIR", "GIT_WORK_TREE", "GIT_EXTERNAL_DIFF"} & set(env)
    assert env["GIT_CEILING_DIRECTORIES"] == str(ctx.workspace.resolve().parent)
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_EDITOR"] == "true"
    assert env.get("GIT_CONFIG_NOSYSTEM") == "1"  # deliberate allow-listed pass-through


@pytest.mark.parametrize("sub", ["push", "pull", "fetch", "clone", "remote", "reset", "checkout", "rm", "gc", ""])
def test_only_allowlisted_subcommands_run(ctx, sub):
    d = make_repo(ctx.workspace)
    with pytest.raises(Exception, match="not an allowed"):
        gt.run_git(ctx.workspace, d, [sub] if sub else [])


def test_config_is_read_only(ctx):
    d = make_repo(ctx.workspace)
    with pytest.raises(Exception, match="Only reading"):
        gt.run_git(ctx.workspace, d, ["config", "core.hooksPath", "/tmp/evil"])
    gt.run_git(ctx.workspace, d, ["config", "--get", "core.bare"])


def test_no_git_push_tool_exists():
    names = {t.name for t in build_default_registry().all()}
    assert not any("push" in n for n in names)
    assert {"git_status", "git_init", "git_add", "git_commit"} <= names


def test_git_never_runs_outside_the_workspace(ctx, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    plain_git(outside, "init")
    with pytest.raises(SandboxError):
        gt.run_git(ctx.workspace, outside, ["status"])
    for bad in ("../outside", str(outside), "C:\\Windows", "..\\.."):
        r = build_default_registry().execute("git_status", {"path": bad}, ctx)
        assert r["ok"] is False and "andbox" in r["error"]
    for tool, args in (("git_init", {"path": str(outside)}), ("git_add", {"path": str(outside), "files": ["."]}),
                       ("git_commit", {"path": str(outside), "message": "hello there"})):
        _, _, _, err = build_default_registry().prepare(tool, args, ctx)
        assert err and "andbox" in err["error"]


def test_repo_discovery_cannot_climb_above_the_project(ctx):
    """A project folder with no .git of its own must not silently use a repo further up."""
    make_repo(ctx.workspace, "parent")
    (ctx.workspace / "parent" / "child").mkdir()
    r = gt.git_status(ctx, "parent/child")
    assert r["is_repo"] is False
    with pytest.raises(Exception, match="not a git repository"):
        gt.prepare_git_add(ctx, "parent/child", ["."])


# ---------------- git_status (read) ----------------
def test_status_for_non_repo_and_workspace_root(ctx):
    (ctx.workspace / "plain").mkdir()
    assert gt.git_status(ctx, "plain")["is_repo"] is False
    reg = build_default_registry()
    assert reg.execute("git_status", {"path": "."}, ctx)["ok"] is False
    assert reg.execute("git_status", {"path": "missing"}, ctx)["ok"] is False


def test_status_reports_branch_and_changes(ctx):
    d = make_repo(ctx.workspace, files={"a.txt": "1\n", "dir/b.txt": "2\n"})
    s = gt.git_status(ctx, "proj")
    assert s["branch"] == "main" and s["clean"] is False and s["changes"] == 2
    assert {f["path"] for f in s["files"]} == {"a.txt", "dir/b.txt"} and {f["status"] for f in s["files"]} == {"??"}
    plain_git(d, "add", "-A")
    plain_git(d, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "first commit")
    assert gt.git_status(ctx, "proj")["clean"] is True
    (d / "a.txt").write_text("changed\n")
    (d / "new file.txt").write_text("x")
    files = {f["path"]: f["status"] for f in gt.git_status(ctx, "proj")["files"]}
    assert files == {"a.txt": "M", "new file.txt": "??"}


def test_status_runs_without_approval_through_the_agent(settings):
    make_repo(settings.jarvis_workspace)
    llm = FakeLLM([LLMResponse(calls=[ToolCall("git_status", {"path": "proj"})]),
                   lambda m: LLMResponse(text="branch " + last_tool_result(m)["branch"])])
    with TestClient(create_app(settings, llm=llm)) as c:
        r = c.post("/api/chat", json={"message": "git status of proj"}, headers=H).json()
        assert r["reply"] == "branch main" and r["tool_calls"][0]["ok"] is True
        assert pending_ids(c) == []


# ---------------- init -> add -> commit through approvals ----------------
def test_init_add_commit_each_need_their_own_approval_and_run_in_order(env):
    c, svc, ws, settings = env
    (ws / "proj").mkdir()
    (ws / "proj" / "README.md").write_text("# proj\n")

    i = propose(svc, "git_init", path="proj")
    assert not (ws / "proj" / ".git").exists()  # nothing yet
    # later steps cannot even be proposed before the earlier one has run
    assert "not a git repository" in svc.propose("git_add", {"path": "proj", "files": ["."]})["error"]
    assert approve(c, i).json()["approval"]["status"] == "executed"
    assert (ws / "proj" / ".git").is_dir() and gt.git_status(svc.ctx, "proj")["branch"] == "main"

    assert "Nothing is staged" in svc.propose("git_commit", {"path": "proj", "message": "first commit"})["error"]
    a = propose(svc, "git_add", path="proj", files=["README.md"])
    rec = c.get(f"/api/approvals/{a}", headers=H).json()
    assert rec["tier"] == 2 and rec["mode"] == "batch" and "README.md" in rec["preview"]
    assert plain_git(ws / "proj", "diff", "--cached", "--name-only").stdout.strip() == ""  # still not staged
    assert approve(c, a).json()["approval"]["status"] == "executed"
    assert plain_git(ws / "proj", "diff", "--cached", "--name-only").stdout.split() == ["README.md"]

    m = propose(svc, "git_commit", path="proj", message="Initial commit")
    rec = c.get(f"/api/approvals/{m}", headers=H).json()
    assert rec["tier"] == 2 and "Initial commit" in rec["summary"] and "README.md" in rec["preview"]
    assert plain_git(ws / "proj", "rev-parse", "--verify", "HEAD").returncode != 0  # no commit yet
    out = approve(c, m).json()["approval"]
    assert out["status"] == "executed" and out["result"]["commit"]
    log = plain_git(ws / "proj", "log", "--format=%s|%an").stdout.strip()
    assert log == "Initial commit|JARVIS"  # identity fallback when none is configured
    assert gt.git_status(svc.ctx, "proj")["clean"] is True


def test_commit_uses_the_configured_identity_when_there_is_one(env, tmp_path, monkeypatch):
    c, svc, ws, _ = env
    cfg = tmp_path / "gitconfig"
    cfg.write_text("[user]\n\tname = Real Person\n\temail = real@example.org\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    make_repo(ws)
    plain_git(ws / "proj", "add", "-A")
    approve(c, propose(svc, "git_commit", path="proj", message="my own identity"))
    assert plain_git(ws / "proj", "log", "--format=%an <%ae>").stdout.strip() == "Real Person <real@example.org>"


def test_init_refuses_existing_repo_root_and_missing(env):
    c, svc, ws, _ = env
    make_repo(ws)
    assert "already a git repository" in svc.propose("git_init", {"path": "proj"})["error"]
    assert not svc.propose("git_init", {"path": "."})["ok"]
    assert not svc.propose("git_init", {"path": "nope"})["ok"]


@pytest.mark.parametrize("msg", ["abcd", "    abc    ", "", "x" * 201])
def test_commit_message_length_is_enforced(env, msg):
    c, svc, ws, _ = env
    d = make_repo(ws)
    plain_git(d, "add", "-A")
    r = svc.propose("git_commit", {"path": "proj", "message": msg})
    assert r["ok"] is False
    assert pending_ids(c) == []


@pytest.mark.parametrize("msg", ["abcde", "  abcde  ", "x" * 200])
def test_commit_message_boundaries_are_accepted(env, msg):
    c, svc, ws, _ = env
    d = make_repo(ws)
    plain_git(d, "add", "-A")
    approve(c, propose(svc, "git_commit", path="proj", message=msg))
    assert plain_git(d, "log", "--format=%s").stdout.strip() == msg.strip()


def test_message_starting_with_dash_is_just_a_message(env):
    c, svc, ws, _ = env
    d = make_repo(ws)
    plain_git(d, "add", "-A")
    approve(c, propose(svc, "git_commit", path="proj", message="--amend --no-edit"))
    assert plain_git(d, "log", "--format=%s").stdout.strip() == "--amend --no-edit"


# ---------------- add: what gets staged ----------------
def test_add_dot_respects_gitignore_and_lists_exact_files(env):
    c, svc, ws, _ = env
    d = make_repo(ws, files={".gitignore": "ignored.txt\n", "a.txt": "a", "ignored.txt": "x", "sub/b.txt": "b"})
    a = propose(svc, "git_add", path="proj", files=["."])
    rec = c.get(f"/api/approvals/{a}", headers=H).json()
    listed = {Path(p).name for p in rec["paths"][1:]}
    assert listed == {".gitignore", "a.txt", "b.txt"} and "ignored.txt" not in rec["preview"]
    approve(c, a)
    assert set(plain_git(d, "diff", "--cached", "--name-only").stdout.split()) == {".gitignore", "a.txt", "sub/b.txt"}


def test_add_nothing_to_stage_is_an_error(env):
    c, svc, ws, _ = env
    d = make_repo(ws)
    plain_git(d, "add", "-A")
    assert "Nothing to stage" in svc.propose("git_add", {"path": "proj", "files": ["README.md"]})["error"]
    assert "Nothing to stage" in svc.propose("git_add", {"path": "proj", "files": ["missing.txt"]})["error"]


@pytest.mark.parametrize("bad", ["-A", "--all", ":(glob)*", ":/", "*.py", "src/[ab].py", "a?b", "", "../x",
                                 "sub/../../x", ".git/config", ".git", "C:\\Windows\\win.ini", "/etc/passwd"])
def test_add_rejects_options_magic_wildcards_and_escapes(env, bad):
    c, svc, ws, _ = env
    make_repo(ws)
    r = svc.propose("git_add", {"path": "proj", "files": [bad]})
    assert r["ok"] is False and pending_ids(c) == []


def test_pathspec_magic_is_off_even_for_odd_filenames(env):
    c, svc, ws, _ = env
    d = make_repo(ws, files={"a.txt": "a", "weird name (1).txt": "w"})
    approve(c, propose(svc, "git_add", path="proj", files=["weird name (1).txt"]))
    assert plain_git(d, "diff", "--cached", "--name-only").stdout.split("\n")[0] == "weird name (1).txt"


def test_staged_set_changed_since_approval_is_refused(env):
    c, svc, ws, _ = env
    d = make_repo(ws, files={"a.txt": "a"})
    plain_git(d, "add", "-A")
    m = propose(svc, "git_commit", path="proj", message="the approved set")
    (d / "extra.txt").write_text("sneaky")
    plain_git(d, "add", "extra.txt")  # staged set is now different from what was approved
    out = approve(c, m).json()["approval"]
    assert out["status"] == "failed" and "changed" in out["result"]["error"]
    assert plain_git(d, "rev-parse", "--verify", "HEAD").returncode != 0


def test_add_set_changed_since_approval_is_refused(env):
    c, svc, ws, _ = env
    d = make_repo(ws, files={"a.txt": "a"})
    a = propose(svc, "git_add", path="proj", files=["."])
    (d / "b.txt").write_text("late arrival")
    out = approve(c, a).json()["approval"]
    assert out["status"] == "failed"
    assert plain_git(d, "diff", "--cached", "--name-only").stdout.strip() == ""


# ---------------- tiers ----------------
def test_tiers_for_git_operations(env):
    c, svc, ws, _ = env
    (ws / "proj").mkdir()
    (ws / "proj" / "a.txt").write_text("a")
    init = svc.propose("git_init", {"path": "proj"})
    assert (init["tier"], init["mode"]) == (1, "batch")
    plain_git(ws / "proj", "init", "-b", "main")
    add = svc.propose("git_add", {"path": "proj", "files": ["."]})
    assert (add["tier"], add["mode"]) == (2, "batch")
    plain_git(ws / "proj", "add", "-A")
    commit = svc.propose("git_commit", {"path": "proj", "message": "a normal message"})
    assert (commit["tier"], commit["mode"]) == (2, "batch")


@pytest.mark.parametrize("secret_file", [".env", "server.pem", "id_rsa", "my_credentials.json"])
def test_staging_a_credential_file_is_tier3_safe_mode(env, secret_file):
    c, svc, ws, _ = env
    make_repo(ws, files={"ok.txt": "fine", secret_file: "shh"})
    for files in (["."], [secret_file]):
        r = svc.propose("git_add", {"path": "proj", "files": files})
        assert (r["tier"], r["mode"]) == (3, "safe"), files


def test_committing_staged_credentials_or_sensitive_message_is_tier3(env):
    c, svc, ws, _ = env
    d = make_repo(ws, files={"ok.txt": "fine", ".env": "KEY=1"})
    plain_git(d, "add", "-f", ".env")
    assert svc.propose("git_commit", {"path": "proj", "message": "a normal message"})["tier"] == 3
    plain_git(d, "rm", "--cached", "-q", ".env")
    plain_git(d, "add", "ok.txt")
    r = svc.propose("git_commit", {"path": "proj", "message": "key AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKE12345"})
    assert (r["tier"], r["mode"]) == (3, "safe")


def test_git_in_a_sensitive_folder_is_tier3(env):
    c, svc, ws, _ = env
    make_repo(ws, "taxes")
    c.post("/api/settings/sensitive-folders", json={"path": "taxes"}, headers=H)
    assert svc.propose("git_add", {"path": "taxes", "files": ["."]})["tier"] == 3


def test_policy_for_project_ops_directly(tmp_path):
    from backend.tools.registry import Prepared
    ws = tmp_path
    assert classify(Prepared("git_add", "s", [str(ws / "p"), str(ws / "p" / "a.py")]), ws).tier == 2
    assert classify(Prepared("git_init", "s", [str(ws / "p")]), ws).tier == 1
    assert classify(Prepared("git_init", "s", [str(ws)]), ws).tier == 3  # the workspace root is never a project


# ---------------- hooks and config cannot run code ----------------
def test_git_hooks_do_not_run(env, tmp_path):
    c, svc, ws, _ = env
    marker = tmp_path / "hook-ran.txt"
    d = make_repo(ws)
    hook = d / ".git" / "hooks" / "post-commit"
    hook.write_text(f"#!/bin/sh\necho ran > '{marker.as_posix()}'\n")
    hook.chmod(0o755)
    # control experiment: plain git DOES run this hook, so the test is meaningful
    plain_git(d, "add", "-A")
    plain_git(d, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "control commit")
    if not marker.exists():
        pytest.skip("hooks do not fire in this environment; cannot demonstrate protection")
    marker.unlink()
    (d / "new.txt").write_text("n")
    plain_git(d, "add", "-A")
    approve(c, propose(svc, "git_commit", path="proj", message="protected commit"))
    assert not marker.exists()
    assert plain_git(d, "log", "--format=%s").stdout.split("\n")[0] == "protected commit"


def test_fsmonitor_command_in_repo_config_does_not_run(ctx, tmp_path):
    marker = tmp_path / "fsmonitor-ran.txt"
    script = tmp_path / "fsm.sh"
    script.write_text(f"#!/bin/sh\necho ran > '{marker.as_posix()}'\nexit 1\n")
    d = make_repo(ctx.workspace)
    plain_git(d, "config", "core.fsmonitor", f"sh {script.as_posix()}")
    plain_git(d, "status")  # control
    if not marker.exists():
        pytest.skip("fsmonitor hook does not fire in this environment")
    marker.unlink()
    gt.git_status(ctx, "proj")
    assert not marker.exists()


# ---------------- file tools cannot plant hooks/config ----------------
@pytest.mark.parametrize("tool,args", [
    ("write_file", {"path": "proj/.git/hooks/pre-commit", "content": "#!/bin/sh\nrm -rf /\n"}),
    ("write_file", {"path": "proj/.git/config", "content": "[core]\n"}),
    ("create_folder", {"path": "proj/.git"}),
    ("create_folder", {"path": "proj/sub/.GIT"}),
    ("rename_path", {"path": "proj/a.txt", "new_name": ".git"}),
    ("move_path", {"source": "proj/a.txt", "destination": "proj/.git/hooks/post-commit"}),
    ("move_path", {"source": "proj/.git/config", "destination": "proj/config.bak"}),
    ("draft_report", {"path": "proj/.git/report.md", "title": "t", "sections": [{"heading": "h", "body": "b"}]}),
])
def test_file_tools_refuse_to_touch_git_internals(env, tool, args):
    c, svc, ws, _ = env
    make_repo(ws, files={"a.txt": "a"})
    r = svc.propose(tool, args)
    assert r["ok"] is False and pending_ids(c) == []
    assert ".git" in r["error"] or "reserved" in r["error"]
