"""Laptop side of the link: dial out to the cloud, answer its requests with this PC's registry, reconnect forever.

The laptop decides everything about safety here, exactly as in local mode: the sandbox, the tier (policy.classify with
this PC's sensitive folders), and the re-validation before an approved change runs.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

from ..core.config import VERSION
from ..security import policy
from ..security.sandbox import SandboxError, resolve_safe_path

MAX_MESSAGE_BYTES = 8 * 1024 * 1024
RETRY_MAX_SECONDS = 60
AUTH_RETRY_SECONDS = 300  # wrong link secret: retry slowly so the cloud's lockout is not triggered


def ws_url(cloud_url: str) -> str:
    scheme, _, rest = cloud_url.rstrip("/").partition("://")
    return ("wss" if scheme == "https" else "ws") + "://" + rest + "/ws/laptop"


class LinkClient:
    def __init__(self, cloud_url: str, token: str, registry, ctx, approvals, logger) -> None:
        self.url = ws_url(cloud_url)
        self.token = token
        self.registry = registry
        self.ctx = ctx
        self.approvals = approvals  # this PC's ApprovalService: sensitive folders and protected roots
        self.logger = logger
        self.connected = False
        self.last_error: str | None = None
        self.connected_at: str | None = None
        self._task: asyncio.Task | None = None

    def status(self) -> dict:
        return {"url": self.url.rsplit("/ws/laptop", 1)[0].replace("wss://", "https://"), "connected": self.connected,
                "connected_at": self.connected_at, "last_error": self.last_error}

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self.run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def run(self) -> None:
        import websockets

        delay = 1
        while True:
            try:
                async with websockets.connect(self.url, max_size=MAX_MESSAGE_BYTES, open_timeout=15,
                                              ping_interval=20, ping_timeout=20) as ws:
                    await ws.send(json.dumps({"type": "hello", "token": self.token, "version": VERSION,
                                              "extra_folders": [str(p) for p in self.ctx.extra_roots]}))
                    first = json.loads(await asyncio.wait_for(ws.recv(), 10))
                    if not isinstance(first, dict) or first.get("type") != "ready":
                        raise ConnectionError("cloud did not accept the link")
                    self.connected, self.last_error, delay = True, None, 1
                    self.connected_at = datetime.now(timezone.utc).isoformat()
                    self.logger.log("cloud_link_up", "Linked to the cloud server", url=self.status()["url"])
                    async for raw in ws:
                        try:
                            msg = json.loads(raw)
                        except ValueError:
                            continue
                        if isinstance(msg, dict) and msg.get("type") == "call":
                            asyncio.create_task(self._answer(ws, msg))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - offline, DNS, refused, closed: just try again later
                code = getattr(getattr(e, "rcvd", None), "code", None)
                if code == 4401:
                    self.last_error = "The cloud rejected the link secret (JARVIS_LINK_TOKEN)."
                    delay = AUTH_RETRY_SECONDS
                elif code == 4429:
                    self.last_error = "The cloud has locked this address out for a while."
                    delay = AUTH_RETRY_SECONDS
                else:
                    self.last_error = f"{type(e).__name__}: {str(e)[:120]}"
            if self.connected:
                self.connected = False
                self.logger.log("cloud_link_down", "Cloud link lost; retrying", error=self.last_error)
            await asyncio.sleep(delay)
            if delay < RETRY_MAX_SECONDS:
                delay = min(delay * 2, RETRY_MAX_SECONDS)

    async def _answer(self, ws, msg: dict) -> None:
        try:
            result = await asyncio.to_thread(self.handle, msg)
        except Exception as e:  # noqa: BLE001 - never leak a stack trace to the cloud
            result = {"ok": False, "error": f"The laptop hit an error ({type(e).__name__})."}
        try:
            await ws.send(json.dumps({"type": "result", "id": msg.get("id"), "result": result}, default=str))
        except Exception:  # noqa: BLE001 - connection gone; the cloud fails the call itself
            pass

    # ---- the four requests (sync; run in a worker thread) ----
    def handle(self, msg: dict) -> dict:
        op, name, args = msg.get("op"), msg.get("name"), msg.get("args")
        if op == "execute":
            self.logger.log("cloud_request", f"Cloud asked to run {name}", tool=name)
            return self.registry.execute(name, args, self.ctx)
        if op == "prepare":
            return self._prepare(name, args, msg.get("sensitive") or [])
        if op == "run_approved":
            paths = msg.get("paths")
            if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths) or not isinstance(args, dict):
                return {"ok": False, "error": "Malformed request."}
            result = self.registry.run_approved(name, args, paths, self.ctx)
            self.logger.log("cloud_action_run", f"Ran a change approved in the cloud: {name}", tool=name, paths=paths,
                            ok=bool(result.get("ok")), error=result.get("error"))
            return result
        if op == "resolve_path":
            try:
                return {"ok": True, "path": str(resolve_safe_path(str(msg.get("path") or ""), self.ctx.workspace))}
            except SandboxError as e:
                return {"ok": False, "error": str(e)}
        return {"ok": False, "error": "Unknown request."}

    def _prepare(self, name, args, sensitive: list) -> dict:
        tool, clean, prepared, err = self.registry.prepare(name, args, self.ctx)
        if err:
            return err
        folders = list(self.approvals.sensitive_folders())
        folders += [Path(s) for s in sensitive if isinstance(s, str) and s.strip()]
        cls = policy.classify(prepared, self.ctx.workspace, folders, self.approvals.protected_roots)
        self.logger.log("cloud_request", f"Cloud proposed: {prepared.summary}", tool=name, tier=cls.tier,
                        mode=cls.mode, paths=prepared.paths)
        return {"ok": True, "op": prepared.op, "summary": prepared.summary, "paths": prepared.paths,
                "preview": prepared.preview, "confirm_name": prepared.confirm_name,
                "classification": {"tier": cls.tier, "mode": cls.mode, "project": cls.project,
                                   "reasons": cls.reasons}}
