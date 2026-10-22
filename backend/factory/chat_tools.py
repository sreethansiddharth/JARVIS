"""Chat tools so JARVIS can list and run DEPLOYED Agent Factory agents. Building, testing and deploying agents stays
in the Agent Factory page; a run's file saves still become approval cards."""
from __future__ import annotations

from ..tools.registry import Tool, ToolContext, ToolError
from .service import FactoryError

TOOL_NAMES = {"factory_list_agents", "factory_run_agent"}
RUN_WAIT_SECONDS = 120


def make_tools(service) -> list[Tool]:
    def list_agents(ctx: ToolContext) -> dict:
        out = []
        for org in service.store.orgs():
            for a in service.store.agents(org["id"], "deployed"):
                cfg = service.store.version(org["id"], a["id"], a["deployed_version"])["config"]
                out.append({"agent_id": a["id"], "name": a["name"], "organization": org["name"],
                            "purpose": cfg["purpose"], "inputs": [i["name"] for i in cfg["inputs"]]})
        return {"agents": out, "note": "Only deployed agents are listed. Drafts are built and tested in Agent Factory."}

    def run_agent(ctx: ToolContext, agent_id: str, input: dict) -> dict:
        agent = service.store.find_agent(agent_id) or service.store.agent_by_name(None, agent_id)
        if agent is None:
            raise ToolError("No such Agent Factory agent. Call factory_list_agents for the ids.")
        try:
            run = service.run_and_wait(agent["org_id"], agent["id"], input, timeout=RUN_WAIT_SECONDS)
        except FactoryError as e:
            raise ToolError(e.message) from None
        res = {"run_id": run["id"], "status": run["status"], "output": run.get("output"), "error": run.get("error")}
        if run["status"] in ("queued", "running"):
            res["note"] = "Still running; the result will appear in Agent Factory -> Runs."
        if run["status"] == "needs_review":
            res["note"] = "The agent sent this case to the human review queue in Agent Factory."
        if run.get("approvals"):
            res["proposed_saves"] = [a["summary"] for a in run["approvals"]]
            res["note"] = (res.get("note", "") + " File saves it proposed wait for the user's approval.").strip()
        return res

    return [
        Tool(name="factory_list_agents",
             description="List the deployed Agent Factory agents (AI agents built for the user's businesses) with their "
                         "ids and inputs.",
             parameters={"type": "object", "properties": {}, "additionalProperties": False},
             risk="read", handler=list_agents),
        Tool(name="factory_run_agent",
             description="Run one DEPLOYED Agent Factory agent and return its result. `input` uses the agent's input "
                         "names, e.g. {\"question\": \"...\"}. It uses that organization's model-call budget.",
             parameters={"type": "object", "properties": {
                 "agent_id": {"type": "string", "maxLength": 80},
                 "input": {"type": "object", "additionalProperties": {"type": "string", "maxLength": 20000}}},
                 "required": ["agent_id", "input"], "additionalProperties": False},
             risk="read", handler=run_agent),
    ]
