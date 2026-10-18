"""Thin LLM interface so the agent can be tested with a fake client. Gemini implementation below."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class LLMError(Exception):
    """A clear, user-presentable LLM failure. `status` is the HTTP status the API should return."""

    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class ToolCall:
    name: str
    args: dict


@dataclass
class LLMResponse:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None  # provider-native message, replayed verbatim within a turn (keeps thought signatures)


class LLMClient(Protocol):
    def generate(self, messages: list[dict], tools: list[dict], system: str) -> LLMResponse: ...


# Neutral message shapes used by the agent:
#   {"role": "user", "text": str}
#   {"role": "model", "text": str, "calls": [ToolCall], "raw": Any}
#   {"role": "tool", "name": str, "result": dict}


def map_gemini_error(e: Exception) -> LLMError:
    """Turn any Gemini SDK / network failure into a clear, user-presentable LLMError."""
    from google.genai import errors

    if isinstance(e, errors.APIError):
        code = getattr(e, "code", None)
        if code == 429:
            return LLMError("Gemini rate limit reached. Wait a moment and try again.", 429)
        if code in (400, 401, 403):
            return LLMError("Gemini rejected the request. Check GEMINI_API_KEY and GEMINI_MODEL in .env.", 502)
        return LLMError(f"Gemini service error ({code}). Try again shortly.", 502)
    return LLMError(f"Could not reach Gemini ({type(e).__name__}). Check your connection.", 503)


class GeminiClient:
    def __init__(self, api_key: str, model: str) -> None:
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self._model = model

    def generate(self, messages: list[dict], tools: list[dict], system: str) -> LLMResponse:
        from google.genai import errors, types

        contents: list[Any] = []
        pending_results: list[Any] = []

        def flush() -> None:
            if pending_results:
                contents.append(types.Content(role="user", parts=list(pending_results)))
                pending_results.clear()

        for m in messages:
            if m["role"] == "tool":
                pending_results.append(types.Part.from_function_response(name=m["name"], response=m["result"]))
                continue
            flush()
            if m["role"] == "user":
                contents.append(types.Content(role="user", parts=[types.Part(text=m["text"])]))
            else:
                parts = ([types.Part(text=m["text"])] if m.get("text") else []) + [
                    types.Part(function_call=types.FunctionCall(name=c.name, args=c.args)) for c in m.get("calls") or []
                ]
                contents.append(m.get("raw") or types.Content(role="model", parts=parts or [types.Part(text="")]))
        flush()

        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(name=t["name"], description=t["description"],
                                          parameters_json_schema=t["parameters"]) for t in tools
            ])] if tools else None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        try:
            resp = self._client.models.generate_content(model=self._model, contents=contents, config=config)
        except Exception as e:  # noqa: BLE001
            raise map_gemini_error(e) from None

        cand = resp.candidates[0] if resp.candidates else None
        if cand is None or cand.content is None or not cand.content.parts:
            return LLMResponse(text="(Gemini returned no response.)", raw=None)
        calls = [ToolCall(p.function_call.name, dict(p.function_call.args or {}))
                 for p in cand.content.parts if p.function_call]
        text = "".join(p.text for p in cand.content.parts if p.text and not getattr(p, "thought", False))
        return LLMResponse(text=text, calls=calls, raw=cand.content)
