"""Cloud side of the laptop link: one authenticated laptop connection, and a blocking call() for worker threads."""
from __future__ import annotations

import asyncio
import json
import threading
import uuid
from datetime import datetime, timezone

from ..api.auth import token_matches
from ..core.db import connect

HELLO_TIMEOUT_SECONDS = 5
QUEUE_TTL_HOURS = 24


class LaptopOffline(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class LaptopLink:
    def __init__(self, token_hash: str, logger, hub=None) -> None:
        self.token_hash = token_hash
        self.logger = logger
        self.hub = hub
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: int | None = None
        self._ws = None
        self._conn_id: str | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self.info: dict = {"connected_at": None, "last_seen": None, "version": None}
        self.on_connect: list = []  # callables run in a worker thread after each successful connect

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._loop_thread = threading.get_ident()

    @property
    def connected(self) -> bool:
        return self._ws is not None

    def status(self) -> dict:
        return {"connected": self.connected, **self.info}

    # ---- calls from worker threads (the agent and the approval routes are sync) ----
    def call(self, op: str, payload: dict, timeout: float = 60) -> dict:
        if self._loop is None or not self.connected:
            raise LaptopOffline()
        if threading.get_ident() == self._loop_thread:
            raise RuntimeError("LaptopLink.call() must not run on the event loop thread")
        fut = asyncio.run_coroutine_threadsafe(self._call(op, payload, timeout), self._loop)
        return fut.result(timeout + 5)

    async def _call(self, op: str, payload: dict, timeout: float) -> dict:
        ws = self._ws
        if ws is None:
            raise LaptopOffline()
        rid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await ws.send_text(json.dumps({"type": "call", "id": rid, "op": op, **payload}, default=str))
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise TimeoutError(f"The laptop did not answer within {int(timeout)}s.") from None
        except LaptopOffline:
            raise
        except Exception:  # noqa: BLE001 - send failed: the connection is gone
            raise LaptopOffline() from None
        finally:
            self._pending.pop(rid, None)

    # ---- the /ws/laptop endpoint ----
    async def serve(self, ws, ip: str, guard) -> None:
        await ws.accept()
        wait = guard.retry_after(ip)
        if wait:
            self.logger.log("auth_blocked", "Laptop link from locked-out address refused", ip=ip, path="/ws/laptop",
                            retry_after=wait)
            await ws.close(code=4429)
            return
        try:
            hello = await asyncio.wait_for(ws.receive_json(), timeout=HELLO_TIMEOUT_SECONDS)
            ok = (isinstance(hello, dict) and hello.get("type") == "hello" and isinstance(hello.get("token"), str)
                  and token_matches(hello["token"], self.token_hash))
        except Exception:  # noqa: BLE001 - timeout, bad JSON, disconnect: all mean "not authenticated"
            hello, ok = {}, False
        if not ok:
            count, locked = guard.record_failure(ip)
            self.logger.log("auth_failed", "Rejected laptop link", ip=ip, path="/ws/laptop", failures_in_window=count)
            if locked:
                self.logger.log("auth_lockout", "Too many failed attempts; address locked out", ip=ip,
                                block_seconds=guard.block)
            try:
                await ws.close(code=4401)
            except Exception:  # noqa: BLE001
                pass
            return
        guard.record_success(ip)

        old = self._ws
        conn_id = uuid.uuid4().hex
        self._ws, self._conn_id = ws, conn_id
        self._fail_pending()
        if old is not None:  # a newer connection wins (e.g. the laptop reconnected before the old one timed out)
            try:
                await old.close(code=4000)
            except Exception:  # noqa: BLE001
                pass
        version = str(hello.get("version") or "")[:20]
        extra = hello.get("extra_folders")
        extra = [str(p)[:300] for p in extra[:20] if isinstance(p, str)] if isinstance(extra, list) else []
        self.info.update(connected_at=_now(), last_seen=_now(), version=version, extra_folders=extra)
        self.logger.log("laptop_connected", "Laptop linked", ip=ip, version=version)
        self._publish()
        await ws.send_json({"type": "ready"})
        for fn in list(self.on_connect):
            asyncio.get_running_loop().run_in_executor(None, fn)
        try:
            while True:
                msg = await ws.receive_json()
                self.info["last_seen"] = _now()
                if isinstance(msg, dict) and msg.get("type") == "result":
                    fut = self._pending.get(str(msg.get("id")))
                    if fut is not None and not fut.done():
                        res = msg.get("result")
                        fut.set_result(res if isinstance(res, dict) else {"ok": False, "error": "Bad laptop reply."})
        except Exception:  # noqa: BLE001 - disconnect or garbage: drop the connection
            pass
        finally:
            if self._conn_id == conn_id:
                self._ws, self._conn_id = None, None
                self._fail_pending()
                self.logger.log("laptop_disconnected", "Laptop link closed")
                self._publish()

    def _fail_pending(self) -> None:
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(LaptopOffline())
        self._pending.clear()

    def _publish(self) -> None:
        if self.hub is not None:
            self.hub.publish({"type": "laptop", "status": self.status()})


class LaptopQueue:
    """Changes asked for while the laptop was offline. They are NOT approvals: when the laptop links again each one is
    proposed normally (prepared and classified on the laptop) and then waits for the user's approval."""

    def __init__(self, db_path, logger) -> None:
        self.db_path = db_path
        self.logger = logger
        self._flush_lock = threading.Lock()

    def add(self, tool: str, args: dict, summary: str) -> str:
        qid = uuid.uuid4().hex
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO laptop_queue (id, created_at, tool, arguments, summary, status) "
                         "VALUES (?,?,?,?,?,'queued')", (qid, _now(), tool, json.dumps(args), summary))
        self.logger.log("laptop_job_queued", f"Queued for the laptop: {summary}", id=qid, tool=tool)
        return qid

    def expire_stale(self) -> None:
        cutoff = datetime.now(timezone.utc).timestamp() - QUEUE_TTL_HOURS * 3600
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT id, created_at, summary FROM laptop_queue WHERE status='queued'").fetchall()
            stale = [r for r in rows if datetime.fromisoformat(r["created_at"]).timestamp() < cutoff]
            for r in stale:
                conn.execute("UPDATE laptop_queue SET status='expired' WHERE id=? AND status='queued'", (r["id"],))
        for r in stale:
            self.logger.log("laptop_job_expired", f"Laptop job expired: {r['summary']}", id=r["id"])

    def queued(self) -> list[dict]:
        self.expire_stale()
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT id, created_at, tool, summary FROM laptop_queue WHERE status='queued' "
                                "ORDER BY created_at ASC").fetchall()
        return [dict(r) for r in rows]

    def flush(self, approvals) -> int:
        """Propose every queued job (in order). Runs in a worker thread after the laptop links."""
        if not self._flush_lock.acquire(blocking=False):
            return 0
        try:
            self.expire_stale()
            with connect(self.db_path) as conn:
                rows = conn.execute("SELECT * FROM laptop_queue WHERE status='queued' ORDER BY created_at ASC").fetchall()
            done = 0
            for r in rows:
                result = approvals.propose(r["tool"], json.loads(r["arguments"]))
                if result.get("status") == "queued_for_laptop":  # the laptop dropped off again: stop, keep the rest
                    with connect(self.db_path) as conn:  # propose() queued a copy; keep only the original
                        conn.execute("DELETE FROM laptop_queue WHERE id=?", (result.get("queue_id"),))
                    break
                status = "proposed" if result.get("ok") else "failed"
                with connect(self.db_path) as conn:
                    conn.execute("UPDATE laptop_queue SET status=?, action_id=?, error=? WHERE id=?",
                                 (status, result.get("action_id"), result.get("error"), r["id"]))
                self.logger.log(f"laptop_job_{status}", f"Laptop job {status}: {r['summary']}", id=r["id"],
                                action_id=result.get("action_id"), error=result.get("error"))
                done += 1
            return done
        finally:
            self._flush_lock.release()
