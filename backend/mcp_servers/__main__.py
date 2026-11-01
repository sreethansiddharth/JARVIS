"""JARVIS skills as MCP servers (v1.17) - one server per skill, over stdio.

    .venv\\Scripts\\python -m backend.mcp_servers keygen        # once: make the MCP key (kept in Windows Credential Manager)
    .venv\\Scripts\\python -m backend.mcp_servers study         # run the 'study' skill server (an MCP client starts this)
    .venv\\Scripts\\python -m backend.mcp_servers config        # print the config block for Claude Desktop / Claude Code

Skills: study, reminders, gmail, files. Each server is a thin client of the RUNNING JARVIS (its local API), so every
rule lives in one place: read tools run, changes become approval cards in your dashboard, nothing outbound is exposed.
"""
from __future__ import annotations

import json
import sys

import httpx

from ..core.config import PROJECT_ROOT

KEYRING_SERVICE = "JARVIS MCP"


def _port() -> int:
    try:
        for line in (PROJECT_ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("JARVIS_PORT="):
                return int(line.split("=", 1)[1].split("#")[0].strip())
    except (OSError, ValueError):
        pass
    return 5000


def _key() -> str:
    import keyring

    k = keyring.get_password(KEYRING_SERVICE, "key")
    if not k:
        sys.exit("No MCP key yet. Run: .venv\\Scripts\\python -m backend.mcp_servers keygen")
    return k


def _call(skill: str, tool: str, args: dict) -> str:
    try:
        r = httpx.post(f"http://127.0.0.1:{_port()}/api/mcp/call", headers={"X-JARVIS-MCP-Key": _key()},
                       json={"skill": skill, "tool": tool, "args": {k: v for k, v in args.items() if v not in (None, "")}},
                       timeout=180)
    except httpx.HTTPError:
        return "JARVIS isn't running on this PC. Start it, then try again."
    if r.status_code != 200:
        return f"JARVIS refused: {r.json().get('detail', r.status_code) if r.headers.get('content-type', '').startswith('application/json') else r.status_code}"
    return json.dumps(r.json(), ensure_ascii=False, default=str)


def build(skill: str):
    from mcp.server.mcpserver import MCPServer

    srv = MCPServer(name=f"jarvis-{skill}", instructions=(
        "Tools from the user's personal assistant JARVIS. Read tools answer directly; anything that changes something "
        "only creates an approval card the user decides on in the JARVIS dashboard - tell them that."))

    if skill == "study":
        @srv.tool(description="List the user's study documents (textbooks, slides).")
        def study_list_documents() -> str:
            return _call(skill, "study_list_documents", {})

        @srv.tool(description="Answer a question from the user's study documents, grounded in one section, with a page "
                              "citation. mode: 'explain' or 'quick'. document: optional name filter.")
        def study_ask(question: str, document: str = "", mode: str = "explain") -> str:
            return _call(skill, "study_ask", {"question": question, "document": document, "mode": mode})

        @srv.tool(description="Start a 3-question quiz on a topic from the user's study documents.")
        def study_quiz(topic: str, document: str = "") -> str:
            return _call(skill, "study_quiz", {"topic": topic, "document": document})

        @srv.tool(description="Check an answer to the current quiz question.")
        def study_quiz_answer(quiz_id: str, answer: str) -> str:
            return _call(skill, "study_quiz_answer", {"quiz_id": quiz_id, "answer": answer})

    elif skill == "reminders":
        @srv.tool(description="List the user's scheduled reminders.")
        def list_reminders() -> str:
            return _call(skill, "list_reminders", {})

        @srv.tool(description="Propose a reminder (the user approves it in JARVIS). when = local time YYYY-MM-DDTHH:MM.")
        def add_reminder(text: str, when: str, source: str = "") -> str:
            return _call(skill, "add_reminder", {"text": text, "when": when, "source": source})

        @srv.tool(description="Propose cancelling a reminder by id (the user approves it in JARVIS).")
        def cancel_reminder(reminder_id: str) -> str:
            return _call(skill, "cancel_reminder", {"reminder_id": reminder_id})

    elif skill == "gmail":
        @srv.tool(description="Search the user's Gmail (read-only; masked snippets; security/banking mail hidden).")
        def gmail_search(email_query: str, max_results: int = 5) -> str:
            return _call(skill, "gmail_search", {"email_query": email_query, "max_results": max_results})

        @srv.tool(description="Read one email by id (read-only, shortened, numbers masked).")
        def gmail_read(message_id: str) -> str:
            return _call(skill, "gmail_read", {"message_id": message_id})

        @srv.tool(description="Deadlines mentioned in recent emails (only the dated sentences).")
        def gmail_deadlines(days: int = 14) -> str:
            return _call(skill, "gmail_deadlines", {"days": days})

    elif skill == "files":
        @srv.tool(description="List a folder in the user's JARVIS workspace (or allowed folders).")
        def list_directory(path: str = ".") -> str:
            return _call(skill, "list_directory", {"path": path})

        @srv.tool(description="Read a text file in the user's JARVIS workspace (or allowed folders).")
        def read_file(path: str) -> str:
            return _call(skill, "read_file", {"path": path})

        @srv.tool(description="Propose creating a folder (the user approves it in JARVIS).")
        def create_folder(path: str) -> str:
            return _call(skill, "create_folder", {"path": path})

        @srv.tool(description="Propose writing a file (the user approves the exact content in JARVIS).")
        def write_file(path: str, content: str) -> str:
            return _call(skill, "write_file", {"path": path, "content": content})
    else:
        sys.exit(f"Unknown skill '{skill}'. Skills: study, reminders, gmail, files.")
    return srv


def main(argv=None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        sys.exit(__doc__)
    cmd = args[0]
    if cmd == "keygen":
        import keyring

        from ..api.routes.mcp_gateway import new_key
        from ..core.config import load_settings_or_exit
        from ..core.db import init_db

        s = load_settings_or_exit()
        init_db(s.jarvis_db_path)
        keyring.set_password(KEYRING_SERVICE, "key", new_key(s.jarvis_db_path))
        print("MCP key created and saved in Windows Credential Manager (any old key no longer works).")
        return
    if cmd == "config":
        py = str(PROJECT_ROOT / ".venv" / "Scripts" / "python.exe")
        cfg = {"mcpServers": {f"jarvis-{s}": {"command": py, "args": ["-m", "backend.mcp_servers", s], "cwd": str(PROJECT_ROOT)}
                              for s in ("study", "reminders", "gmail", "files")}}
        print(json.dumps(cfg, indent=2))
        return
    build(cmd).run("stdio")


if __name__ == "__main__":
    main()
