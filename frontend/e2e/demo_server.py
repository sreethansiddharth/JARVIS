"""Demo server for browser e2e: the real app with a scripted fake model (no Gemini key needed)."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1])          # project root
STATE = Path(sys.argv[2])         # temp dir for workspace/db/logs
PORT = int(sys.argv[3])
TOKEN = "e2e-token-0123456789"
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402

from backend.api.auth import hash_token  # noqa: E402
from backend.api.main import create_app  # noqa: E402
from backend.core.config import Settings  # noqa: E402
from backend.core.llm import LLMResponse, ToolCall  # noqa: E402


class Demo:
    def generate(self, messages, tools, system):
        last = messages[-1]
        if last["role"] == "tool":
            r = last["result"]
            if r.get("status") == "awaiting_approval":
                return LLMResponse(text="I've proposed: " + r["summary"] + " Nothing changes until you approve.")
            return LLMResponse(text="Result: " + json.dumps(r)[:300])
        t = last["text"]
        if t.startswith("[System notice]"):
            return LLMResponse(text="Noted - " + ("that is done." if "executed" in t else "understood."))
        if m := re.match(r"make folder (\S+)", t):
            return LLMResponse(calls=[ToolCall("create_folder", {"path": m.group(1)})])
        if m := re.match(r"write (\S+)", t):
            return LLMResponse(calls=[ToolCall("write_file", {"path": m.group(1), "content": "hello\nworld\n"})])
        if m := re.match(r"delete (\S+)", t):
            return LLMResponse(calls=[ToolCall("delete_path", {"path": m.group(1)})])
        if m := re.match(r"remember (\w+): (.+)", t):
            return LLMResponse(calls=[ToolCall("remember", {"category": m.group(1), "content": m.group(2)})])
        if "what do you remember" in t:
            notes = [ln for ln in system.splitlines() if ln.startswith("- #")]
            return LLMResponse(text="I remember: " + " | ".join(notes) if notes else "I have nothing saved.")
        if t == "trigger wake":
            app.state.hub.publish({"type": "wake"})  # what the real wake-word service would publish
            return LLMResponse(text="wake sent")
        if m := re.match(r"setup project (\S+)", t):
            return LLMResponse(calls=[ToolCall("create_project", {"name": m.group(1), "template": "python-basic"})])
        if m := re.match(r"git status (\S+)", t):
            return LLMResponse(calls=[ToolCall("git_status", {"path": m.group(1)})])
        if m := re.match(r"git init (\S+)", t):
            return LLMResponse(calls=[ToolCall("git_init", {"path": m.group(1)})])
        if m := re.match(r"git add (\S+)", t):
            return LLMResponse(calls=[ToolCall("git_add", {"path": m.group(1), "files": ["."]})])
        if m := re.match(r"git commit (\S+): (.+)", t):
            return LLMResponse(calls=[ToolCall("git_commit", {"path": m.group(1), "message": m.group(2)})])
        if "list" in t:
            return LLMResponse(calls=[ToolCall("list_directory", {"path": "."})])
        return LLMResponse(text="You said: " + t)


class FakeSTT:
    """Stands in for Gemini transcription and records what the browser uploaded."""

    def transcribe(self, audio, mime):
        (STATE / "stt_calls.json").write_text(json.dumps({"mime": mime, "bytes": len(audio), "riff": audio[:4] == b"RIFF"}))
        return "hello from voice"


class ProjectDemo:
    """Scripted planner / builder / integration agents for the Project Builder flow."""

    PLAN = {"name": "webdemo", "summary": "A tiny demo", "integration_checks": [], "versions": [{
        "name": "Core", "folder": "v1-core", "scope": "A tiny module", "deliverables": ["mod.py"], "depends_on": [],
        "checks": ["python -m py_compile mod.py"], "acceptance": ["It compiles"]}]}

    def generate(self, messages, tools, system):
        if "PLANNING agent" in system:
            return LLMResponse(calls=[ToolCall("submit_plan", self.PLAN)])
        done_tools = [m["name"] for m in messages if m["role"] == "tool"]
        if "AGENT: integration" in system:
            if "run_checks" not in done_tools:
                return LLMResponse(calls=[ToolCall("run_checks", {})])
            if "submit_report" not in done_tools:
                return LLMResponse(calls=[ToolCall("submit_report", {"how_to_run": "python v1-core/mod.py"})])
            return LLMResponse(text="done")
        if "write_file" not in done_tools:
            return LLMResponse(calls=[ToolCall("write_file", {"path": "v1-core/mod.py", "content": "VALUE = 1\n"})])
        if "run_checks" not in done_tools:
            return LLMResponse(calls=[ToolCall("run_checks", {})])
        return LLMResponse(text="done")


settings = Settings(
    _env_file=None,
    jarvis_token_hash=hash_token(TOKEN),
    jarvis_workspace=STATE / "workspace",
    jarvis_log_dir=STATE / "logs",
    jarvis_db_path=STATE / "jarvis.db",
    jarvis_port=PORT,
    gemini_api_key="x" * 20,
    gemini_model="demo",
)
app = create_app(settings, llm=Demo(), transcriber=FakeSTT(), project_llms={"builder": ProjectDemo()})
uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
