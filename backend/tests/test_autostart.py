"""Tests for the Windows auto-start scripts (v0.9). The launcher is copied into a temporary project layout and run
with a fake 'server' so the port check, crash-restart loop and log handling can be tested quickly and safely."""
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only scripts")

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"

FAKE_SERVER = r"""@echo off
setlocal EnableDelayedExpansion
set /a N=0
if exist "%FAKE_COUNTER%" set /p N=<"%FAKE_COUNTER%"
set /a N+=1
>"%FAKE_COUNTER%" echo !N!
echo fake server run !N! args: %*
if "%FAKE_MODE%"=="crash" exit /b 3
if "%FAKE_MODE%"=="once" if !N! LEQ 1 exit /b 3
exit /b 0
"""


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "project dir"  # a space in the path on purpose
    (root / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPTS / "start_jarvis.bat", root / "scripts" / "start_jarvis.bat")
    (root / ".env").write_text("JARVIS_TOKEN_HASH=" + "a" * 64 + "\nJARVIS_PORT=5099 # comment\n")
    fake = root / "fake_server.cmd"
    fake.write_text(FAKE_SERVER)
    return root


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_bat(root: Path, timeout=60, **env):
    full = {k: v for k, v in os.environ.items() if not k.startswith("JARVIS_")}
    full.update({k: str(v) for k, v in env.items()})
    p = subprocess.run(["cmd.exe", "/c", str(root / "scripts" / "start_jarvis.bat")], cwd=root.parent, env=full,
                       capture_output=True, text=True, timeout=timeout)
    return p


def launcher_log(root: Path) -> str:
    f = root / "data" / "logs" / "launcher.log"
    return f.read_text() if f.exists() else ""


def fake_env(root: Path, mode: str, **extra):
    env = dict(JARVIS_PYTHONW=root / "fake_server.cmd", FAKE_COUNTER=root / "counter.txt", FAKE_MODE=mode,
               JARVIS_PORT=free_port(), JARVIS_RESTART_DELAY_SECONDS=1)
    env.update(extra)
    return env


def runs(root: Path) -> int:
    f = root / "counter.txt"
    return int(f.read_text().strip()) if f.exists() else 0


# ---------------- port check: never a second copy ----------------
def test_free_port_would_start(proj):
    p = run_bat(proj, JARVIS_START_CHECK_ONLY=1, JARVIS_PYTHONW=proj / "fake_server.cmd", JARVIS_PORT=free_port())
    assert p.returncode == 0 and "would-start" in p.stdout


def test_busy_port_means_already_running_and_nothing_is_started(proj):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        p = run_bat(proj, **fake_env(proj, "ok", JARVIS_PORT=port))
        again = run_bat(proj, **fake_env(proj, "ok", JARVIS_PORT=port))
    assert p.returncode == 0 and "already-running" in p.stdout and again.returncode == 0
    assert runs(proj) == 0  # the server was never launched
    assert launcher_log(proj).count("not starting a second copy") == 2


def test_port_match_is_exact_not_a_prefix(proj):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        busy = s.getsockname()[1]
        prefix = int(str(busy)[:-1])
        with socket.socket() as t:  # make sure the prefix port really is free
            try:
                t.bind(("127.0.0.1", prefix))
            except OSError:
                pytest.skip("prefix port in use")
        p = run_bat(proj, JARVIS_START_CHECK_ONLY=1, JARVIS_PYTHONW=proj / "fake_server.cmd", JARVIS_PORT=prefix)
    assert "would-start" in p.stdout


def test_port_is_read_from_env_file_with_trailing_comment(proj):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 5099))
        s.listen()
        p = run_bat(proj, JARVIS_START_CHECK_ONLY=1, JARVIS_PYTHONW=proj / "fake_server.cmd")
    assert "already-running" in p.stdout  # .env says 5099 (the '# comment' is ignored)


def test_invalid_port_falls_back_to_5000_with_a_warning(proj):
    p = run_bat(proj, JARVIS_START_CHECK_ONLY=1, JARVIS_PYTHONW=proj / "fake_server.cmd", JARVIS_PORT="abc")
    assert p.returncode == 0 and ("would-start" in p.stdout or "already-running" in p.stdout)
    assert "invalid JARVIS_PORT" in launcher_log(proj)


# ---------------- prerequisites ----------------
def test_missing_venv_is_a_clear_error(proj):
    p = run_bat(proj, JARVIS_PORT=free_port())
    assert p.returncode == 2 and "missing-venv" in p.stdout
    assert "virtual environment not found" in launcher_log(proj)


def test_missing_env_file_is_a_clear_error(proj):
    (proj / ".env").unlink()
    p = run_bat(proj, JARVIS_PYTHONW=proj / "fake_server.cmd", JARVIS_PORT=free_port())
    assert p.returncode == 2 and "missing-env" in p.stdout and ".env not found" in launcher_log(proj)


# ---------------- supervision: restart after a crash ----------------
def test_clean_exit_is_not_restarted(proj):
    p = run_bat(proj, **fake_env(proj, "ok"))
    assert p.returncode == 0 and runs(proj) == 1
    log = launcher_log(proj)
    assert "Starting JARVIS" in log and "exit code 0" in log and "Restarting" not in log
    assert "fake server run 1 args: -m backend.run" in (proj / "data" / "logs" / "server.log").read_text()


def test_crash_is_restarted_then_recovers(proj):
    p = run_bat(proj, **fake_env(proj, "once"))
    assert p.returncode == 0 and runs(proj) == 2
    log = launcher_log(proj)
    assert "exit code 3" in log and "retry 1 of 3" in log and "giving up" not in log


def test_repeated_crashes_give_up_after_three_retries(proj):
    p = run_bat(proj, **fake_env(proj, "crash"))
    assert p.returncode == 3  # the last exit code is passed on
    assert runs(proj) == 4  # the first run + 3 restarts
    log = launcher_log(proj)
    assert all(f"retry {i} of 3" in log for i in (1, 2, 3)) and "retry 4" not in log
    assert "giving up after 3 restarts" in log


def test_retry_limit_is_configurable(proj):
    p = run_bat(proj, **fake_env(proj, "crash", JARVIS_MAX_RESTARTS=1))
    assert p.returncode == 3 and runs(proj) == 2
    p2 = run_bat(proj, **fake_env(proj, "crash", JARVIS_MAX_RESTARTS=0))
    assert p2.returncode == 3 and runs(proj) == 3  # one more run only (counter file is shared)


def test_default_restart_delay_is_one_minute_and_three_retries():
    text = (SCRIPTS / "start_jarvis.bat").read_text()
    assert 'set "DELAY=60"' in text and 'set "MAXRETRY=3"' in text


# ---------------- logs ----------------
def test_server_output_goes_to_server_log_and_big_logs_roll_over(proj):
    logs = proj / "data" / "logs"
    logs.mkdir(parents=True)
    (logs / "server.log").write_bytes(b"x" * (5 * 1024 * 1024 + 100))
    p = run_bat(proj, **fake_env(proj, "ok"))
    assert p.returncode == 0
    assert (logs / "server.log.1").exists() and (logs / "server.log.1").stat().st_size > 5 * 1024 * 1024
    assert (logs / "server.log").stat().st_size < 1000
    assert "fake server run 1" in (logs / "server.log").read_text()


def test_launcher_can_log_while_a_process_holds_server_log_open(proj):
    """Regression: a second launcher run must not fail just because the running server keeps server.log open."""
    logs = proj / "data" / "logs"
    logs.mkdir(parents=True)
    with open(logs / "server.log", "a") as holder, socket.socket() as s:  # stands in for the running server
        s.bind(("127.0.0.1", 0))
        s.listen()
        p = run_bat(proj, **fake_env(proj, "ok", JARVIS_PORT=s.getsockname()[1]))
        holder.write("still open\n")
    assert p.returncode == 0 and "already-running" in p.stdout and p.stderr.strip() == ""


# ---------------- register_task.ps1 ----------------
def ps(*args, timeout=60):
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", *args],
                          capture_output=True, text=True, timeout=timeout)


@pytest.mark.skipif(shutil.which("powershell.exe") is None, reason="PowerShell not available")
class TestRegisterTask:
    def test_scripts_parse_without_errors(self):
        for name in ("register_task.ps1", "test_autostart.ps1"):
            cmd = (f"$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
                   f"'{SCRIPTS / name}',[ref]$t,[ref]$e);if($e.Count){{$e|%{{$_.Message}};exit 1}}")
            p = ps("-Command", cmd)
            assert p.returncode == 0, p.stdout + p.stderr

    def test_dry_run_describes_the_task_without_creating_it(self):
        name = "JARVIS-pytest-dryrun"
        p = ps("-File", str(SCRIPTS / "register_task.ps1"), "-DryRun", "-TaskName", name)
        assert p.returncode == 0, p.stderr
        d = json.loads(p.stdout[p.stdout.index("{"):])
        assert d["TaskName"] == name
        assert d["Trigger"] == "MSFT_TaskLogonTrigger"  # "At log on"
        assert d["LogonType"] == "Interactive" and d["RunLevel"] == "Limited"  # not "whether logged on or not", no admin
        assert d["RestartCount"] == 3 and d["RestartInterval"] == "PT1M"
        assert d["ExecutionTimeLimit"] == "PT0S" and d["MultipleInstances"] == "IgnoreNew"
        assert "start_jarvis.bat" in d["Arguments"] and "exit $LASTEXITCODE" in d["Arguments"]
        assert d["WorkingDirectory"].endswith("jarvis") or Path(d["WorkingDirectory"]) == SCRIPTS.parent
        gone = ps("-Command", f"if (Get-ScheduledTask -TaskName '{name}' -ErrorAction SilentlyContinue) {{exit 1}}")
        assert gone.returncode == 0  # nothing was registered

    def test_unregister_of_a_missing_task_is_a_clean_no_op(self):
        p = ps("-File", str(SCRIPTS / "register_task.ps1"), "-Unregister", "-TaskName", "JARVIS-pytest-does-not-exist")
        assert p.returncode == 0 and "nothing to remove" in p.stdout

    def test_files_use_windows_line_endings_and_ascii(self):
        for name in ("start_jarvis.bat", "register_task.ps1", "test_autostart.ps1"):
            raw = (SCRIPTS / name).read_bytes()
            assert b"\n" in raw and raw.count(b"\n") == raw.count(b"\r\n"), f"{name} must use CRLF"
            assert all(c < 128 for c in raw), f"{name} must be ASCII"
