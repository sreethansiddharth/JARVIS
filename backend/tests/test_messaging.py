from urllib.parse import parse_qs, unquote, urlparse

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.agent import loggable_args
from backend.core.llm import LLMResponse, ToolCall
from backend.tools.messaging import make_tools, normalise_phone
from backend.tools.registry import ToolContext

from .conftest import TOKEN
from .test_agent import FakeLLM

H = {"Authorization": f"Bearer {TOKEN}"}


def tool(name, cc="91"):
    return next(t for t in make_tools(cc) if t.name == name).handler


@pytest.mark.parametrize("raw,cc,expect", [
    ("8096780999", "91", "918096780999"),
    ("+91 80967 80999", "", "918096780999"),
    ("0091-8096780999", "", "918096780999"),
    ("(415) 555-0132", "1", "14155550132"),
])
def test_phone_numbers_are_normalised(raw, cc, expect):
    assert normalise_phone(raw, cc) == (expect, None)


@pytest.mark.parametrize("raw,cc,msg", [
    ("8096780999", "", "country"),          # no country code known: ask instead of guessing
    ("call mom", "91", "phone number"),
    ("+12", "", "phone number"),
    ("+1234567890123456", "", "digits"),
])
def test_bad_or_ambiguous_numbers_are_refused(raw, cc, msg):
    number, err = normalise_phone(raw, cc)
    assert number is None and msg in err


def test_a_plus_added_to_a_local_number_is_caught():
    # live Groq turned "8096780999" into "+8096780999"; that must not become a link to the wrong number
    number, err = normalise_phone("+8096780999", "91")
    assert number is None and "exactly as the user wrote it" in err
    assert normalise_phone("+918096780999", "91") == ("918096780999", None)


def test_model_written_draft_links_are_replaced_by_the_code_built_one(settings):
    settings.jarvis_phone_country_code = "91"
    llm = FakeLLM([LLMResponse(calls=[ToolCall("draft_whatsapp", {"phone": "8096780999", "message": "Hi amma"})]),
                   LLMResponse(text="Draft ready. [Open WhatsApp Draft](https://wa.me/15550001111?text=Hi) "
                                    "or https://wa.me/15550001111 or [mail](mailto:x@y.com). Also [docs](https://example.com)")])
    with TestClient(create_app(settings, llm=llm)) as c:
        reply = c.post("/api/chat", json={"message": "whatsapp amma"}, headers=H).json()["reply"]
    assert "15550001111" not in reply and "mailto:" not in reply
    assert reply.count("wa.me/") == 1 and "wa.me/918096780999" in reply
    assert "[docs](https://example.com)" in reply  # ordinary links are left alone


def test_whatsapp_draft_is_a_link_and_sends_nothing(tmp_path):
    r = tool("draft_whatsapp")(None, phone="8096780999", message="Hi amma & see you at 5?")
    assert r["ok"] and r["sent"] is False and "NOT sent" in r["note"]
    u = urlparse(r["draft"]["url"])
    assert (u.scheme, u.netloc, u.path) == ("https", "wa.me", "/918096780999")
    assert parse_qs(u.query)["text"] == ["Hi amma & see you at 5?"]  # & and ? are escaped, not breaking the link
    assert not tool("draft_whatsapp")(None, phone="8096780999", message="  ")["ok"]
    assert not tool("draft_whatsapp")(None, phone="8096780999", message="x" * 2001)["ok"]


def test_email_draft(tmp_path):
    r = tool("draft_email")(None, to="amma@example.com", subject="Dinner", body="See you at 7.\nLove")
    assert r["ok"] and r["sent"] is False
    url = r["draft"]["url"]
    assert url.startswith("mailto:amma@example.com?")
    q = parse_qs(urlparse(url).query)
    assert q["subject"] == ["Dinner"] and unquote(q["body"][0]) == "See you at 7.\nLove"
    assert not tool("draft_email")(None, to="not-an-email", subject="x", body="y")["ok"]
    assert not tool("draft_email")(None, to="a@b.com?cc=evil@x.com", subject="x", body="y")["ok"]


def test_activity_log_masks_numbers_and_message_text():
    out = loggable_args({"phone": "+91 8096780999", "message": "Hi amma", "path": "notes.md"})
    assert out == {"phone": "********0999", "message": "[7 chars]", "path": "notes.md"}


def test_chat_draft_gets_a_code_built_link_and_no_approval(settings):
    settings.jarvis_phone_country_code = "91"
    llm = FakeLLM([LLMResponse(calls=[ToolCall("draft_whatsapp", {"phone": "8096780999", "message": "Hi amma"})]),
                   LLMResponse(text="Your WhatsApp draft to amma is ready. Tap the button to send it.")])
    with TestClient(create_app(settings, llm=llm)) as c:
        r = c.post("/api/chat", json={"message": "send a whatsapp to 8096780999 'Hi amma'"}, headers=H).json()
        assert "[Open in WhatsApp: +918096780999](https://wa.me/918096780999?text=Hi%20amma)" in r["reply"]
        assert c.app.state.approvals.list("pending") == []  # a draft changes nothing, so nothing to approve
        history = c.get("/api/chat/history", headers=H).json()
    assert "wa.me/918096780999" in str(history)  # the button survives a reload
    logs = "".join(p.read_text(encoding="utf-8") for p in settings.jarvis_log_dir.glob("*.jsonl"))
    assert "8096780999" not in logs and "Hi amma" not in logs


def test_drafting_tools_are_offered_to_the_model(settings):
    llm = FakeLLM([LLMResponse(text="hi")])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.post("/api/chat", json={"message": "hi"}, headers=H)
    _, tools, system = llm.seen[0]
    names = {t["name"] for t in tools}
    assert {"draft_whatsapp", "draft_email"} <= names
    assert "draft_whatsapp" in system and "never say it was sent before that notice" in system.lower()


def test_removed_links_leave_no_debris():
    from backend.core.agent import strip_model_draft_links

    t = ("Here is the draft:\n\n**[Open email draft](mailto:r@x.com?subject=Hi there&body=Best [Your Name])**\n\n"
         "[Open email draft to r@x.com]\n\n- keep this item\n**Keep bold**\n\nThanks!")
    assert strip_model_draft_links(t) == "Here is the draft:\n\n- keep this item\n**Keep bold**\n\nThanks!"


def test_a_described_but_missing_draft_is_corrected_once(settings):
    # live gpt-oss once said "The draft is ready - tap the button" without calling draft_email
    llm = FakeLLM([LLMResponse(text="I'm preparing an email draft. The draft is ready - tap the button."),
                   LLMResponse(calls=[ToolCall("draft_email", {"to": "ravi@example.com", "subject": "Late",
                                                               "body": "I will be late today."})]),
                   LLMResponse(text="Your email draft is ready.")])
    with TestClient(create_app(settings, llm=llm)) as c:
        reply = c.post("/api/chat", json={"message": "email ravi@example.com I'm late"}, headers=H).json()["reply"]
    assert "mailto:ravi@example.com" in reply
    nudge = [m for m in llm.seen[1][0] if m["role"] == "user"][-1]["text"]
    assert nudge.startswith("[System notice]") and "did not call" in nudge


def test_the_correction_happens_at_most_once(settings):
    llm = FakeLLM([LLMResponse(text="Your WhatsApp draft is ready, tap the button."),
                   LLMResponse(text="Your WhatsApp draft is ready, tap the button.")])
    with TestClient(create_app(settings, llm=llm)) as c:
        r = c.post("/api/chat", json={"message": "whatsapp amma"}, headers=H)
    assert r.status_code == 200 and len(llm.seen) == 2  # no loop


def test_ordinary_replies_are_not_second_guessed(settings):
    from backend.core.agent import claims_a_draft

    assert not claims_a_draft("It's 12:49 PM.") and not claims_a_draft("I proposed a folder; approve it.")
    assert claims_a_draft("Here's the email draft. Tap the button below.")


def test_a_described_but_missing_proposal_is_corrected_once(settings):
    # live gpt-oss said "I will propose creating a folder... tap Approve" without calling create_folder
    llm = FakeLLM([LLMResponse(text="I will propose creating the folder **Sreethan**. Please tap **Approve**."),
                   LLMResponse(calls=[ToolCall("create_folder", {"path": "Sreethan"})]),
                   LLMResponse(text="I proposed creating `Sreethan`; tap Approve to create it.")])
    with TestClient(create_app(settings, llm=llm)) as c:
        r = c.post("/api/chat", json={"message": "create a folder Sreethan"}, headers=H)
        pending = c.app.state.approvals.list("pending")
    assert r.status_code == 200 and len(pending) == 1 and pending[0]["tool"] == "create_folder"
    nudge = [m for m in llm.seen[1][0] if m["role"] == "user"][-1]["text"]
    assert nudge.startswith("[System notice]") and "no approval card exists" in nudge


def test_a_reminder_about_an_existing_card_is_not_second_guessed(settings):
    llm = FakeLLM([LLMResponse(calls=[ToolCall("create_folder", {"path": "a"})]),
                   LLMResponse(text="I proposed creating `a`."),
                   LLMResponse(text="It is waiting: please tap Approve in the dashboard.")])
    with TestClient(create_app(settings, llm=llm)) as c:
        c.post("/api/chat", json={"message": "make folder a"}, headers=H)
        c.post("/api/chat", json={"message": "yes do it"}, headers=H)
    assert len(llm.seen) == 3  # the reminder was accepted as is
