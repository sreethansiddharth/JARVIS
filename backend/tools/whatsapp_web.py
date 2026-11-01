"""Send WhatsApp messages from the user's own account through WhatsApp Web (opt-in, JARVIS_WHATSAPP_SEND=true).

How it works: the user links WhatsApp once by scanning a QR code shown in Settings (exactly like adding WhatsApp
Web on a computer). The session lives in a private Edge profile under data/. Every message is a Tier 3 / Safe-mode
action: nothing is sent until the user taps Approve on a card showing the exact number and text. WhatsApp Web starts
loading in a hidden Edge window as soon as the card appears; on Approve it opens the chat with the text filled in,
presses Send, and waits until WhatsApp shows the message as sent before reporting success. The window closes after a
few idle minutes.

WhatsApp does not officially support automating WhatsApp Web; this is meant for a few personal messages, never bulk
sending (there is a daily cap). One browser job runs at a time.
"""
from __future__ import annotations

import base64
import json
import queue
import shutil
import threading
import time
from concurrent.futures import Future
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Protocol
from urllib.parse import quote

WA_URL = "https://web.whatsapp.com/"
# A normal Edge identity: WhatsApp Web treats the default "HeadlessChrome" user agent as an unsupported browser.
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/155.0.0.0 Safari/537.36 Edg/155.0.0.0")
LINK_TIMEOUT = 180  # seconds the QR stays up for scanning
LOAD_TIMEOUT = 120  # seconds to wait for WhatsApp Web / a chat to load (a first load after a long break is slow)
SENT_TIMEOUT = 45  # seconds to wait for the "sent" tick
FAST_OPEN_TIMEOUT = 8  # seconds to wait for a chat opened inside the already-loaded app before reloading instead
WARM_IDLE = 300  # seconds the hidden WhatsApp Web window stays open after its last use

# WhatsApp Web changes its markup now and then, so each thing has several fallbacks.
SEL_LOGGED_IN = "#pane-side, [aria-label='Chat list'], [data-icon='new-chat-outline'], [data-icon='chat']"
SEL_QR = "canvas"
SEL_COMPOSE = ("footer div[contenteditable='true'], div[contenteditable='true'][aria-placeholder='Type a message'], "
               "div[contenteditable='true'][aria-label='Type a message']")
SEL_SEND_BTN = "button[aria-label='Send'], [data-icon='send'], [data-icon='wds-ic-send-filled']"
# Message rows have scrambled class names; each of the user's own messages carries a hidden "You:" label and a
# status label (Pending / Sent / Delivered / Read). Older markup used tick icons, kept as a fallback.
LAST_OUT_JS = """() => {
  const rows = [...document.querySelectorAll('#main [role="row"]')].reverse();
  for (const r of rows) {
    const labels = [...r.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label').trim().toLowerCase());
    const icons = [...r.querySelectorAll('[data-icon]')].map(e => e.getAttribute('data-icon'));
    const out = labels.includes('you:') || icons.includes('tail-out') || !!r.querySelector('.message-out');
    if (!out) continue;
    let status = labels.find(l => ['pending', 'sent', 'delivered', 'read'].includes(l)) || null;
    if (!status && icons.includes('msg-time')) status = 'pending';
    if (!status && icons.some(i => /^msg-(dbl)?check/.test(i))) status = 'sent';
    const idEl = r.querySelector('[data-id]');
    return {id: idEl ? idEl.getAttribute('data-id') : null, status};
  }
  return null;
}"""
SENT_STATES = ("sent", "delivered", "read")
CLICK_LINK_JS = """(u) => { const a = document.createElement('a'); a.href = u; a.rel = 'noopener';
  document.body.appendChild(a); a.click(); a.remove(); }"""
INVALID_TEXT = "Phone number shared via url is invalid"

# ---- v1.13 reading (read-only) ----
# The chat list: title, unread count and the visible text lines (time, last message preview) of each chat row.
CHAT_LIST_JS = """() => {
  const pane = document.querySelector('#pane-side') || document.querySelector('[aria-label="Chat list"]');
  if (!pane) return null;
  const seen = new Set(), out = [];
  for (const r of pane.querySelectorAll('[role="listitem"], [role="row"]')) {
    const t = r.querySelector('span[title]');
    if (!t) continue;
    const title = t.getAttribute('title');
    if (!title || seen.has(title)) continue;
    seen.add(title);
    const badge = [...r.querySelectorAll('[aria-label]')].find(e => /unread/i.test(e.getAttribute('aria-label') || ''));
    let unread = 0;
    if (badge) { const m = (badge.getAttribute('aria-label') || '').match(/(\\d+)/); unread = m ? +m[1] : 1; }
    const lines = (r.innerText || '').split('\\n').map(s => s.trim()).filter(Boolean).slice(0, 8);
    out.push({title, unread, lines});
  }
  return out;
}"""
# The open chat's last messages: WhatsApp puts "[time, date] Sender: " on each message's copyable block.
MESSAGES_JS = """(limit) => {
  const rows = [...document.querySelectorAll('#main [role="row"]')].slice(-limit);
  return rows.map(r => {
    const pre = r.querySelector('[data-pre-plain-text]');
    const meta = pre ? pre.getAttribute('data-pre-plain-text') : '';
    const el = r.querySelector('.selectable-text') || (pre && pre.querySelector('span'));
    const labels = [...r.querySelectorAll('[aria-label]')].map(e => (e.getAttribute('aria-label') || '').trim().toLowerCase());
    const out = labels.includes('you:') || !!r.querySelector('.message-out');
    return {meta, text: el ? el.innerText : '', out};
  }).filter(m => m.text);
}"""
MAIN_TITLE_JS = """() => { const h = document.querySelector('#main header span[title], #main header [title]');
  return h ? h.getAttribute('title') : (document.querySelector('#main header') || {}).innerText || ''; }"""


class WhatsAppError(Exception):
    pass


class Runner(Protocol):
    """Does the browser work. The real one drives Edge; tests use a fake."""

    def link(self, profile: Path, on_qr: Callable[[bytes], None], should_stop: Callable[[], bool]) -> bool: ...

    def send(self, profile: Path, number: str, text: str) -> dict: ...

    # optional: warm(profile) starts loading WhatsApp Web early; close() frees the profile for another browser


class PlaywrightRunner:
    """Keeps one hidden Edge window with WhatsApp Web loaded between sends, so a send after Approve only has to open
    the chat (~2 s) instead of starting WhatsApp Web (10-20 s). The window closes after `idle` quiet seconds.
    Playwright's sync API must stay on the thread that started it, so all browser work runs on one worker thread."""

    def __init__(self, idle: float = WARM_IDLE) -> None:
        self.idle = idle
        self._lock = threading.Lock()
        self._queue: queue.Queue | None = None
        self._pw = self._ctx = self._page = None

    # ---------------- worker thread ----------------
    def _submit(self, fn) -> Future:
        fut: Future = Future()
        with self._lock:
            if self._queue is None:
                self._queue = queue.Queue()
                threading.Thread(target=self._worker, args=(self._queue,), daemon=True).start()
            self._queue.put((fn, fut))
        return fut

    def _worker(self, q: queue.Queue) -> None:
        while True:
            try:
                fn, fut = q.get(timeout=self.idle)
            except queue.Empty:
                with self._lock:  # nothing new can be queued while the window closes
                    if q.empty():
                        self._shutdown()
                        self._queue = None
                        return
                continue
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn())
            except BaseException as e:  # noqa: BLE001 - handed to the caller
                if not isinstance(e, WhatsAppError):
                    self._shutdown()  # a broken browser: start fresh next time
                fut.set_exception(e)

    def _shutdown(self) -> None:
        for close in (lambda: self._ctx and self._ctx.close(), lambda: self._pw and self._pw.stop()):
            try:
                close()
            except Exception:  # noqa: BLE001
                pass
        self._pw = self._ctx = self._page = None

    def _ready_page(self, profile: Path):
        """The warm WhatsApp Web page, opening it if needed. Raises NOT_LINKED if WhatsApp asks for a QR scan."""
        if self._page is not None and not self._page.is_closed():
            return self._page
        self._shutdown()
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._ctx, self._page = _open(self._pw, profile)
        self._page.goto(WA_URL, wait_until="domcontentloaded", timeout=60000)
        end = time.time() + LOAD_TIMEOUT
        while time.time() < end:
            if self._page.locator(SEL_LOGGED_IN).count():
                return self._page
            if self._page.locator(SEL_QR).count():
                self._shutdown()
                raise WhatsAppError("NOT_LINKED")
            time.sleep(0.3)
        self._shutdown()
        raise WhatsAppError("WhatsApp Web did not load in time. Nothing was sent.")

    # ---------------- Runner API ----------------
    def warm(self, profile: Path) -> None:
        """Start loading WhatsApp Web now (e.g. while an approval card waits). Never raises."""
        self._submit(lambda: self._ready_page(profile)).add_done_callback(lambda f: f.exception())

    def close(self) -> None:
        """Close the warm window and wait, so another browser can use the profile."""
        self._submit(self._shutdown).result(timeout=30)

    def link(self, profile: Path, on_qr: Callable[[bytes], None], should_stop: Callable[[], bool]) -> bool:
        self.close()
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            ctx, page = _open(pw, profile)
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
        return self._submit(lambda: self._send(profile, number, text)).result(timeout=LOAD_TIMEOUT * 2 + SENT_TIMEOUT + 90)

    # ---------------- v1.13 reading ----------------
    def overview(self, profile: Path, groups_only: bool = True) -> dict:
        return self._submit(lambda: self._overview(profile, groups_only)).result(timeout=LOAD_TIMEOUT + 60)

    def read_chats(self, profile: Path, titles: list[str], per_chat: int) -> list[dict]:
        return self._submit(lambda: self._read_chats(profile, titles, per_chat)).result(timeout=LOAD_TIMEOUT + 40 * len(titles) + 30)

    @staticmethod
    def _filter_groups(page) -> bool:
        """Click the chat list's "Groups" filter if this WhatsApp Web has one."""
        for loc in (page.get_by_role("tab", name="Groups"), page.get_by_role("button", name="Groups"),
                    page.locator("#side").get_by_text("Groups", exact=True)):
            try:
                if loc.count():
                    loc.first.click(timeout=3000)
                    time.sleep(1.5)
                    return True
            except Exception:  # noqa: BLE001 - try the next way
                continue
        return False

    def _overview(self, profile: Path, groups_only: bool) -> dict:
        """Only the chat LIST (nothing is opened, so nothing is marked as read)."""
        page = self._ready_page(profile)
        page.keyboard.press("Escape")
        time.sleep(1.0)  # let the list settle after loading
        filtered = self._filter_groups(page) if groups_only else False
        chats = page.evaluate(CHAT_LIST_JS) or []
        return {"groups_filter": filtered, "chats": chats}

    def _read_chats(self, profile: Path, titles: list[str], per_chat: int) -> list[dict]:
        """Opens each chat (WhatsApp then marks it as read) and copies its last messages."""
        page = self._ready_page(profile)
        out = []
        for title in titles:
            page.keyboard.press("Escape")
            row = page.locator("#pane-side").get_by_title(title, exact=True)
            if not row.count():
                out.append({"title": title, "error": "not found in the chat list"})
                continue
            row.first.click(timeout=5000)
            end = time.time() + 15
            while time.time() < end and title not in (page.evaluate(MAIN_TITLE_JS) or ""):
                time.sleep(0.3)
            time.sleep(1.0)  # messages render after the header
            out.append({"title": title, "messages": page.evaluate(MESSAGES_JS, per_chat) or []})
        page.keyboard.press("Escape")
        return out

    def _send(self, profile: Path, number: str, text: str) -> dict:
        page = self._ready_page(profile)
        prefix = text.split("\n")[0][:20].strip()
        # Fast path: let the loaded app open the chat itself (no reload). Close any open chat first, so the compose
        # box found below belongs to the new chat.
        page.keyboard.press("Escape")
        page.evaluate(CLICK_LINK_JS, f"https://wa.me/{number}?text={quote(text, safe='')}")
        box = self._wait_for_chat(page, number, prefix, FAST_OPEN_TIMEOUT)
        if box is None:  # slow path: load the send URL (reloads WhatsApp Web)
            page.goto(f"{WA_URL}send?phone={number}&text={quote(text, safe='')}", wait_until="domcontentloaded",
                      timeout=60000)
            box = self._wait_for_chat(page, number, prefix, LOAD_TIMEOUT)
        if box is None:
            raise WhatsAppError("WhatsApp Web did not open the chat in time. Nothing was sent.")
        before = (page.evaluate(LAST_OUT_JS) or {}).get("id")
        btn = page.locator(SEL_SEND_BTN)
        if btn.count():
            btn.last.click()
        else:
            box.press("Enter")
        # wait until a new outgoing message shows as sent (tick), not pending (clock)
        end = time.time() + SENT_TIMEOUT
        last = None
        while time.time() < end:
            last = page.evaluate(LAST_OUT_JS)
            if last and last["id"] != before and last["status"] in SENT_STATES:
                return {"sent": True, "confirmed": True}
            time.sleep(0.3)
        if last and last["id"] != before and last["status"] != "pending":
            return {"sent": True, "confirmed": False}
        raise WhatsAppError("The message was handed to WhatsApp but it did not confirm sending. Check your phone "
                            "before trying again, so it is not sent twice.")

    @staticmethod
    def _wait_for_chat(page, number: str, prefix: str, timeout: float):
        end = time.time() + timeout
        while time.time() < end:
            if page.get_by_text(INVALID_TEXT).count():
                raise WhatsAppError(f"WhatsApp says +{number} is not on WhatsApp (or the number is wrong).")
            if page.locator(SEL_QR).count() and not page.locator(SEL_LOGGED_IN).count():
                raise WhatsAppError("NOT_LINKED")
            c = page.locator(SEL_COMPOSE)
            if c.count() and prefix in (c.last.inner_text() or ""):
                return c.last
            time.sleep(0.3)
        return None


def _open(pw, profile: Path):
    profile.mkdir(parents=True, exist_ok=True)
    ctx = pw.chromium.launch_persistent_context(
        str(profile), channel="msedge", headless=True, user_agent=USER_AGENT,
        viewport={"width": 1280, "height": 900}, locale="en-US")
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return ctx, page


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
            if hasattr(self.runner, "close"):
                self.runner.close()
            self.marker.unlink(missing_ok=True)
            shutil.rmtree(self.profile, ignore_errors=True)
        self._log("whatsapp_unlinked", "WhatsApp unlinked on this PC (also remove it under Linked devices on the phone)")

    # ---------------- v1.13 reading (read-only) ----------------
    def _browser_job(self, fn):
        if not self.linked():
            raise WhatsAppError("WhatsApp is not linked yet. Link it in Settings -> WhatsApp (scan the QR code once).")
        if not hasattr(self.runner, "overview"):
            raise WhatsAppError("Reading WhatsApp is not available.")
        if not self._job.acquire(timeout=120):
            raise WhatsAppError("WhatsApp is busy (linking or sending). Try again in a moment.")
        try:
            try:
                return fn()
            except WhatsAppError as e:
                if str(e) == "NOT_LINKED":
                    self.marker.unlink(missing_ok=True)
                    raise WhatsAppError("WhatsApp is no longer linked (it was logged out). Link it again in Settings.") from None
                raise
            except Exception as e:  # noqa: BLE001 - browser problems
                raise WhatsAppError(f"Could not read WhatsApp Web ({type(e).__name__}).") from None
        finally:
            self._job.release()

    def overview(self, groups_only: bool = True) -> dict:
        r = self._browser_job(lambda: self.runner.overview(self.profile, groups_only))
        self._log("whatsapp_overview", f"WhatsApp: read the chat list ({len(r.get('chats', []))} chats)",
                  chats=len(r.get("chats", [])))
        return r

    def read_chats(self, titles: list[str], per_chat: int = 25) -> list[dict]:
        r = self._browser_job(lambda: self.runner.read_chats(self.profile, titles, per_chat))
        self._log("whatsapp_read", f"WhatsApp: opened and read {len(titles)} chat(s)", chats=len(titles))
        return r

    # ---------------- sending ----------------
    def warm(self) -> None:
        """Start loading WhatsApp Web in the background (called when a send is proposed), so Approve sends fast."""
        with self._state_lock:
            if self._linking or not self.linked() or not hasattr(self.runner, "warm"):
                return
        self.runner.warm(self.profile)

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
