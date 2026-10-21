"""Message drafts (spec v1.2): JARVIS writes the message, the user sends it.

Nothing here sends anything. Each tool only builds a link (wa.me / mailto:) that opens WhatsApp or the mail app
with the draft filled in; the user reviews it there and taps Send. Unattended sending is excluded by the spec.
"""
from __future__ import annotations

import re
from urllib.parse import quote

from .registry import Prepared, Tool, ToolContext, ToolError

MAX_MESSAGE_CHARS = 2000
MAX_SUBJECT_CHARS = 200
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    return ("*" * max(0, len(digits) - 4) + digits[-4:]) if digits else ""


def normalise_phone(raw: str, default_cc: str = "") -> tuple[str | None, str | None]:
    """Return (international digits without '+', None) or (None, error message)."""
    s = (raw or "").strip()
    if not re.fullmatch(r"\+?[\d\s().-]{6,25}", s):
        return None, "That does not look like a phone number. Use digits only, e.g. +91 98765 43210."
    plus = s.startswith("+")
    digits = re.sub(r"\D", "", s)
    if not plus and digits.startswith("00"):
        digits, plus = digits[2:], True
    cc = re.sub(r"\D", "", default_cc or "")
    if plus and len(digits) == 10 and cc and not digits.startswith(cc):
        return None, (f"'+{digits}' has only 10 digits after the '+', so it looks like a local number without its "
                      f"country code. Pass it exactly as the user wrote it (no '+'), and +{cc} will be added; or ask "
                      "the user for the full international number.")
    if not plus:
        if len(digits) == 10 and cc:
            digits = cc + digits
        elif len(digits) <= 10:
            return None, ("Which country is this number in? Give it with the country code (e.g. +91 ...), "
                          "or set JARVIS_PHONE_COUNTRY_CODE in .env.")
    if not 8 <= len(digits) <= 15:
        return None, "That phone number has the wrong number of digits."
    return digits, None


def make_tools(default_country_code: str = "", whatsapp=None) -> list[Tool]:
    """`whatsapp` is a WhatsAppService when JARVIS_WHATSAPP_SEND is on; it adds the send_whatsapp tool."""
    def draft_whatsapp(ctx: ToolContext, phone: str, message: str) -> dict:
        number, err = normalise_phone(phone, default_country_code)
        if err:
            return {"ok": False, "error": err}
        text = (message or "").strip()
        if not text:
            return {"ok": False, "error": "The message is empty."}
        if len(text) > MAX_MESSAGE_CHARS:
            return {"ok": False, "error": f"The message is too long ({MAX_MESSAGE_CHARS} characters max)."}
        url = f"https://wa.me/{number}?text={quote(text, safe='')}"
        return {"ok": True, "sent": False,
                "draft": {"kind": "whatsapp", "to": "+" + number, "text": text, "url": url},
                "note": "Draft ready. NOT sent: the user must tap the link and press Send in WhatsApp."}

    def draft_email(ctx: ToolContext, to: str, subject: str, body: str) -> dict:
        addr = (to or "").strip()
        if not EMAIL_RE.match(addr) or len(addr) > 254:
            return {"ok": False, "error": "That does not look like an email address."}
        subject, body = (subject or "").strip(), (body or "").strip()
        if len(subject) > MAX_SUBJECT_CHARS:
            return {"ok": False, "error": f"The subject is too long ({MAX_SUBJECT_CHARS} characters max)."}
        if not body:
            return {"ok": False, "error": "The email body is empty."}
        if len(body) > MAX_MESSAGE_CHARS:
            return {"ok": False, "error": f"The email is too long ({MAX_MESSAGE_CHARS} characters max)."}
        url = f"mailto:{quote(addr, safe='@')}?subject={quote(subject, safe='')}&body={quote(body, safe='')}"
        return {"ok": True, "sent": False,
                "draft": {"kind": "email", "to": addr, "subject": subject, "text": body, "url": url},
                "note": "Draft ready. NOT sent: the user must tap the link and press Send in their mail app."}

    def _send_args(phone: str, message: str) -> tuple[str, str]:
        number, err = normalise_phone(phone, default_country_code)
        if err:
            raise ToolError(err)
        text = (message or "").strip()
        if not text:
            raise ToolError("The message is empty.")
        if len(text) > MAX_MESSAGE_CHARS:
            raise ToolError(f"The message is too long ({MAX_MESSAGE_CHARS} characters max).")
        return number, text

    def prepare_send(ctx: ToolContext, phone: str, message: str) -> Prepared:
        number, text = _send_args(phone, message)
        reason = whatsapp.check_can_send()
        if reason:
            raise ToolError(reason)
        whatsapp.warm()  # load WhatsApp Web while the approval card waits
        # summary (logged) masks the number; the preview (shown on the approval card, never logged) is exact
        return Prepared("send_message", f"Send a WhatsApp message to {mask_phone(number)} ({len(text)} chars)", [],
                        preview=f"To: +{number}\n\n{text}", content=text)

    def send_whatsapp(ctx: ToolContext, phone: str, message: str) -> dict:
        number, text = _send_args(phone, message)
        from .whatsapp_web import WhatsAppError

        try:
            r = whatsapp.send(number, text)
        except WhatsAppError as e:
            raise ToolError(str(e)) from None
        note = "WhatsApp shows it as sent." if r.get("confirmed") else "Handed to WhatsApp (no sent tick seen yet)."
        return {"sent": True, "confirmed": bool(r.get("confirmed")), "to": mask_phone(number), "note": note}

    tools = [
        Tool(
            name="draft_whatsapp",
            description=(("Only for when the user asks for a DRAFT or a link, or when send_whatsapp is not possible "
                          "(not linked). For 'send/message X on WhatsApp' use send_whatsapp instead. ")
                         if whatsapp is not None else
                         "Call it right away when asked to message someone on WhatsApp. ") +
                        ("Drafts a WhatsApp message: it needs NO approval and sends nothing. The user gets a button that "
                         "opens WhatsApp with the message filled in, and presses Send there."),
            parameters={"type": "object", "properties": {
                "phone": {"type": "string", "description": "Recipient's number EXACTLY as the user wrote it. Do not add "
                          "a '+' or a country code yourself; the app adds the user's default country code."},
                "message": {"type": "string", "description": "The message text."},
            }, "required": ["phone", "message"], "additionalProperties": False},
            risk="read",
            handler=draft_whatsapp,
        ),
        Tool(
            name="draft_email",
            description=("Draft an email. Call it right away when asked to email someone: it needs NO approval and "
                         "sends nothing. The user gets a button that opens their mail app with the email filled in."),
            parameters={"type": "object", "properties": {
                "to": {"type": "string", "description": "Recipient email address."},
                "subject": {"type": "string"},
                "body": {"type": "string"},
            }, "required": ["to", "subject", "body"], "additionalProperties": False},
            risk="read",
            handler=draft_email,
        ),
    ]
    if whatsapp is not None:
        tools.append(Tool(
            name="send_whatsapp",
            description=("Send a WhatsApp message from the user's own WhatsApp. It does NOT send when called: it "
                         "PROPOSES the send, the user approves it on screen, and only then is it sent. Use this when "
                         "the user asks you to send/message someone on WhatsApp. If it fails because WhatsApp is not "
                         "linked, offer draft_whatsapp instead."),
            parameters={"type": "object", "properties": {
                "phone": {"type": "string", "description": "Recipient's number EXACTLY as the user wrote it. Do not add "
                          "a '+' or a country code yourself; the app adds the user's default country code."},
                "message": {"type": "string", "description": "The exact message text."},
            }, "required": ["phone", "message"], "additionalProperties": False},
            risk="write",
            handler=send_whatsapp,
            prepare=prepare_send,
        ))
    return tools
