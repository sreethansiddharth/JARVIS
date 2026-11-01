"""The MCP gateway (v1.17): what JARVIS's MCP servers (backend/mcp_servers) call.

"One MCP server per skill" (study, reminders, gmail, files) so Claude Desktop/Code, Gemini clients or any MCP client
can use JARVIS's skills. The rules, enforced HERE:
- Only from this PC (loopback) and only with the MCP key (separate from your dashboard token; stored hashed).
- Only the tools listed for that skill. Read tools run; anything that changes something becomes an APPROVAL CARD
  ("MCP: <skill>") in your dashboard - an outside agent can never approve.
- Nothing that sends data off the PC is exposed (lethal trifecta: an outside agent + your private data + an outbound
  channel). send_whatsapp, web search etc. are simply not on the list.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ...security import trifecta
from ..security import client_ip, is_loopback

router = APIRouter(prefix="/mcp")
KEY_SETTING = "mcp_key_hash"
SKILLS: dict[str, list[str]] = {
    "study": ["study_list_documents", "study_ask", "study_quiz", "study_quiz_answer"],
    "reminders": ["list_reminders", "add_reminder", "cancel_reminder"],
    "gmail": ["gmail_search", "gmail_read", "gmail_deadlines"],
    "files": ["list_directory", "read_file", "create_folder", "write_file"],
}


class CallIn(BaseModel):
    skill: str = Field(max_length=40)
    tool: str = Field(max_length=60)
    args: dict = Field(default_factory=dict)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def new_key(db_path) -> str:
    """Create (or replace) the MCP key. Only its hash is stored; the key is returned once."""
    from ...core.db import connect

    key = "jmcp_" + secrets.token_urlsafe(32)
    with connect(db_path) as conn:
        conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (KEY_SETTING, _hash(key)))
    return key


def _check(request: Request) -> None:
    from ...core.db import connect

    ip = client_ip(request.client.host if request.client else None, request.headers.get("x-forwarded-for"))
    if not is_loopback(ip):
        raise HTTPException(403, "The MCP gateway only answers on this PC.")
    given = request.headers.get("x-jarvis-mcp-key", "")
    with connect(request.app.state.settings.jarvis_db_path) as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (KEY_SETTING,)).fetchone()
    if not row or not given or not hmac.compare_digest(_hash(given), row["value"]):
        request.app.state.logger.log("mcp_refused", "MCP call with a missing or wrong key", ip=ip)
        raise HTTPException(401, "Missing or wrong MCP key.")


@router.get("/skills")
def skills(request: Request):
    _check(request)
    reg = request.app.state.approvals.registry
    return {"skills": {s: [{"name": t, "description": reg.get(t).description, "parameters": reg.get(t).parameters,
                            "changes_something": reg.get(t).risk != "read"}
                           for t in tools if reg.get(t) is not None] for s, tools in SKILLS.items()}}


@router.post("/call")
def call(body: CallIn, request: Request):
    _check(request)
    if body.tool not in SKILLS.get(body.skill, []):
        raise HTTPException(404, f"'{body.tool}' is not part of the '{body.skill}' skill.")
    if trifecta.OUTBOUND in trifecta.labels(body.tool):  # belt and braces: never an outbound channel for outsiders
        raise HTTPException(403, "Tools that send data off this PC are not available over MCP.")
    reg, approvals = request.app.state.approvals.registry, request.app.state.approvals
    tool = reg.get(body.tool)
    if tool is None:
        raise HTTPException(404, f"'{body.tool}' isn't available (is that feature turned on?).")
    request.app.state.logger.log("mcp_call", f"MCP {body.skill}: {body.tool}", skill=body.skill, tool=body.tool)
    if tool.risk == "read":
        result = reg.execute(body.tool, body.args, approvals.ctx)
        if isinstance(result.get("card"), str):  # e.g. a study answer: the client gets the full grounded text
            result = {**{k: v for k, v in result.items() if k not in ("card", "note")}, "answer": result["card"]}
        return result
    res = approvals.propose(body.tool, body.args, project_id=f"mcp:{body.skill}", agent_id=body.skill,
                            influenced=True)  # an outside agent asked: the user checks the exact content
    if res.get("status") == "awaiting_approval":
        request.app.state.hub.publish({"type": "approvals_changed"})
        res["note"] = "Nothing has changed. The user must approve this in the JARVIS dashboard."
    return res
