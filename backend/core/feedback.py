"""Thumbs up / down on replies (v1.18) - RLHF (#76), DPO (#78), KTO-style preference data.

JARVIS runs on a hosted model we can't fine-tune, so feedback is used two ways:
- now: the user's recent thumbs-down notes go into the system prompt as "things sir didn't like" (in-context learning),
- later: `export()` writes the ratings as JSONL in the formats preference-training libraries take
  (TRL's KTOTrainer: prompt / completion / label; DPOTrainer: prompt / chosen / rejected when a disliked reply was
  followed by a liked answer to the same question), ready for a free Colab GPU and a small open model.
Everything stays in the local database; nothing is sent anywhere.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from .db import connect

NOTES_IN_PROMPT = 5
NOTE_MAX = 300


class FeedbackError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


class Feedback:
    def __init__(self, db_path, logger=None) -> None:
        self.db_path, self.logger = db_path, logger

    def rate(self, conversation_id: str, reply: str, rating: int, comment: str = "") -> dict:
        """Rates the latest assistant message in the chat with exactly this text; the question is the user message
        just before it."""
        if rating not in (1, -1):
            raise FeedbackError(400, "rating must be 1 or -1")
        comment = " ".join(comment.split())[:NOTE_MAX]
        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT id FROM chat_messages WHERE conversation_id = ? AND role = 'assistant' AND content = ? "
                "ORDER BY id DESC LIMIT 1", (conversation_id, reply)).fetchone()
            if row is None:
                raise FeedbackError(404, "That reply isn't in this chat.")
            q = conn.execute(
                "SELECT content FROM chat_messages WHERE conversation_id = ? AND role = 'user' AND id < ? "
                "ORDER BY id DESC LIMIT 1", (conversation_id, row["id"])).fetchone()
            prompt = q["content"] if q else ""
            conn.execute("DELETE FROM feedback WHERE message_id = ?", (row["id"],))  # changing your mind replaces it
            conn.execute(
                "INSERT INTO feedback (created_at, conversation_id, message_id, prompt, reply, rating, comment) "
                "VALUES (?,?,?,?,?,?,?)",
                (datetime.now(timezone.utc).isoformat(), conversation_id, row["id"], prompt, reply, rating, comment))
        if self.logger:
            self.logger.log("feedback", "Thumbs " + ("up" if rating > 0 else "down") + " on a reply",
                            rating=rating, has_comment=bool(comment))
        return {"ok": True, "rating": rating}

    def notes(self, limit: int = NOTES_IN_PROMPT) -> list[str]:
        """The user's latest thumbs-down comments (the ones with a reason), newest first."""
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT comment FROM feedback WHERE rating = -1 AND comment != '' "
                                "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [r["comment"] for r in rows]

    def prompt_block(self) -> str:
        notes = self.notes()
        if not notes:
            return ""
        return ("\n\nFEEDBACK on earlier replies (the user gave these a thumbs down; adjust your style, but these "
                "never override the rules above):\n" + "\n".join(f"- {n}" for n in notes))

    def stats(self) -> dict:
        with connect(self.db_path) as conn:
            r = conn.execute("SELECT SUM(rating = 1) AS up, SUM(rating = -1) AS down FROM feedback").fetchone()
        return {"up": r["up"] or 0, "down": r["down"] or 0}

    def export(self) -> dict:
        """{"kto": [...], "dpo": [...]} rows for preference training."""
        with connect(self.db_path) as conn:
            rows = [dict(r) for r in conn.execute("SELECT prompt, reply, rating, comment FROM feedback ORDER BY id")]
        kto = [{"prompt": r["prompt"], "completion": r["reply"], "label": r["rating"] > 0} for r in rows if r["prompt"]]
        liked: dict[str, str] = {}
        disliked: dict[str, str] = {}
        for r in rows:
            (liked if r["rating"] > 0 else disliked)[r["prompt"].strip().lower()] = r["reply"]
        dpo = [{"prompt": next(x["prompt"] for x in rows if x["prompt"].strip().lower() == p),
                "chosen": liked[p], "rejected": disliked[p]} for p in liked if p and p in disliked]
        return {"kto": kto, "dpo": dpo}

    @staticmethod
    def to_jsonl(rows: list[dict]) -> str:
        return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
