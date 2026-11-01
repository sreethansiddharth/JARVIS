"""Gmail, READ-ONLY (v1.9): Google's official Gmail API with OAuth, scope gmail.readonly and nothing else.

Data safety:
- Your Google password never touches JARVIS: you sign in on Google's own page. JARVIS receives a token that can only
  READ mail (it cannot send, delete or change anything), and you can revoke it any time (Disconnect, or your Google
  account's security page).
- The OAuth client and the token live in Windows Credential Manager (keyring), never in .env, the database, the logs,
  or the cloud server. Laptop only.
- Sign-in uses PKCE and a one-time state, on a short-lived listener bound to 127.0.0.1 - finished on this laptop.
- If Google grants anything broader than gmail.readonly, JARVIS revokes it and refuses.
- What the model may see is filtered in code first (see safety.py).
"""
from __future__ import annotations

import base64
import hashlib
import secrets as pysecrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from ..tools.registry import Tool, ToolContext, ToolError
from . import safety

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
KEYRING_SERVICE = "JARVIS Gmail"
CONNECT_TIMEOUT = 300  # seconds to finish signing in
MAX_RESULTS = 10
DEADLINE_SCAN = 15
TOOL_NAMES = {"gmail_search", "gmail_read", "gmail_deadlines"}


class GmailError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message, self.status = message, status


class SecretStore:
    """Windows Credential Manager (via keyring). Values are never logged or returned by any API."""

    def __init__(self, service: str = KEYRING_SERVICE) -> None:
        import keyring

        self._k, self.service = keyring, service

    def get(self, key: str) -> str | None:
        return self._k.get_password(self.service, key)

    def set(self, key: str, value: str) -> None:
        self._k.set_password(self.service, key, value)

    def delete(self, key: str) -> None:
        try:
            self._k.delete_password(self.service, key)
        except Exception:  # noqa: BLE001 - already gone
            pass


def keyring_available() -> bool:
    try:
        import keyring

        return "fail" not in type(keyring.get_keyring()).__module__
    except Exception:  # noqa: BLE001
        return False


class GmailService:
    def __init__(self, logger, redactor=None, store=None, http: httpx.Client | None = None,
                 open_browser: Callable[[str], Any] = webbrowser.open) -> None:
        self.logger, self.redactor = logger, redactor
        self.store = store if store is not None else SecretStore()
        self.http = http or httpx.Client(timeout=15)
        self.open_browser = open_browser
        self._access: tuple[str, float] | None = None  # (token, expires at) - memory only
        self._lock = threading.Lock()
        self._pending: dict | None = None  # the one sign-in in progress
        self._email: str | None = None
        for k in ("client_secret", "refresh_token"):
            self._redact(self.store.get(k))

    def _redact(self, value: str | None) -> None:
        if value and self.redactor is not None:
            self.redactor.add_secret(value)

    # ---------------------------------------------------------------- status / setup
    def status(self) -> dict:
        pending = self._pending is not None and self._pending["expires"] > time.time()
        return {"configured": bool(self.store.get("client_id")), "connected": bool(self.store.get("refresh_token")),
                "email": self._email, "scope": "read-only", "connecting": pending,
                "error": (self._pending or {}).get("error")}

    def set_client(self, client_id: str, client_secret: str) -> dict:
        client_id, client_secret = (client_id or "").strip(), (client_secret or "").strip()
        if not client_id.endswith(".apps.googleusercontent.com") or " " in client_id or len(client_id) > 200:
            raise GmailError("That doesn't look like a Google OAuth client ID (it ends in .apps.googleusercontent.com).")
        if not client_secret or " " in client_secret or len(client_secret) > 200:
            raise GmailError("Paste the client secret from the same Google Cloud OAuth client.")
        self.store.set("client_id", client_id)
        self.store.set("client_secret", client_secret)
        self._redact(client_secret)
        self.logger.log("gmail_client_saved", "Gmail OAuth client saved in Windows Credential Manager")
        return self.status()

    # ---------------------------------------------------------------- sign-in (PKCE, loopback)
    def connect(self) -> dict:
        cid = self.store.get("client_id")
        if not cid:
            raise GmailError("Add the Google OAuth client first.")
        with self._lock:
            if self._pending and self._pending.get("server"):
                self._pending["server"].shutdown_later = True
            verifier = pysecrets.token_urlsafe(64)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            state = pysecrets.token_urlsafe(32)
            server = self._start_listener()
            redirect = f"http://127.0.0.1:{server.server_address[1]}/"
            self._pending = {"state": state, "verifier": verifier, "redirect": redirect, "server": server,
                             "expires": time.time() + CONNECT_TIMEOUT, "error": None}
        url = AUTH_URL + "?" + urlencode({
            "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
            "access_type": "offline", "prompt": "consent", "code_challenge": challenge,
            "code_challenge_method": "S256", "state": state})
        self.logger.log("gmail_connect_started", "Gmail sign-in started (finish it in the browser on this laptop)")
        try:
            self.open_browser(url)
        except Exception:  # noqa: BLE001 - the page shows the link as well
            pass
        return {"url": url, **self.status()}

    def _start_listener(self) -> HTTPServer:
        svc = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                params = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
                ok, message = svc.finish_connect(params)
                body = (f"<html><body style='font-family:sans-serif;padding:2em'><h2>{'Done' if ok else 'Not connected'}"
                        f"</h2><p>{message}</p><p>You can close this tab.</p></body></html>").encode()
                self.send_response(200 if ok else 400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):  # never print the code to the console log
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        server.timeout = 1

        def serve():
            end = time.time() + CONNECT_TIMEOUT
            while time.time() < end and not getattr(server, "done", False) and not getattr(server, "shutdown_later", False):
                server.handle_request()
            server.server_close()

        threading.Thread(target=serve, daemon=True, name="gmail-oauth").start()
        return server

    def finish_connect(self, params: dict) -> tuple[bool, str]:
        """The browser came back from Google. Checks the one-time state, exchanges the code, checks the scope."""
        with self._lock:
            p = self._pending
            if not p or p["expires"] < time.time() or not pysecrets.compare_digest(str(params.get("state", "")), p["state"]):
                return False, "This sign-in link is not valid (expired or already used). Start again from JARVIS."
            p["server"].done = True
            self._pending = {**p, "state": pysecrets.token_urlsafe(32)}  # single use
        if params.get("error"):
            return self._connect_failed(f"Google said: {str(params['error'])[:80]}")
        try:
            r = self.http.post(TOKEN_URL, data={
                "client_id": self.store.get("client_id"), "client_secret": self.store.get("client_secret"),
                "code": params.get("code", ""), "code_verifier": p["verifier"], "grant_type": "authorization_code",
                "redirect_uri": p["redirect"]})
            data = r.json()
        except Exception as e:  # noqa: BLE001
            return self._connect_failed(f"Could not reach Google ({type(e).__name__}).")
        if r.status_code != 200 or "refresh_token" not in data:
            return self._connect_failed(f"Google refused the sign-in ({str(data.get('error', r.status_code))[:60]}).")
        self._redact(data["refresh_token"])
        self._redact(data.get("access_token"))
        granted = set(str(data.get("scope", "")).split())
        if granted != {SCOPE}:  # never keep more access than read-only
            self._revoke(data["refresh_token"])
            return self._connect_failed("Google granted more than read-only access, so JARVIS revoked it. Make sure "
                                        "the OAuth consent screen lists only gmail.readonly.")
        self.store.set("refresh_token", data["refresh_token"])
        self._access = (data["access_token"], time.time() + int(data.get("expires_in", 3600)) - 60)
        try:
            self._email = self._get("profile").get("emailAddress")
        except GmailError:
            self._email = None
        self._pending = None
        self.logger.log("gmail_connected", "Gmail connected (read-only)")
        return True, "JARVIS can now READ your Gmail (it cannot send, delete or change anything)."

    def _connect_failed(self, why: str) -> tuple[bool, str]:
        if self._pending:
            self._pending["error"] = why
        self.logger.log("gmail_connect_failed", f"Gmail sign-in failed: {why}")
        return False, why

    def disconnect(self) -> dict:
        token = self.store.get("refresh_token")
        if token:
            self._revoke(token)
        self.store.delete("refresh_token")
        self._access, self._email = None, None
        self.logger.log("gmail_disconnected", "Gmail disconnected: access revoked at Google and the token deleted")
        return self.status()

    def forget_client(self) -> dict:
        self.disconnect()
        self.store.delete("client_id")
        self.store.delete("client_secret")
        self.logger.log("gmail_client_removed", "Gmail OAuth client removed from Windows Credential Manager")
        return self.status()

    def _revoke(self, token: str) -> None:
        try:
            self.http.post(REVOKE_URL, data={"token": token})
        except Exception:  # noqa: BLE001 - deleting it locally still happens
            pass

    # ---------------------------------------------------------------- API calls (read-only)
    def _token(self) -> str:
        if self._access and self._access[1] > time.time():
            return self._access[0]
        refresh = self.store.get("refresh_token")
        if not refresh:
            raise GmailError("Gmail isn't connected. Connect it in Settings -> Gmail (on the laptop).", 409)
        try:
            r = self.http.post(TOKEN_URL, data={"client_id": self.store.get("client_id"),
                                                "client_secret": self.store.get("client_secret"),
                                                "refresh_token": refresh, "grant_type": "refresh_token"})
            data = r.json()
        except Exception as e:  # noqa: BLE001
            raise GmailError(f"Could not reach Google ({type(e).__name__}).", 502) from None
        if r.status_code != 200 or "access_token" not in data:
            if data.get("error") == "invalid_grant":  # revoked or expired at Google
                self.store.delete("refresh_token")
                raise GmailError("Gmail access was revoked or expired. Connect it again in Settings -> Gmail.", 409)
            raise GmailError("Google refused the request.", 502)
        self._redact(data["access_token"])
        self._access = (data["access_token"], time.time() + int(data.get("expires_in", 3600)) - 60)
        return self._access[0]

    def _get(self, path: str, params: dict | list | None = None) -> dict:
        try:
            r = self.http.get(f"{API}/{path}", params=params, headers={"Authorization": f"Bearer {self._token()}"})
        except GmailError:
            raise
        except Exception as e:  # noqa: BLE001
            raise GmailError(f"Could not reach Gmail ({type(e).__name__}).", 502) from None
        if r.status_code == 404:
            raise GmailError("No such email.", 404)
        if r.status_code != 200:
            raise GmailError(f"Gmail refused the request ({r.status_code}).", 502)
        return r.json()

    @staticmethod
    def _headers(msg: dict) -> dict:
        return {h.get("name", "").lower(): h.get("value", "") for h in msg.get("payload", {}).get("headers", [])}

    @staticmethod
    def _body(payload: dict) -> str:
        plain, htm = [], []

        def walk(part):
            mime = part.get("mimeType", "")
            data = part.get("body", {}).get("data")
            if data and mime in ("text/plain", "text/html"):
                text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
                (plain if mime == "text/plain" else htm).append(text)
            for sub in part.get("parts", []) or []:
                walk(sub)

        walk(payload)
        return "\n".join(plain) if plain else "\n".join(htm)

    def _list(self, query: str, n: int) -> list[str]:
        data = self._get("messages", {"q": f"{query} -in:spam -in:trash".strip(), "maxResults": n})
        return [m["id"] for m in data.get("messages", [])][:n]

    def _summary(self, mid: str) -> dict:
        msg = self._get(f"messages/{mid}", [("format", "metadata"), ("metadataHeaders", "From"),
                                            ("metadataHeaders", "Subject"), ("metadataHeaders", "Date")])
        h = self._headers(msg)
        if safety.is_sensitive(h.get("subject", ""), h.get("from", ""), msg.get("snippet", "")):
            return {"id": mid, "hidden": "security or banking email - hidden from the AI for your safety"}
        return {"id": mid, "from": safety.sender_name(h.get("from", "")), "subject": safety.clean_text(h.get("subject", ""), 150),
                "date": h.get("date", "")[:40], "snippet": safety.clean_text(msg.get("snippet", ""), safety.SNIPPET_CHARS)}

    def search(self, query: str, max_results: int = MAX_RESULTS) -> dict:
        n = max(1, min(int(max_results or MAX_RESULTS), MAX_RESULTS))
        emails = [self._summary(mid) for mid in self._list(query, n)]
        self.logger.log("gmail_search", f"Gmail search: {len(emails)} result(s)", results=len(emails))
        return {"emails": emails, "note": safety.UNTRUSTED}

    def read(self, message_id: str) -> dict:
        msg = self._get(f"messages/{message_id}", {"format": "full"})
        h = self._headers(msg)
        body = self._body(msg.get("payload", {}))
        self.logger.log("gmail_read", "Gmail: read one email", message_id=message_id)
        if safety.is_sensitive(h.get("subject", ""), h.get("from", ""), msg.get("snippet", "")):
            return {"id": message_id, "hidden": "security or banking email - JARVIS does not pass these to the AI. "
                                                 "Open it in Gmail yourself."}
        return {"id": message_id, "from": safety.sender_name(h.get("from", "")),
                "subject": safety.clean_text(h.get("subject", ""), 150), "date": h.get("date", "")[:40],
                "body": safety.clean_text(body, safety.BODY_CHARS), "note": safety.UNTRUSTED}

    def deadlines(self, days: int = 14) -> dict:
        days = max(1, min(int(days or 14), 60))
        q = (f"newer_than:{days}d -category:promotions -category:social (due OR deadline OR submit OR submission OR "
             f"assignment OR exam OR quiz OR test OR viva OR \"last date\" OR registration)")
        found, hidden = [], 0
        for mid in self._list(q, DEADLINE_SCAN):
            msg = self._get(f"messages/{mid}", {"format": "full"})
            h = self._headers(msg)
            if safety.is_sensitive(h.get("subject", ""), h.get("from", ""), msg.get("snippet", "")):
                hidden += 1
                continue
            lines = safety.deadline_lines(h.get("subject", "") + ". " + self._body(msg.get("payload", {})))
            if lines:
                found.append({"id": mid, "from": safety.sender_name(h.get("from", "")),
                              "subject": safety.clean_text(h.get("subject", ""), 150), "date": h.get("date", "")[:40],
                              "lines": lines})
        self.logger.log("gmail_deadlines", f"Gmail deadlines: {len(found)} email(s) with dates", found=len(found),
                        hidden=hidden)
        return {"days": days, "emails": found, "hidden_sensitive": hidden,
                "note": "Only the sentences mentioning a deadline and a date were extracted (in code). " + safety.UNTRUSTED}


# ================================================================ chat tools (read-only)
def make_tools(svc: GmailService) -> list[Tool]:
    def run(fn, *a):
        try:
            return fn(*a)
        except GmailError as e:
            raise ToolError(e.message) from None

    def search(ctx: ToolContext, email_query: str, max_results: int = 5) -> dict:
        return run(svc.search, email_query, max_results)

    def read(ctx: ToolContext, message_id: str) -> dict:
        return run(svc.read, message_id)

    def deadlines(ctx: ToolContext, days: int = 14) -> dict:
        return run(svc.deadlines, days)

    return [
        Tool(name="gmail_search",
             description="Search the user's Gmail (READ-ONLY). `email_query` uses Gmail search syntax, e.g. "
                         "'from:prof subject:lab newer_than:7d'. Returns sender, subject, date and a short masked "
                         "snippet for up to 10 emails. Security/banking emails come back hidden.",
             parameters={"type": "object", "properties": {
                 "email_query": {"type": "string", "minLength": 1, "maxLength": 300},
                 "max_results": {"type": "integer", "minimum": 1, "maximum": MAX_RESULTS}},
                 "required": ["email_query"], "additionalProperties": False},
             risk="read", handler=search),
        Tool(name="gmail_read",
             description="Read ONE email by the id from gmail_search (READ-ONLY): sender, subject, date and the text "
                         "(shortened, long numbers masked). Only when the user wants the details of a specific email.",
             parameters={"type": "object", "properties": {
                 "message_id": {"type": "string", "pattern": "^[0-9a-zA-Z]{6,40}$"}},
                 "required": ["message_id"], "additionalProperties": False},
             risk="read", handler=read),
        Tool(name="gmail_deadlines",
             description="Find deadlines in the user's recent Gmail (READ-ONLY): assignments, exams, quizzes, "
                         "registrations. Returns only the sentences that mention a deadline and a date. Use it for "
                         "'what's due', 'any deadlines', 'what do I have to submit'.",
             parameters={"type": "object", "properties": {"days": {"type": "integer", "minimum": 1, "maximum": 60}},
                         "additionalProperties": False},
             risk="read", handler=deadlines),
    ]
