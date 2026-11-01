"""v1.15 multiple chats: separate histories, several chats answering at once, approvals answered in the right chat."""
import threading
import time

from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.llm import LLMResponse, ToolCall

from .conftest import TOKEN

H = {"Authorization": f"Bearer {TOKEN}"}


class SlowLLM:
    """Answers each user message with 'echo: <message>' after a pause; records how many calls overlap."""

    def __init__(self, pause=0.6):
        self.pause, self.active, self.max_active, self.seen = pause, 0, 0, []
        self.lock = threading.Lock()

    def generate(self, messages, tools, system):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.seen.append([m.get("text") for m in messages if m["role"] == "user"])
        time.sleep(self.pause)
        with self.lock:
            self.active -= 1
        return LLMResponse(text="echo: " + messages[-1]["text"])


def new(c):
    return c.post("/api/conversations", headers=H).json()["conversation"]["id"]


def send(c, text, cid="main"):
    return c.post("/api/chat", headers=H, json={"message": text, "conversation_id": cid})


def history(c, cid):
    return [m["content"] for m in c.get(f"/api/chat/history?conversation_id={cid}", headers=H).json()["messages"]]


def test_chats_have_separate_histories_and_titles(settings):
    llm = SlowLLM(0)
    with TestClient(create_app(settings, llm=llm)) as c:
        a, b = new(c), new(c)
        send(c, "explain normalization for my quiz", a)
        send(c, "plan a trip to Goa", b)
        assert history(c, a) == ["explain normalization for my quiz", "echo: explain normalization for my quiz"]
        assert history(c, b) == ["plan a trip to Goa", "echo: plan a trip to Goa"]
        assert history(c, "main") == []
        assert llm.seen[1] == ["plan a trip to Goa"]  # the model never saw chat A's messages
        convs = {x["id"]: x for x in c.get("/api/conversations", headers=H).json()["conversations"]}
        assert convs[a]["title"] == "explain normalization for my quiz" and convs["main"]["title"] == "General"
        assert c.get("/api/conversations", headers=H).json()["conversations"][0]["id"] == b  # most recent first


def test_two_chats_answer_at_the_same_time_but_one_chat_one_at_a_time(settings):
    llm = SlowLLM(0.8)
    with TestClient(create_app(settings, llm=llm)) as c:
        a, b = new(c), new(c)
        results = {}

        def go(key, text, cid):
            results[key] = send(c, text, cid)

        t1 = threading.Thread(target=go, args=("a", "first", a))
        t2 = threading.Thread(target=go, args=("b", "second", b))
        t0 = time.monotonic()
        t1.start(), t2.start()
        time.sleep(0.2)
        busy = send(c, "again", a)  # chat A is still answering
        t1.join(), t2.join()
        assert llm.max_active == 2 and time.monotonic() - t0 < 1.5  # in parallel, not one after the other
        assert results["a"].json()["reply"] == "echo: first" and results["b"].json()["reply"] == "echo: second"
        assert busy.status_code == 409 and "still answering" in busy.json()["detail"]
        assert send(c, "again", a).status_code == 200  # free again afterwards


def test_approval_reply_goes_back_to_the_chat_that_proposed_it(settings):
    class LLM:
        def __init__(self):
            self.steps = [LLMResponse(calls=[ToolCall("create_folder", {"path": "trip"})]),
                          LLMResponse(text="Approve the card."), LLMResponse(text="Folder created!")]
            self.convs = []

        def generate(self, messages, tools, system):
            return self.steps.pop(0)

    with TestClient(create_app(settings, llm=LLM())) as c:
        b = new(c)
        send(c, "make a trip folder", b)
        [card] = c.get("/api/approvals", headers=H).json()["approvals"]
        assert card["conversation_id"] == b
        r = c.post(f"/api/approvals/{card['id']}/approve", headers=H, json={}).json()
        assert r["assistant_reply"] == "Folder created!" and r["assistant_conversation_id"] == b
        assert history(c, b)[-1] == "Folder created!" and "Folder created!" not in history(c, "main")


def test_rename_delete_and_general_is_kept(settings):
    with TestClient(create_app(settings, llm=SlowLLM(0))) as c:
        a = new(c)
        send(c, "hello", a)
        assert c.post(f"/api/conversations/{a}/rename", headers=H, json={"title": "Quiz prep"}).json()["conversation"]["title"] == "Quiz prep"
        assert c.delete(f"/api/conversations/{a}", headers=H).status_code == 200
        assert c.get(f"/api/chat/history?conversation_id={a}", headers=H).status_code == 404
        assert c.delete("/api/conversations/main", headers=H).status_code == 400
        assert send(c, "hi", "nosuchchat").status_code == 404
        assert c.get("/api/conversations").status_code == 401


def test_old_messages_and_jarvis_posts_land_in_general(settings):
    from backend.core.db import connect

    with TestClient(create_app(settings, llm=SlowLLM(0))) as c:
        with connect(settings.jarvis_db_path) as conn:  # how reminders / crew / check-ins post
            conn.execute("INSERT INTO chat_messages (created_at, role, content) VALUES ('2026-10-31', 'assistant', 'Reminder: x')")
        assert history(c, "main") == ["Reminder: x"]
