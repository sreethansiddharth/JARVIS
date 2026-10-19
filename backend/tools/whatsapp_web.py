"""Send WhatsApp messages from the user's own account through WhatsApp Web (opt-in, JARVIS_WHATSAPP_SEND=true).

How it works: the user links WhatsApp once by scanning a QR code shown in Settings (exactly like adding WhatsApp
Web on a computer). The session lives in a private Edge profile under data/. Every message is a Tier 3 / Safe-mode
action: nothing is sent until the user taps Approve on a card showing the exact number and text. Then a hidden Edge
window opens web.whatsapp.com/send?phone=...&text=..., presses Send, and waits until WhatsApp shows the message as
sent before reporting success.

WhatsApp does not officially support automating WhatsApp Web; this is meant for a few personal messages, never bulk
sending (there is a daily cap). One browser job runs at a time.
"""
from __future__ import annotations

import base64
import json
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Protocol
from urllib.parse import quote

WA_URL = "https://web.whatsapp.com/"
# A normal Edge identity: WhatsApp Web treats the default "HeadlessChrome" user agent as an unsupported browser.
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/155.0.0.0 Safari/537.36 Edg/155.0.0.0")
LINK_TIMEOUT = 180  # seconds the QR stays up for scanning
LOAD_TIMEOUT = 75  # seconds to wait for a chat to open
SENT_TIMEOUT = 45  # seconds to wait for the "sent" tick

# WhatsApp Web changes its markup now and then, so each thing has several fallbacks.
SEL_LOGGED_IN = "#pane-side, [aria-label='Chat list'], [data-icon='new-chat-outline'], [data-icon='chat']"
SEL_QR = "canvas"
SEL_COMPOSE = ("footer div[contenteditable='true'], div[contenteditable='true'][aria-placeholder='Type a message'], "
               "div[contenteditable='true'][aria-label='Type a message']")
SEL_SEND_BTN = "button[aria-label='Send'], [data-icon='send'], [data-icon='wds-ic-send-filled']"
SEL_OUT = "div.message-out"
SEL_PENDING = "[data-icon='msg-time']"
SEL_TICK = "[data-icon='msg-check'], [data-icon='msg-dblcheck'], [data-icon='msg-dblcheck-ack']"
INVALID_TEXT = "Phone number shared via url is invalid"


class WhatsAppError(Exception):
    pass


class Runner(Protocol):
    """Does the browser work. The real one drives Edge; tests use a fake."""

    def link(self, profile: Path, on_qr: Callable[[bytes], None], should_stop: Callable[[], bool]) -> bool: ...

    def send(self, profile: Path, number: str, text: str) -> dict: ...


class PlaywrightRunner:
    def _open(self, pw, profile: Path):
        profile.mkdir(parents=True, exist_ok=True)
        ctx = pw.chromium.launch_persistent_context(
            str(profile), channel="msedge", headless=True, user_agent=USER_AGENT,
            viewport={"width": 1280, "height": 900}, locale="en-US")
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        return ctx, page

    def link(self, profile: Path, on_qr: Callable[[bytes], None], should_stop: Callable[[], bool]) -> bool:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            ctx, page = self._open(pw, profile)
            try:
                page.goto(WA_URL, wait_until="domcontentloaded", timeout=60000)
                end = time.time() + LINK_TIMEOUT
                while time.time() < end and not should_stop():
                    if page.locator(SEL_LOGGED_IN).count():
                        time.sleep(4)  # let WhatsApp finish saving the session before the browser closes
                        return True
                    qr = page.locator(SEL_QR)
                    if qr.count():
                        try:
                            on_qr(qr.first.locator("xpath=..").screenshot(timeout=5000))
                        except Exception:  # noqa: BLE001 - the QR re-renders; try again next round
                            pass
                    time.sleep(1.5)
                return False
            finally:
                ctx.close()

    def send(self, profile: Path, number: str, text: str) -> dict:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            ctx, page = self._open(pw, profile)
            try:
                page.goto(f"{WA_URL}send?phone={number}&text={quote(text, safe='')}", wait_until="domcontentloaded",
                          timeout=60000)
                end = time.time() + LOAD_TIMEOUT
                box = None
                while time.time() < end:
                    if page.get_by_text(INVALID_TEXT).count():
                        raise WhatsAppError(f"WhatsApp says +{number} is not on WhatsApp (or the number is wrong).")
                    if page.locator(SEL_QR).count() and not page.locator(SEL_LOGGED_IN).count():
                        raise WhatsAppError("NOT_LINKED")
                    c = page.locator(SEL_COMPOSE)
                    if c.count() and text.split("\n")[0][:20].strip() in (c.last.inner_text() or ""):
                        box = c.last
                        break
                    time.sleep(1)
                if box is None:
                    raise WhatsAppError("WhatsApp Web did not open the chat in time. Nothing was sent.")
                before = page.locator(SEL_OUT).count()
                btn = page.locator(SEL_SEND_BTN)
                if btn.count():
                    btn.last.click()
                else:
                    box.press("Enter")
                # wait until a new outgoing message shows a tick (sent), not the clock (still sending)
                end = time.time() + SENT_TIMEOUT
                while time.time() < end:
                    outs = page.locator(SEL_OUT)
                    if outs.count() > before:
                        last = outs.last
                        if last.locator(SEL_TICK).count() and not last.locator(SEL_PENDING).count():
                            time.sleep(1)
                            return {"sent": True, "confirmed": True}
                    time.sleep(0.5)
                # not confirmed: keep the window open a little longer so a queued message can still go out
                time.sleep(10)
                outs = page.locator(SEL_OUT)
                if outs.count() > before and not outs.last.locator(SEL_PENDING).count():
                    return {"sent": True, "confirmed": False}
                raise WhatsAppError("The message was handed to WhatsApp but it did not confirm sending. Check your phone "
                                    "before trying again, so it is not sent twice.")
            finally:
                ctx.close()


class WhatsAppService:
    """Link state + a single browser job at a time. Thread-safe."""

    def __init__(self, data_dir: Path, daily_cap: int = 30, runner: Runner | None = None, logger=None) -> None:
        self.dir = Path(data_dir)
        self.profile = self.dir / "profile"
        self.marker = self.dir / "linked.json"
        self.daily_cap = daily_cap
        self.runner = runner or PlaywrightRunner()
        self.logger = logger
        self._job = threading.Lock()
        self._state_lock = threading.RLock()
        self._linking = False
        self._stop_link = threading.Event()
        self._qr: bytes | None = None
        self._qr_at: float = 0
        self._error: str | None = None
        self.counter = self.dir / "sent.json"  # survives restarts, so the daily cap does too

    # ---------------- state ----------------
    def linked(self) -> bool:
        return self.marker.is_file()

    def status(self) -> dict:
        with self._state_lock:
            qr = self._qr if self._linking else None
            return {
                "linked": self.linked(),
                "linked_at": self._linked_at(),
                "linking": self._linking,
                "qr": ("data:image/png;base64," + base64.b64encode(qr).decode()) if qr else None,
                "error": self._error,
                "sent_today": self._count_today(),
                "daily_cap": self.daily_cap,
            }

    def _linked_at(self) -> str | None:
        try:
            return json.loads(self.marker.read_text(encoding="utf-8")).get("linked_at")
        except (OSError, ValueError):
            return None

    def _log(self, kind: str, message: str, **data) -> None:
        if self.logger:
            self.logger.log(kind, message, **data)

    def _count_today(self) -> int:
        try:
            d = json.loads(self.counter.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        return int(d.get("count", 0)) if d.get("day") == datetime.now().date().isoformat() else 0

    # ---------------- linking ----------------
    def start_link(self) -> dict:
        with self._state_lock:
            if self._linking:
                return self.status()
            if not self._job.acquire(blocking=False):
                raise WhatsAppError("WhatsApp is busy sending a message. Try again in a moment.")
            self._linking, self._qr, self._error = True, None, None
            self._stop_link.clear()
        threading.Thread(target=self._link_thread, daemon=True).start()
        self._log("whatsapp_link_started", "WhatsApp linking started (QR shown in Settings)")
        return self.status()

    def cancel_link(self) -> None:
        self._stop_link.set()

    def _on_qr(self, png: bytes) -> None:
        with self._state_lock:
            self._qr, self._qr_at = png, time.time()

    def _link_thread(self) -> None:
        try:
            ok = self.runner.link(self.profile, self._on_qr, self._stop_link.is_set)
            if ok:
                self.dir.mkdir(parents=True, exist_ok=True)
                self.marker.write_text(json.dumps({"linked_at": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")
                self._log("whatsapp_linked", "WhatsApp linked")
            else:
                with self._state_lock:
                    self._error = None if self._stop_link.is_set() else "The QR code was not scanned in time. Try again."
        except Exception as e:  # noqa: BLE001
            with self._state_lock:
                self._error = f"Linking failed ({type(e).__name__}). Is Microsoft Edge installed?"
            self._log("whatsapp_error", "WhatsApp linking failed", error=type(e).__name__)
        finally:
            with self._state_lock:
                self._linking, self._qr = False, None
            self._job.release()

    def unlink(self) -> None:
        with self._job:
            self.marker.unlink(missing_ok=True)
            shutil.rmtree(self.profile, ignore_errors=True)
        self._log("whatsapp_unlinked", "WhatsApp unlinked on this PC (also remove it under Linked devices on the phone)")

    # ---------------- sending ----------------
    def check_can_send(self) -> str | None:
        """None if a send could go ahead now, else a user-facing reason."""
        if not self.linked():
            return ("WhatsApp is not linked yet. Link it in Settings -> WhatsApp (scan the QR code once), or I can "
                    "make a draft you send yourself.")
        if self._count_today() >= self.daily_cap:
            return f"The daily limit of {self.daily_cap} WhatsApp messages is reached (it protects your account)."
        return None

    def send(self, number: str, text: str) -> dict:
        reason = self.check_can_send()
        if reason:
            raise WhatsAppError(reason)
        if not self._job.acquire(timeout=120):
            raise WhatsAppError("WhatsApp is busy (linking or another message). Nothing was sent; try again.")
        try:
            try:
                result = self.runner.send(self.profile, number, text)
            except WhatsAppError as e:
                if str(e) == "NOT_LINKED":
                    self.marker.unlink(missing_ok=True)
                    raise WhatsAppError("WhatsApp is no longer linked (it was logged out). Link it again in Settings. "
                                        "Nothing was sent.") from None
                raise
            except Exception as e:  # noqa: BLE001 - browser problems
                raise WhatsAppError(f"Could not drive WhatsApp Web ({type(e).__name__}). Nothing was confirmed sent; "
                                    "check your phone before trying again.") from None
            self.dir.mkdir(parents=True, exist_ok=True)
            self.counter.write_text(json.dumps({"day": datetime.now().date().isoformat(),
                                                "count": self._count_today() + 1}), encoding="utf-8")
            return result
        finally:
            self._job.release()
