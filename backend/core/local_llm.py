"""JARVIS's own brain (v1.22): an open model running on THIS PC through Ollama. No API, no key, nothing leaves the PC.

Uses Ollama's native /api/chat (not the OpenAI-style endpoint) because a CPU-only laptop needs control the OpenAI one
doesn't give: the context size per request (Ollama otherwise silently cuts the START of an over-long prompt, which
is where JARVIS's instructions are), switching a model's "thinking" off (it burns minutes on a CPU), structured output
by JSON schema, and keeping the model loaded between messages.

If a request wouldn't fit the context, it raises the same 413 the agent already knows how to handle (it retries once
with fewer tools and no history) instead of sending something that would be silently cut.
"""
from __future__ import annotations

import json

from .llm import REASONING_EFFORT, LLMError, LLMResponse, ToolCall, _parse_json

CHARS_PER_TOKEN = 3.0  # conservative for JSON-heavy prompts (English prose is nearer 4)


def to_ollama_messages(messages: list[dict], system: str) -> list[dict]:
    """JARVIS's neutral messages -> Ollama chat messages. Tool results follow their calls by name; a call left without
    a result gets a placeholder; a result with no call is passed on as plain context."""
    out: list[dict] = [{"role": "system", "content": system}] if system else []
    open_calls: list[str] = []

    def close_open() -> None:
        for name in open_calls:
            out.append({"role": "tool", "tool_name": name, "content": json.dumps({"ok": False, "error": "not run"})})
        open_calls.clear()

    for m in messages:
        if m["role"] == "tool":
            if m["name"] in open_calls:
                open_calls.remove(m["name"])
                out.append({"role": "tool", "tool_name": m["name"], "content": json.dumps(m["result"], default=str)})
            else:
                close_open()
                out.append({"role": "user", "content": f"[{m['name']} result] " + json.dumps(m["result"], default=str)})
            continue
        close_open()
        if m["role"] == "user":
            out.append({"role": "user", "content": m["text"]})
            continue
        calls = m.get("calls") or []
        msg: dict = {"role": "assistant", "content": m.get("text") or ""}
        if calls:
            msg["tool_calls"] = [{"function": {"name": c.name, "arguments": c.args}} for c in calls]
            open_calls.extend(c.name for c in calls)
        out.append(msg)
    close_open()
    return out


def from_ollama_message(msg: dict) -> LLMResponse:
    calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except ValueError:
                args = {}
        calls.append(ToolCall(fn.get("name", ""), args if isinstance(args, dict) else {}))
    text = (msg.get("content") or "").strip()
    if not text and not calls:
        text = "(The model returned no response.)"
    return LLMResponse(text=text, calls=calls)


class OllamaClient:
    LABEL = "the local model"

    def __init__(self, base_url: str, model: str, num_ctx: int = 8192, num_predict: int = 768,
                 keep_alive: str = "30m", timeout: float = 900, transport=None, logger=None) -> None:
        import httpx

        self.base_url, self.model, self.num_ctx, self.num_predict = base_url.rstrip("/"), model, num_ctx, num_predict
        self.keep_alive, self.logger = keep_alive, logger
        self.chars_per_token = CHARS_PER_TOKEN  # starts cautious; learns the real figure from the model's own count
        self._sent_chars = 0
        self.last_stats: dict = {}  # prompt/generation speed of the latest call, for the dashboard
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout, transport=transport)

    # ---- size guard ----
    def _check_fits(self, *parts) -> None:
        chars = sum(len(json.dumps(p, default=str)) if not isinstance(p, str) else len(p) for p in parts)
        self._sent_chars = chars
        room = self.num_ctx - self.num_predict
        if chars / self.chars_per_token > room:
            raise LLMError(f"The request is too large for the local model's {self.num_ctx}-token memory. "
                           "Ask for something smaller.", 413, retryable=False)

    # ---- plumbing ----
    def _error(self, status: int, text: str) -> LLMError:
        low = text.lower()
        if status == 404 or "not found" in low:
            return LLMError(f"The local model '{self.model}' isn't installed. Run: ollama pull {self.model}", 502)
        if status == 400:
            return LLMError("The local model rejected the request. Check LOCAL_MODEL in .env (it must support tools).", 502)
        if status >= 500:
            return LLMError(f"The local model failed ({status}). It may be out of memory: close other apps or pick a "
                            "smaller LOCAL_MODEL.", 503)
        return LLMError(f"The local model error ({status}).", 502)

    def _post(self, body: dict) -> dict:
        import httpx

        try:
            r = self._http.post("/api/chat", json=body)
        except httpx.ConnectError:
            raise LLMError(f"Can't reach Ollama at {self.base_url}. Is it running? (start the Ollama app)", 503) from None
        except httpx.HTTPError as e:
            raise LLMError(f"Could not reach the local model ({type(e).__name__}).", 503) from None
        if r.status_code != 200:
            raise self._error(r.status_code, r.text[:1000])
        try:
            data = r.json()
        except ValueError:
            raise LLMError("The local model returned something unreadable.", 502, retryable=False) from None
        used = int(data.get("prompt_eval_count") or 0)
        ev = int(data.get("eval_count") or 0)
        pd, ed = (data.get("prompt_eval_duration") or 0) / 1e9, (data.get("eval_duration") or 0) / 1e9
        self.last_stats = {"prompt_tokens": used, "output_tokens": ev,
                           "prompt_tps": round(used / pd, 1) if pd else None, "gen_tps": round(ev / ed, 1) if ed else None,
                           "total_s": round((data.get("total_duration") or 0) / 1e9, 1)}
        if used > 300 and self._sent_chars:  # the model's count is the truth: blend it in (never below 2.5 or above 5)
            self.chars_per_token = max(2.5, min(5.0, 0.6 * self.chars_per_token + 0.4 * (self._sent_chars / used)))
        if used >= self.num_ctx - 2:  # the estimate was off and Ollama cut the start of the prompt: don't trust this answer
            raise LLMError("The request filled the local model's memory and was cut. Ask for something smaller.", 413,
                           retryable=False)
        return data

    def _body(self, messages: list[dict], think: bool, temperature: float) -> dict:
        return {"model": self.model, "messages": messages, "stream": False, "think": think,
                "keep_alive": self.keep_alive,
                "options": {"num_ctx": self.num_ctx, "num_predict": self.num_predict, "temperature": temperature}}

    def _chat(self, body: dict) -> dict:
        try:
            return self._post(body)
        except LLMError as e:
            # a model that has no thinking mode can reject the `think` field: ask again without it
            if body.get("think") is False and e.status == 502 and "rejected" in str(e):
                body = {k: v for k, v in body.items() if k != "think"}
                return self._post(body)
            raise

    def warm_up(self) -> bool:
        """Load the model into memory now (an empty chat request does exactly that), so the first real message
        doesn't also pay for reading 3+ GB from disk. Never raises."""
        try:
            # the same context size as real requests, or Ollama would load it once here and again for the first message
            r = self._http.post("/api/chat", json={"model": self.model, "messages": [], "keep_alive": self.keep_alive,
                                                   "options": {"num_ctx": self.num_ctx}})
            return r.status_code == 200
        except Exception:  # noqa: BLE001
            return False

    def prefill(self, system: str, tools: list[dict]) -> bool:
        """Read JARVIS's fixed instructions and core tool list now (one throw-away token out). A model with an ordinary
        attention cache then re-reads only the new message later, so the first real message is fast; a hybrid model
        (Qwen3.5) can only reuse an identical prompt, so there it helps little. Never raises."""
        try:
            body = self._body([{"role": "system", "content": system}, {"role": "user", "content": "Hi"}], think=False,
                              temperature=0)
            body["options"]["num_predict"] = 1
            if tools:
                body["tools"] = [{"type": "function", "function": {"name": x["name"], "description": x["description"],
                                                                   "parameters": x["parameters"]}} for x in tools]
            return self._http.post("/api/chat", json=body).status_code == 200
        except Exception:  # noqa: BLE001
            return False

    # ---- the LLMClient interface ----
    def generate(self, messages: list[dict], tools: list[dict], system: str) -> LLMResponse:
        msgs = to_ollama_messages(messages, system)
        tool_defs = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                       "parameters": t["parameters"]}} for t in tools]
        self._check_fits(msgs, tool_defs)
        body = self._body(msgs, think=REASONING_EFFORT.get() == "high", temperature=0.4)  # think only when asked to
        if tool_defs:
            body["tools"] = tool_defs
        return from_ollama_message(self._chat(body).get("message") or {})

    def generate_json(self, prompt: str, schema: dict, system: str = "") -> dict:
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        self._check_fits(msgs, schema)
        body = self._body(msgs, think=False, temperature=0)
        body["format"] = schema  # Ollama's structured output: the reply must match the schema
        return _parse_json((self._chat(body).get("message") or {}).get("content") or "")
