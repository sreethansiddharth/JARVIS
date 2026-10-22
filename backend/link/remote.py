"""Cloud tool registry: the same tools and schemas, but the ones that need the laptop's disk run on the laptop."""
from __future__ import annotations

from ..security.policy import Classification
from ..tools.registry import Prepared, ToolContext, ToolRegistry
from .cloud import LaptopLink, LaptopOffline

# Tools the cloud runs itself: they touch no files. Everything else runs on the laptop.
CLOUD_TOOLS = {"get_current_time", "web_search", "draft_whatsapp", "draft_email", "remember", "forget", "recall"}
LAPTOP_OFFLINE_READ = ("The laptop is offline, so its files, folders and git can't be reached right now. Tell the "
                       "user; this works again once the laptop is on and linked.")
READ_TIMEOUT = 60
PREPARE_TIMEOUT = 60
RUN_TIMEOUT = 900  # installs and git pushes can be slow


class RemoteRegistry(ToolRegistry):
    def __init__(self, link: LaptopLink, cloud_tools: set[str] | None = None) -> None:
        super().__init__()
        self.link = link
        self.cloud_tools = set(CLOUD_TOOLS if cloud_tools is None else cloud_tools)

    def needs_laptop(self, name: str) -> bool:
        return name in self._tools and name not in self.cloud_tools

    def laptop_online(self) -> bool:
        return self.link.connected

    def _call(self, op: str, payload: dict, timeout: float) -> dict:
        try:
            return self.link.call(op, payload, timeout)
        except LaptopOffline:
            return {"ok": False, "error": LAPTOP_OFFLINE_READ, "laptop_offline": True}
        except TimeoutError as e:
            return {"ok": False, "error": f"{e} Check the laptop's activity log for what happened."}

    def execute(self, name: str, args, ctx: ToolContext) -> dict:
        if not self.needs_laptop(name):
            return super().execute(name, args, ctx)
        tool, clean, err = self._validate(name, args)  # validate here too, so garbage never crosses the link
        if err:
            return err
        if tool.risk != "read":
            return {"ok": False, "error": "This tool changes things and requires approval; it cannot run directly."}
        return self._call("execute", {"name": name, "args": clean}, READ_TIMEOUT)

    def prepare(self, name: str, args, ctx: ToolContext, sensitive: list[str] | None = None):
        if not self.needs_laptop(name):
            return super().prepare(name, args, ctx)
        tool, clean, err = self._validate(name, args)
        if err:
            return None, None, None, err
        if tool.risk == "read":
            return None, None, None, {"ok": False, "error": f"'{name}' is a read tool and needs no approval."}
        r = self._call("prepare", {"name": name, "args": clean, "sensitive": sensitive or []}, PREPARE_TIMEOUT)
        if not r.get("ok"):
            return None, None, None, r
        try:
            c = r["classification"]
            prepared = Prepared(op=str(r["op"]), summary=str(r["summary"]), paths=[str(p) for p in r["paths"]],
                                preview=r.get("preview"), confirm_name=r.get("confirm_name"),
                                classification=Classification(int(c["tier"]), str(c["mode"]), c.get("project"),
                                                              list(c.get("reasons") or [])))
        except (KeyError, TypeError, ValueError):  # fail closed on a malformed reply
            return None, None, None, {"ok": False, "error": "The laptop sent a malformed answer; nothing was proposed."}
        if prepared.classification.tier not in (1, 2, 3) or prepared.classification.mode not in ("batch", "safe"):
            return None, None, None, {"ok": False, "error": "The laptop sent a malformed answer; nothing was proposed."}
        return tool, clean, prepared, None

    def run_approved(self, name: str, stored_args: dict, approved_paths: list[str], ctx: ToolContext) -> dict:
        if not self.needs_laptop(name):
            return super().run_approved(name, stored_args, approved_paths, ctx)
        tool, clean, err = self._validate(name, stored_args)
        if err:
            return err
        return self._call("run_approved", {"name": name, "args": clean, "paths": list(approved_paths)}, RUN_TIMEOUT)

    def validate(self, name: str, args):
        """Schema check only (used to queue a change while the laptop is offline)."""
        return self._validate(name, args)
