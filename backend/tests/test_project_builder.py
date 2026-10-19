"""Project Builder (v1.4) acceptance tests. Models are scripted; git is real; checks are real unless a fake runner is given."""
import re
import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.llm import LLMResponse, ToolCall
from backend.core.planner import validate_plan

from .conftest import TOKEN

H = {"Authorization": f"Bearer {TOKEN}"}


def version(name, folder, deps=(), checks=None, **extra):
    return {"name": name, "folder": folder, "scope": f"Build {name}", "deliverables": [f"{folder}/mod.py"],
            "depends_on": list(deps), "checks": checks if checks is not None else ["python -m py_compile mod.py"],
            "acceptance": ["It compiles"], **extra}


def three_version_plan(name="demo-app"):
    return {"name": name, "summary": "A small demo", "versions": [
        version("Core", "v1-core"), version("API", "v2-api", ["v1-core"]), version("UI", "v3-ui", ["v2-api"])],
        "integration_checks": []}


def write(path, text="x = 1\n", overwrite=False):
    return LLMResponse(calls=[ToolCall("write_file", {"path": path, "content": text, "overwrite": overwrite})])


RUN = LLMResponse(calls=[ToolCall("run_checks", {})])
DONE = LLMResponse(text="done")
REPORT = LLMResponse(calls=[ToolCall("submit_report", {"how_to_run": "python v1-core/mod.py", "known_issues": [],
                                                       "integration_notes": "Interfaces match."})])


class ProjectLLM:
    """Routes by the system prompt: planner / each version folder / integration. Steps are consumed in order."""

    def __init__(self, plan=None, versions=None, integration=None):
        self.plan = plan
        self.versions = versions or {}
        self.integration = list(integration if integration is not None else [RUN, REPORT, DONE])
        self.calls = 0
        self.systems = []
        self.lock = threading.Lock()

    def default(self, folder):
        return [write(f"{folder}/mod.py"), RUN, DONE]

    def generate(self, messages, tools, system):
        with self.lock:
            self.calls += 1
            self.systems.append(system)
            if "PLANNING agent" in system:
                return LLMResponse(calls=[ToolCall("submit_plan", self.plan)])
            m = re.search(r"FOLDER: (\S+)", system)
            if m:
                steps = self.versions.setdefault(m.group(1), self.default(m.group(1)))
            else:
                steps = self.integration
            step = steps.pop(0) if steps else DONE
        return step(messages) if callable(step) else step


class Approver(threading.Thread):
    """Plays the user: approves pending actions (optionally only some tools) until stopped."""

    def __init__(self, svc, only=None, skip=()):
        super().__init__(daemon=True)
        self.svc, self.only, self.skip, self.stop_flag = svc, only, set(skip), threading.Event()
        self.approved = []

    def run(self):
        while not self.stop_flag.is_set():
            for a in self.svc.list("pending"):
                if (self.only and a["tool"] not in self.only) or a["tool"] in self.skip:
                    continue
                try:
                    self.svc.approve(a["id"])
                    self.approved.append(a)
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(0.02)

    def stop(self):
        self.stop_flag.set()
        self.join(3)


def wait_for(fn, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.03)
    raise AssertionError("timed out waiting")


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def make(settings):
    clients = []

    def _make(llm, **kw):
        c = TestClient(create_app(settings, project_llms={"builder": llm}, **kw))
        c.__enter__()
        clients.append(c)
        c.app.state.builder.rt.poll = 0.02
        return c

    yield _make
    for c in clients:
        c.__exit__(None, None, None)


def new_project(c, plan=None, **body):
    r = c.post("/api/projects", json={"description": "Build a small demo application", **body}, headers=H)
    assert r.status_code == 200, r.text
    pid = r.json()["project"]["id"]
    wait_for(lambda: c.get(f"/api/projects/{pid}", headers=H).json()["project"]["status"] in ("plan_review", "failed"))
    return pid


def proj(c, pid):
    return c.get(f"/api/projects/{pid}", headers=H).json()["project"]


def finish(c, pid, timeout=60):
    wait_for(lambda: proj(c, pid)["status"] in ("done", "failed", "cancelled"), timeout)
    return proj(c, pid)


# ---------------------------------------------------------------- planning
def test_plan_has_versions_and_nothing_is_written_before_approval(settings, make):
    c = make(ProjectLLM(plan=three_version_plan()))
    pid = new_project(c)
    p = proj(c, pid)
    assert p["status"] == "plan_review"
    assert [v["folder"] for v in p["plan"]["versions"]] == ["v1-core", "v2-api", "v3-ui"]
    assert not (settings.jarvis_workspace / "demo-app").exists()
    assert list(settings.jarvis_workspace.iterdir()) == []


def test_invalid_plan_is_rejected_and_planner_retries(settings, make):
    bad = three_version_plan()
    bad["versions"][0]["checks"] = ["rm -rf /"]
    llm = ProjectLLM(plan=bad)
    c = make(llm)
    pid = new_project(c)
    p = proj(c, pid)
    assert p["status"] == "failed" and "whitelist" in p["error"].lower() or "not allowed" in p["error"].lower()
    assert llm.calls == 3  # three attempts, then it gave up
    assert not (settings.jarvis_workspace / "demo-app").exists()


def test_plan_edit_is_validated(settings, make):
    c = make(ProjectLLM(plan=three_version_plan()))
    pid = new_project(c)
    plan = proj(c, pid)["plan"]
    plan["versions"][0]["checks"] = ["curl http://x"]
    r = c.post(f"/api/projects/{pid}/plan", json={"plan": plan}, headers=H)
    assert r.status_code == 400
    plan["versions"][0]["checks"] = ["python -m py_compile mod.py"]
    plan["versions"].pop(2)  # remove a version
    r = c.post(f"/api/projects/{pid}/plan", json={"plan": plan}, headers=H)
    assert r.status_code == 200 and len(r.json()["project"]["plan"]["versions"]) == 2


# ---------------------------------------------------------------- the full build
def test_full_build_with_branches_merges_and_report(settings, make):
    llm = ProjectLLM(plan=three_version_plan())
    c = make(llm)
    pid = new_project(c)
    r = c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    assert r.status_code == 200
    root = settings.jarvis_workspace / "demo-app"
    assert (root / "PLAN.json").is_file() and git(root, "branch", "--show-current") == "main"
    ap = Approver(c.app.state.approvals)
    ap.start()
    try:
        p = finish(c, pid)
    finally:
        ap.stop()
    assert p["status"] == "done", p["error"]
    assert (root / "PROJECT_REPORT.md").is_file() and (root / "INTEGRATION_REPORT.md").is_file()
    report = (root / "PROJECT_REPORT.md").read_text(encoding="utf-8")
    assert "v1-core" in report and "Known issues" in report and "How to run" in report
    branches = git(root, "branch", "--format=%(refname:short)").split()
    assert {"version/v1-core", "version/v2-api", "version/v3-ui", "integration/final", "main"} <= set(branches)
    merges = git(root, "log", "main", "--merges", "--format=%s").splitlines()
    assert len(merges) == 4  # three versions + integration, each merged separately
    assert not git(root, "remote")  # nothing pushed, no remote at all
    tools = [a["tool"] for a in ap.approved]
    assert tools.count("project_merge") == 4 and tools.count("project_commit") == 4
    assert all(a["tier"] == 3 and a["mode"] == "safe" for a in ap.approved if a["tool"] == "project_merge")
    assert [a["status"] for a in p["agents"]] == ["done"] * 4
    assert (root / "v1-core" / "mod.py").is_file() and (root / "v3-ui" / "mod.py").is_file()


def test_retry_after_failure_resumes_where_it_stopped(settings, make):
    from backend.core.llm import LLMError

    def quota(_messages):
        raise LLMError("Groq's daily quota for this model is used up.", 429, retryable=False)

    llm = ProjectLLM(plan=three_version_plan(), versions={"v2-api": [quota]})
    c = make(llm)
    pid = new_project(c)
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    root = settings.jarvis_workspace / "demo-app"
    ap = Approver(c.app.state.approvals)
    ap.start()
    try:
        p = finish(c, pid)
        assert p["status"] == "failed" and "daily quota" in p["error"]
        assert [a["status"] for a in p["agents"]] == ["done", "failed", "planned", "planned"]
        v1_calls = sum("FOLDER: v1-core" in s for s in llm.systems)
        # the quota is back: retry
        llm.versions["v2-api"] = llm.default("v2-api")
        r = c.post(f"/api/projects/{pid}/resume", headers=H)
        assert r.status_code == 200 and r.json()["project"]["status"] == "building"
        p = finish(c, pid)
    finally:
        ap.stop()
    assert p["status"] == "done", p["error"]
    assert not p["error"] and [a["status"] for a in p["agents"]] == ["done"] * 4
    assert sum("FOLDER: v1-core" in s for s in llm.systems) == v1_calls  # the finished version was not rebuilt
    merges = git(root, "log", "main", "--merges", "--format=%s").splitlines()
    assert len(merges) == 4 and sum("v1-core" in m for m in merges) == 1  # v1 merged once, not twice
    assert (root / "PROJECT_REPORT.md").is_file()


def test_merges_need_approval_and_wait(settings, make):
    c = make(ProjectLLM(plan=three_version_plan()))
    pid = new_project(c)
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    ap = Approver(c.app.state.approvals, skip=("project_merge",))
    ap.start()
    try:
        wait_for(lambda: any(a["tool"] == "project_merge" for a in c.app.state.approvals.list("pending")))
        time.sleep(0.3)
        root = settings.jarvis_workspace / "demo-app"
        assert not git(root, "log", "main", "--merges", "--format=%s")  # nothing merged without approval
        assert proj(c, pid)["status"] == "integrating"
    finally:
        ap.stop()
        c.post(f"/api/projects/{pid}/cancel", headers=H)


# ---------------------------------------------------------------- scope
def test_scope_violations_are_blocked_and_logged(settings, make):
    seen = {}

    def grab(messages):
        seen["results"] = [m["result"] for m in messages if m["role"] == "tool"]
        return RUN

    bad = [
        LLMResponse(calls=[ToolCall("write_file", {"path": "v2-api/evil.py", "content": "x"}),
                           ToolCall("write_file", {"path": "../escape.txt", "content": "x"}),
                           ToolCall("write_file", {"path": "PLAN.json", "content": "{}", "overwrite": True}),
                           ToolCall("read_file", {"path": "v3-ui/mod.py"}),
                           ToolCall("write_file", {"path": "C:/Windows/x.txt", "content": "x"})]),
        grab, DONE]
    # the first step writes its own file too so its checks can pass
    bad.insert(1, write("v1-core/mod.py"))
    llm = ProjectLLM(plan=three_version_plan(), versions={"v1-core": bad})
    c = make(llm)
    pid = new_project(c)
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    ap = Approver(c.app.state.approvals)
    ap.start()
    try:
        finish(c, pid)
    finally:
        ap.stop()
    root = settings.jarvis_workspace / "demo-app"
    assert not (root / "v2-api" / "evil.py").exists() and not (settings.jarvis_workspace / "escape.txt").exists()
    assert (root / "PLAN.json").read_text(encoding="utf-8").startswith("{\n")  # untouched
    first = seen["results"][:5]
    assert all(not r["ok"] and r["error"].startswith("Blocked") for r in first)
    from .test_agent import log_text
    assert log_text(settings).count('"scope_violation"') >= 5


# ---------------------------------------------------------------- checks and fixing
def test_failing_check_gets_three_fix_attempts_then_stops_and_reports(settings, make):
    plan = {"name": "broken", "summary": "", "versions": [version("Only", "v1-only", checks=["pytest -q"])],
            "integration_checks": []}
    runs = []

    def fake_runner(argv, cwd, timeout):
        runs.append(argv)
        return 1, "FAILED test_x - assert 1 == 2", False

    steps = [write("v1-only/test_x.py", "def test_x():\n    assert 1 == 2\n"), RUN,
             write("v1-only/test_x.py", "# fix 1\n", True), RUN,
             write("v1-only/test_x.py", "# fix 2\n", True), RUN,
             write("v1-only/test_x.py", "# fix 3\n", True), RUN,
             write("v1-only/test_x.py", "# never reached\n", True), RUN]
    c = make(ProjectLLM(plan=plan, versions={"v1-only": steps}), check_runner=fake_runner)
    pid = new_project(c)
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    ap = Approver(c.app.state.approvals)
    ap.start()
    try:
        p = finish(c, pid)
    finally:
        ap.stop()
    assert p["status"] == "failed" and "3 fix attempts" in p["error"]
    assert len(runs) == 4  # the first run plus three runs after fixes
    agent = p["agents"][0]
    assert agent["status"] == "failed" and agent["fix_attempts"] == 3
    assert c.get(f"/api/projects/{pid}/files", headers=H).json()["files"]  # what was built is listed
    assert not any(a["tool"] == "project_commit" for a in ap.approved)  # nothing is committed or merged


def test_fix_then_pass(settings, make):
    plan = {"name": "fixme", "summary": "", "versions": [version("Only", "v1-only", checks=["pytest -q"])],
            "integration_checks": []}
    state = {"n": 0}

    def fake_runner(argv, cwd, timeout):
        state["n"] += 1
        return (1, "boom", False) if state["n"] == 1 else (0, "1 passed", False)

    steps = [write("v1-only/test_x.py", "def test_x(): pass\n"), RUN, write("v1-only/test_x.py", "# ok\n", True), RUN, DONE]
    c = make(ProjectLLM(plan=plan, versions={"v1-only": steps}), check_runner=fake_runner)
    pid = new_project(c)
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    ap = Approver(c.app.state.approvals)
    ap.start()
    try:
        p = finish(c, pid)
    finally:
        ap.stop()
    assert p["status"] == "done"


def test_non_whitelisted_check_is_refused_at_runtime(settings, make):
    plan = three_version_plan()
    c = make(ProjectLLM(plan=plan))
    pid = new_project(c)
    # sneak a bad check into the stored plan, bypassing the API validation
    stored = proj(c, pid)["plan"]
    stored["versions"][0]["checks"] = ["python -c \"print(1)\""]
    c.app.state.project_store.update(pid, plan=stored)
    r = c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    assert r.status_code == 400  # re-validated at approval time: the bad check never runs


# ---------------------------------------------------------------- budget
def test_budget_pauses_and_continue_resumes(settings, make):
    ls = lambda f: LLMResponse(calls=[ToolCall("list_files", {"path": f})])  # noqa: E731
    vs = {f: [ls(f), write(f"{f}/mod.py"), RUN, DONE] for f in ("v1-core", "v2-api", "v3-ui")}  # 3 calls each
    c = make(ProjectLLM(plan=three_version_plan(), versions=vs))
    pid = new_project(c, call_budget=10)  # planner 1 + three versions x 3 = 10: integration has to wait
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    ap = Approver(c.app.state.approvals)
    ap.start()
    try:
        wait_for(lambda: proj(c, pid)["waiting"] == "budget")
        used = proj(c, pid)["calls_used"]
        assert used == 10
        time.sleep(0.2)
        assert proj(c, pid)["calls_used"] == 10 and proj(c, pid)["status"] == "integrating"
        r = c.post(f"/api/projects/{pid}/continue", json={"add_calls": 200}, headers=H)
        assert r.status_code == 200
        p = finish(c, pid)
    finally:
        ap.stop()
    assert p["status"] == "done" and p["calls_used"] > 10


# ---------------------------------------------------------------- pause / cancel
def test_pause_stops_work_and_resume_continues(settings, make):
    c = make(ProjectLLM(plan=three_version_plan()))
    pid = new_project(c)
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    wait_for(lambda: c.app.state.approvals.list("pending"))  # the first write is waiting
    assert c.post(f"/api/projects/{pid}/pause", headers=H).json()["project"]["paused"] is True
    ap = Approver(c.app.state.approvals)
    ap.start()
    try:
        time.sleep(0.4)
        calls = proj(c, pid)["calls_used"]
        time.sleep(0.3)
        assert proj(c, pid)["calls_used"] == calls  # no new model calls while paused
        assert proj(c, pid)["waiting"] == "paused"
        c.post(f"/api/projects/{pid}/resume", headers=H)
        p = finish(c, pid)
    finally:
        ap.stop()
    assert p["status"] == "done"


def test_cancel_keeps_files_and_lists_them(settings, make):
    c = make(ProjectLLM(plan=three_version_plan()))
    pid = new_project(c)
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    ap = Approver(c.app.state.approvals, only=("write_file",))
    ap.start()
    try:
        wait_for(lambda: any(a["tool"] == "project_commit" for a in c.app.state.approvals.list("pending")))
    finally:
        ap.stop()
    r = c.post(f"/api/projects/{pid}/cancel", headers=H)
    assert r.status_code == 200 and r.json()["project"]["status"] == "cancelled"
    root = settings.jarvis_workspace / "demo-app"
    assert (root / "v1-core" / "mod.py").is_file()  # nothing deleted
    files = c.get(f"/api/projects/{pid}/files", headers=H).json()["files"]
    assert [f["path"] for f in files] == ["v1-core/mod.py"]
    assert c.app.state.approvals.list("pending") == []  # pending actions were rejected
    time.sleep(0.3)
    assert not (root / "v2-api").exists()  # no further work happened


def test_failure_after_cancel_keeps_cancelled(settings, make):
    # an agent can fail as a side effect of cancel (its pending action got rejected);
    # that late failure must not turn a cancelled project into a failed one
    c = make(ProjectLLM(plan=three_version_plan()))
    pid = new_project(c)
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    assert c.post(f"/api/projects/{pid}/cancel", headers=H).json()["project"]["status"] == "cancelled"
    b = c.app.state.builder
    b._fail(pid, "Your action was rejected.")
    b.store.update(pid, unless_status=("cancelled",), status="done")
    assert proj(c, pid)["status"] == "cancelled" and not proj(c, pid)["error"]


# ---------------------------------------------------------------- careful vs standard
def test_careful_vs_standard_modes(settings, make):
    c = make(ProjectLLM(plan=three_version_plan()))
    steps = [LLMResponse(calls=[ToolCall("write_file", {"path": "v1-core/a.py", "content": "a=1\n"}),
                                ToolCall("write_file", {"path": "v1-core/mod.py", "content": "b=1\n"})]), RUN, DONE]
    pristine = list(steps)
    c.app.state.builder.rt.llms["builder"].versions["v1-core"] = steps
    modes = {}
    for speed in ("standard", "careful"):
        pid = new_project(c, speed=speed, name=f"proj-{speed}")
        c.post(f"/api/projects/{pid}/approve-plan", headers=H)
        # keep the pause so the first version's proposals stay pending for inspection
        try:
            wait_for(lambda: len([a for a in c.app.state.approvals.list("pending") if a["tool"] == "write_file"]) == 2, 8)
        except AssertionError:
            raise AssertionError((speed, proj(c, pid), c.get(f"/api/projects/{pid}/logs", headers=H).json()))
        modes[speed] = {a["mode"] for a in c.app.state.approvals.list("pending") if a["tool"] == "write_file"}
        c.post(f"/api/projects/{pid}/cancel", headers=H)
        c.app.state.builder.rt.llms["builder"].versions["v1-core"] = list(pristine)
    assert modes["standard"] == {"batch"} and modes["careful"] == {"safe"}


# ---------------------------------------------------------------- auto-approval
def _auto_project(c, **kw):
    pid = new_project(c, **kw)
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    return pid


def test_auto_approval_is_off_by_default(settings, make):
    c = make(ProjectLLM(plan=three_version_plan()))
    pid = _auto_project(c)
    assert proj(c, pid)["auto_approve"] is False
    wait_for(lambda: c.app.state.approvals.list("pending"))
    assert c.app.state.approvals.list("pending")[0]["auto_approved"] is False
    c.post(f"/api/projects/{pid}/cancel", headers=H)


def test_auto_approval_requires_confirmation(settings, make):
    c = make(ProjectLLM(plan=three_version_plan()))
    pid = new_project(c)
    r = c.post(f"/api/projects/{pid}/auto-approve", json={"enabled": True}, headers=H)
    assert r.status_code == 400 and proj(c, pid)["auto_approve"] is False


def test_auto_approval_creates_without_prompt_and_is_logged(settings, make):
    c = make(ProjectLLM(plan=three_version_plan()))
    pid = new_project(c)
    assert c.post(f"/api/projects/{pid}/auto-approve", json={"enabled": True, "confirm": True}, headers=H).status_code == 200
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    # only commits and merges (never auto) are left to the user
    ap = Approver(c.app.state.approvals)
    ap.start()
    try:
        p = finish(c, pid)
    finally:
        ap.stop()
    assert p["status"] == "done"
    assert not any(a["tool"] == "write_file" for a in ap.approved)  # file creation never reached the user
    assert {a["tool"] for a in ap.approved} == {"project_commit", "project_merge"}
    from .test_agent import log_text
    text = log_text(settings)
    assert text.count("auto-approved") >= 3
    done = [a for a in c.app.state.approvals.list("executed") if a["tool"] == "write_file"]
    assert done and all(a["auto_approved"] for a in done)


def test_auto_approval_never_covers_modify_install_git_or_outside(settings, make):
    plan = {"name": "autolim", "summary": "", "versions": [version("Only", "v1-only")], "integration_checks": []}
    steps = [write("v1-only/mod.py"),
             write("v1-only/mod.py", "x = 2\n", True),  # modification
             LLMResponse(calls=[ToolCall("install_package", {"manager": "pip", "name": "requests", "version": "2.31.0"})]),
             RUN, DONE]
    c = make(ProjectLLM(plan=plan, versions={"v1-only": steps}), check_runner=lambda a, cwd, t: (0, "ok", False))
    pid = new_project(c)
    c.post(f"/api/projects/{pid}/auto-approve", json={"enabled": True, "confirm": True}, headers=H)
    c.post(f"/api/projects/{pid}/approve-plan", headers=H)
    svc = c.app.state.approvals
    first = wait_for(lambda: svc.list("executed"))
    assert first[-1]["tool"] == "write_file" and first[-1]["auto_approved"]  # the new file went through
    pending = wait_for(lambda: svc.list("pending"))
    assert pending[0]["auto_approved"] is False and "OVERWRITE" in pending[0]["summary"].upper()  # modification waits
    c.post(f"/api/projects/{pid}/cancel", headers=H)
    # direct proposals: outside folder / sensitive content / sensitive folder / git are never auto-approved
    root = settings.jarvis_workspace / "autolim"
    p = svc.projects.get(pid)
    outside = svc.propose("write_file", {"path": str(settings.jarvis_workspace / "other.txt"), "content": "x"}, project_id=pid)
    assert outside["status"] == "awaiting_approval"
    secret = svc.propose("write_file", {"path": str(root / "v1-only" / "s.txt"), "content": "password = hunter2hunter2"}, project_id=pid)
    assert secret["status"] == "awaiting_approval"
    svc.projects.update(pid, status="building")
    commit = svc.propose("project_commit", {"path": str(root), "branch": "version/zzz", "folder": "v1-only", "message": "message"},
                         project_id=pid)
    assert commit.get("status") == "awaiting_approval", commit
    svc.projects.update(pid, auto_approve=True)
    (root / "sens").mkdir()
    svc.projects.update(pid, auto_approve=True)
    from backend.core.db import connect
    with connect(settings.jarvis_db_path) as conn:
        conn.execute("INSERT INTO sensitive_folders (path, created_at) VALUES (?, 'x')", (str((root / "sens").resolve()),))
    sens = svc.propose("write_file", {"path": str(root / "sens" / "n.txt"), "content": "x"}, project_id=pid)
    assert sens["status"] == "awaiting_approval"


def test_auto_approval_daily_cap_and_pause(settings):
    settings.jarvis_auto_approve_daily_cap = 2
    c = TestClient(create_app(settings, project_llms={"builder": ProjectLLM(plan=three_version_plan())}))
    with c:
        svc = c.app.state.approvals
        store = c.app.state.project_store
        root = settings.jarvis_workspace / "capped"
        (root / "f").mkdir(parents=True)
        pr = store.create("capped", "d", "standard", 100)
        store.update(pr["id"], root=str(root), auto_approve=True, status="building")
        out = [svc.propose("write_file", {"path": str(root / "f" / f"{i}.txt"), "content": "x"}, project_id=pr["id"])
               for i in range(4)]
        assert [o["status"] for o in out] == ["executed", "executed", "awaiting_approval", "awaiting_approval"]
        # Pause works immediately, per project and globally
        store.update(pr["id"], auto_approved=0) if False else None
        svc.auto_daily_cap = 100
        store.update(pr["id"], auto_paused=True)
        assert svc.propose("write_file", {"path": str(root / "f" / "p.txt"), "content": "x"}, project_id=pr["id"])["status"] == "awaiting_approval"
        store.update(pr["id"], auto_paused=False)
        assert svc.propose("write_file", {"path": str(root / "f" / "q.txt"), "content": "x"}, project_id=pr["id"])["status"] == "executed"
        r = c.post("/api/projects/auto-approve/pause-all", json={"paused": True}, headers=H)
        assert r.json()["auto_paused_everywhere"] is True
        assert svc.propose("write_file", {"path": str(root / "f" / "r.txt"), "content": "x"}, project_id=pr["id"])["status"] == "awaiting_approval"


# ---------------------------------------------------------------- installs, routing, recovery
def test_unpinned_or_unsafe_installs_are_refused(settings, make):
    c = make(ProjectLLM(plan=three_version_plan()))
    svc = c.app.state.approvals
    root = settings.jarvis_workspace / "i"
    root.mkdir()
    for args in ({"manager": "pip", "name": "requests", "version": ">=2"},
                 {"manager": "pip", "name": "requests", "version": "latest"},
                 {"manager": "pip", "name": "git+https://x/y", "version": "1.0.0"},
                 {"manager": "pip", "name": "requests", "version": "2.31.0; rm -rf /"},
                 {"manager": "npm", "name": "left-pad", "version": "^1.0.0"}):
        r = svc.propose("project_install", {"path": str(root), **args})
        assert not r["ok"], args
    ok = svc.propose("project_install", {"path": str(root), "manager": "pip", "name": "requests", "version": "2.31.0"})
    assert ok["ok"] and ok["status"] == "awaiting_approval" and ok["mode"] == "safe" and ok["tier"] == 2


def test_internal_tools_are_hidden_from_chat_model(settings, make):
    from backend.core.agent import Agent  # noqa: F401
    c = make(ProjectLLM(plan=three_version_plan()))
    names = {t.name for t in c.app.state.agent.registry.all()} if c.app.state.agent else set()
    assert not {"project_commit", "project_merge", "project_install"} & names


def test_model_routing_uses_separate_clients(settings):
    planner, builder, integ = (ProjectLLM(), ProjectLLM(), ProjectLLM())
    planner.plan = three_version_plan()
    for folder in ("v1-core", "v2-api", "v3-ui"):
        pass
    c = TestClient(create_app(settings, project_llms={"planner": planner, "builder": builder, "integration": integ}))
    with c:
        c.app.state.builder.rt.poll = 0.02
        pid = new_project(c)
        c.post(f"/api/projects/{pid}/approve-plan", headers=H)
        ap = Approver(c.app.state.approvals)
        ap.start()
        try:
            finish(c, pid, timeout=180)  # a full 3-version build; slow when the machine is busy
        finally:
            ap.stop()
    assert planner.calls == 1
    assert builder.calls >= 3 and all("FOLDER:" in s for s in builder.systems)
    assert integ.calls >= 2 and all("AGENT: integration" in s for s in integ.systems)


def test_restart_pauses_a_running_build(settings):
    from backend.core.projects import ProjectStore
    from backend.core.db import init_db

    init_db(settings.jarvis_db_path)
    store = ProjectStore(settings.jarvis_db_path)
    a = store.create("one", "d" * 12, "standard", 100)
    b = store.create("two", "d" * 12, "standard", 100)
    store.update(a["id"], status="building")
    store.update(b["id"], status="planning")
    with TestClient(create_app(settings, project_llms={"builder": ProjectLLM()})) as c:
        pa = c.get(f"/api/projects/{a['id']}", headers=H).json()["project"]
        pb = c.get(f"/api/projects/{b['id']}", headers=H).json()["project"]
    assert pa["status"] == "building" and pa["paused"] is True  # waits for the user to press Resume
    assert pb["status"] == "failed"


def test_projects_api_requires_auth_and_gemini(settings):
    with TestClient(create_app(settings)) as c:
        assert c.get("/api/projects").status_code == 401
        assert c.get("/api/projects", headers=H).json()["projects"] == []
        r = c.post("/api/projects", json={"description": "Build something nice"}, headers=H)
        assert r.status_code == 503 or c.app.state.builder is not None


def test_validate_plan_unit():
    plan = validate_plan(three_version_plan())
    assert [v["id"] for v in plan["versions"]]
