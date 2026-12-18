"""Thin LLM interface so the agent can be tested with a fake client. Gemini and Groq implementations below."""
from __future__ import annotations

import contextvars
from dataclasses import dataclass, field
from typing import Any, Protocol


class LLMError(Exception):
    """A clear, user-presentable LLM failure. `status` is the HTTP status the API should return."""

    def __init__(self, message: str, status: int = 502, retryable: bool | None = None,
                 retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after  # seconds the provider asked us to wait, if it said
        # waiting a little helps with per-minute limits and overload, never with a used-up daily quota
        self.retryable = status in (429, 503) if retryable is None else retryable


def _retry_after_seconds(text: str) -> float | None:
    """Parse 'Please retry in 19h3m13.7s' (Gemini) / 'Please try again in 1m2.5s' or '450ms' (Groq)."""
    import re

    m = re.search(r"(?:retry|try again) in ((?:[\d.]+(?:ms|h|m|s))+)", text)
    if not m:
        return None
    scale = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
    return sum(float(v) * scale[u] for v, u in re.findall(r"([\d.]+)(ms|h|m|s)", m.group(1)))


def _rate_limit_error(text: str, provider: str = "Gemini") -> LLMError:
    wait = _retry_after_seconds(text)
    daily = "PerDay" in text or "per day" in text.lower() or (wait is not None and wait > 600)
    if not daily:
        return LLMError(f"{provider} rate limit reached. Wait a moment and try again.", 429, retry_after=wait)
    when = f" It resets in about {max(1, round(wait / 3600))} hour(s)." if wait else ""
    return LLMError(f"{provider}'s daily quota for this model is used up." + when +
                    f" Wait, switch {provider.upper()}_MODEL in .env to another model, or upgrade the plan for the key.",
                    429, retryable=False)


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

    # v1.16: one prompt in, one JSON object out, shaped by `schema` (the provider's structured-output feature).
    def generate_json(self, prompt: str, schema: dict, system: str = "") -> dict: ...


def _parse_json(text: str) -> dict:
    """The model's JSON text -> dict. Tolerates a ```json fence; raises LLMError if it isn't a JSON object."""
    import json

    t = (text or "").strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[4:] if t.lower().startswith("json") else t
    try:
        data = json.loads(t)
    except ValueError:
        raise LLMError("The model did not return valid JSON.", 502, retryable=False) from None
    if not isinstance(data, dict):
        raise LLMError("The model did not return a JSON object.", 502, retryable=False)
    return data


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
            return _rate_limit_error(str(e))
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
        return self._to_response(cand)

    def generate_json(self, prompt: str, schema: dict, system: str = "") -> dict:
        """Gemini structured output: response_mime_type=application/json + the JSON schema (enums are enforced)."""
        from google.genai import types

        config = types.GenerateContentConfig(system_instruction=system or None, response_mime_type="application/json",
                                             response_json_schema=schema)
        try:
            resp = self._client.models.generate_content(model=self._model, contents=prompt, config=config)
        except Exception as e:  # noqa: BLE001
            raise map_gemini_error(e) from None
        return _parse_json(resp.text or "")

    @staticmethod
    def _to_response(cand) -> LLMResponse:
        calls = [ToolCall(p.function_call.name, dict(p.function_call.args or {}))
                 for p in cand.content.parts if p.function_call]
        text = "".join(p.text for p in cand.content.parts if p.text and not getattr(p, "thought", False))
        return LLMResponse(text=text, calls=calls, raw=cand.content)


# ---------------------------------------------------------------- Groq (OpenAI-compatible chat completions)
GROQ_BASE_URL = "https://api.groq.com/openai/v1"


def map_groq_error(status: int, body: str) -> LLMError:
    """Turn a Groq HTTP error into a clear, user-presentable LLMError."""
    if status == 429:
        return _rate_limit_error(body, "Groq")
    if status == 413:
        return LLMError("The request is too large for this Groq model's per-minute token limit. "
                        "Try a model with higher limits, or ask for something smaller.", 413, retryable=False)
    if status == 400 and ("tool_use_failed" in body or "failed_generation" in body):
        # the model produced a malformed tool call; asking again usually works
        return LLMError("Groq's model produced an invalid tool call. Try again.", 502, retryable=True)
    if status in (401, 403):
        return LLMError("Groq rejected the API key. Check GROQ_API_KEY in .env.", 502)
    if status in (400, 404):
        return LLMError("Groq rejected the request. Check GROQ_MODEL in .env.", 502)
    if status >= 500:
        return LLMError(f"Groq service error ({status}). Try again shortly.", 503)
    return LLMError(f"Groq error ({status}).", 502)


def to_openai_messages(messages: list[dict], system: str) -> list[dict]:
    """Neutral messages -> OpenAI chat format. Tool results are matched to their call ids by name, in order;
    any call left without a result gets a placeholder (the API rejects unanswered tool calls)."""
    import json

    out: list[dict] = [{"role": "system", "content": system}] if system else []
    open_calls: list[tuple[str, str]] = []  # (id, name) still waiting for a result
    turn = 0

    def close_open() -> None:
        for cid, _name in open_calls:
            out.append({"role": "tool", "tool_call_id": cid, "content": json.dumps({"ok": False, "error": "not run"})})
        open_calls.clear()

    for m in messages:
        if m["role"] == "tool":
            idx = next((i for i, (_, n) in enumerate(open_calls) if n == m["name"]), None)
            if idx is None:  # a result with no matching call: pass it on as plain context
                close_open()
                out.append({"role": "user", "content": f"[{m['name']} result] " + json.dumps(m["result"], default=str)})
                continue
            cid, _ = open_calls.pop(idx)
            out.append({"role": "tool", "tool_call_id": cid, "content": json.dumps(m["result"], default=str)})
            continue
        close_open()
        if m["role"] == "user":
            out.append({"role": "user", "content": m["text"]})
            continue
        calls = m.get("calls") or []
        raw = m.get("raw") if isinstance(m.get("raw"), dict) else {}
        raw_ids = [c.get("id") for c in raw.get("tool_calls") or []]
        turn += 1
        msg: dict = {"role": "assistant", "content": m.get("text") or ""}
        if calls:
            tcs = []
            for j, c in enumerate(calls):
                cid = raw_ids[j] if j < len(raw_ids) and raw_ids[j] else f"call_{turn}_{j}"
                tcs.append({"id": cid, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.args)}})
                open_calls.append((cid, c.name))
            msg["tool_calls"] = tcs
        out.append(msg)
    close_open()
    return out


def from_openai_message(msg: dict) -> LLMResponse:
    import json

    calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            args = {}
        calls.append(ToolCall(fn.get("name", ""), args if isinstance(args, dict) else {}))
    text = msg.get("content") or ""
    if not text and not calls:
        text = "(The model returned no response.)"
    return LLMResponse(text=text, calls=calls, raw={"tool_calls": [{"id": tc.get("id")} for tc in msg.get("tool_calls") or []]})


# v1.18 adaptive thinking: the agent sets this for one turn ("low" / "medium" / "high"); empty = the configured default
REASONING_EFFORT: contextvars.ContextVar[str] = contextvars.ContextVar("reasoning_effort", default="")


class GroqClient:
    LABEL = "Groq"

    def _unreachable(self, e: Exception) -> LLMError:
        return LLMError(f"Could not reach {self.LABEL} ({type(e).__name__}). Check your connection.", 503)

    def _error(self, status: int, body: str) -> LLMError:
        return map_groq_error(status, body)

    def __init__(self, api_key: str, model: str, base_url: str = GROQ_BASE_URL, transport=None,
                 reasoning_effort: str = "") -> None:
        import httpx

        self._model = model
        self._reasoning_effort = reasoning_effort
        self._http = httpx.Client(base_url=base_url, timeout=120, transport=transport,
                                  headers={"Authorization": f"Bearer {api_key}"})

    def generate(self, messages: list[dict], tools: list[dict], system: str) -> LLMResponse:
        import httpx

        body: dict = {"model": self._model, "messages": to_openai_messages(messages, system)}
        effort = REASONING_EFFORT.get() or self._reasoning_effort
        if effort and self._model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = effort
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                               "parameters": t["parameters"]}} for t in tools]
            body["tool_choice"] = "auto"
        try:
            r = self._http.post("/chat/completions", json=body)
        except httpx.HTTPError as e:
            raise self._unreachable(e) from None
        if r.status_code != 200:
            raise self._error(r.status_code, r.text[:2000])
        try:
            msg = r.json()["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            return LLMResponse(text="(The model returned no response.)")
        return from_openai_message(msg)

    def generate_json(self, prompt: str, schema: dict, system: str = "") -> dict:
        """Groq structured output: response_format json_schema (strict where the model supports it)."""
        import httpx

        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        body: dict = {"model": self._model, "messages": msgs,
                      "response_format": {"type": "json_schema",
                                          "json_schema": {"name": "result", "schema": schema, "strict": True}}}
        if self._reasoning_effort and self._model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = self._reasoning_effort
        try:
            r = self._http.post("/chat/completions", json=body)
        except httpx.HTTPError as e:
            raise self._unreachable(e) from None
        if r.status_code != 200:
            raise self._error(r.status_code, r.text[:2000])
        try:
            content = r.json()["choices"][0]["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMError("The model returned no response.", 502, retryable=False) from None
        return _parse_json(content)


# ---------------------------------------------------------------- FreeLLMAPI (v1.21)
class FreeLLMAPIClient(GroqClient):
    """FreeLLMAPI (github.com/tashfeenahmed/freellmapi): a router you run yourself that stacks the free tiers of many
    providers behind one OpenAI-compatible /v1. Same wire format as Groq; the differences are the error texts and that
    the model behind a request can be any provider's, so structured output falls back to plain JSON mode."""

    LABEL = "FreeLLMAPI"

    def __init__(self, api_key: str, model: str, base_url: str, transport=None) -> None:
        super().__init__(api_key, model, base_url, transport, reasoning_effort="")
        self._base_url = base_url

    def _unreachable(self, e: Exception) -> LLMError:
        return LLMError(f"Could not reach FreeLLMAPI at {self._base_url} ({type(e).__name__}). Is it running?", 503)

    def _error(self, status: int, body: str) -> LLMError:
        if status == 429:
            return _rate_limit_error(body, "FreeLLMAPI")
        if status == 413:
            return LLMError("The request is too large for the model FreeLLMAPI picked. Ask for something smaller.", 413,
                            retryable=False)
        if status in (401, 403):
            return LLMError("FreeLLMAPI rejected the key. Check FREELLMAPI_API_KEY in .env (the unified key from "
                            "FreeLLMAPI's Keys page).", 502)
        if status in (400, 404, 422):
            return LLMError("FreeLLMAPI couldn't serve that request. Check FREELLMAPI_MODEL in .env, and that its Keys "
                            "page has a key for a provider that serves the model.", 502)
        if status >= 500:
            return LLMError(f"FreeLLMAPI or its provider failed ({status}). Try again shortly.", 503)
        return LLMError(f"FreeLLMAPI error ({status}).", 502)

    def generate_json(self, prompt: str, schema: dict, system: str = "") -> dict:
        """Strict JSON-schema output first; if the routed model can't do that, plain JSON mode with the schema in the
        prompt (verified on Groq: Qwen3.8 refuses strict schemas but answers JSON mode fine)."""
        import json

        import httpx

        last: LLMError | None = None
        for strict in (True, False):
            sys_msg = system if strict else (
                (system + "\n\n" if system else "") + "Reply with ONLY one JSON object that matches this JSON Schema, "
                "no prose, no code fence:\n" + json.dumps(schema))
            msgs = ([{"role": "system", "content": sys_msg}] if sys_msg else []) + [{"role": "user", "content": prompt}]
            fmt = ({"type": "json_schema", "json_schema": {"name": "result", "schema": schema, "strict": True}}
                   if strict else {"type": "json_object"})
            try:
                r = self._http.post("/chat/completions", json={"model": self._model, "messages": msgs,
                                                               "response_format": fmt})
            except httpx.HTTPError as e:
                raise self._unreachable(e) from None
            if r.status_code != 200:
                err = self._error(r.status_code, r.text[:2000])
                if err.status in (429, 503) or r.status_code in (401, 403, 413, 429):
                    raise err  # a different JSON mode won't fix quota, connectivity or a bad key
                last = err
                continue
            try:
                content = r.json()["choices"][0]["message"].get("content") or ""
                return _parse_json(content)
            except (ValueError, KeyError, IndexError, TypeError):
                last = LLMError("The model returned no response.", 502, retryable=False)
            except LLMError as e:  # not valid JSON in this mode
                last = e
        raise last  # type: ignore[misc]


class FallbackLLM:
    """The primary model, with a backup for when the primary is down, rate-limited or can't serve the request. A bad
    key (401/403) is NOT hidden, and an oversized request (413) goes back to the agent, which shrinks it. Every
    fallback is logged, so the Activity log shows when the backup answered."""

    def __init__(self, primary: LLMClient, backup: LLMClient, logger=None, names: tuple[str, str] = ("primary", "backup")) -> None:
        self.primary, self.backup, self.logger, self.names = primary, backup, logger, names

    def _call(self, method: str, *args):
        try:
            return getattr(self.primary, method)(*args)
        except LLMError as e:
            if e.status in (401, 403, 413):
                raise
            if self.logger:
                self.logger.log("llm_fallback", f"{self.names[0]} failed ({e.status}); {self.names[1]} answered instead",
                                status=e.status, primary=self.names[0], backup=self.names[1])
            return getattr(self.backup, method)(*args)

    def generate(self, messages: list[dict], tools: list[dict], system: str) -> LLMResponse:
        return self._call("generate", messages, tools, system)

    def generate_json(self, prompt: str, schema: dict, system: str = "") -> dict:
        return self._call("generate_json", prompt, schema, system)


def _groq(settings, model: str) -> GroqClient:
    return GroqClient(settings.groq_api_key, model, reasoning_effort=settings.groq_reasoning_effort)


def make_llm(settings, model: str | None = None, logger=None) -> LLMClient | None:
    """The chat/agent client for the configured provider (optionally a different model), or None if not configured."""
    if not settings.llm_configured:
        return None
    if settings.jarvis_llm_provider == "local":
        from .local_llm import OllamaClient

        return OllamaClient(settings.local_base_url, model or settings.local_model, settings.local_num_ctx,
                            settings.local_num_predict, settings.local_keep_alive, logger=logger)
    if settings.jarvis_llm_provider == "freellmapi":
        primary = FreeLLMAPIClient(settings.freellmapi_api_key, model or settings.freellmapi_model,
                                   settings.freellmapi_base_url)
        if model is None and settings.freellmapi_fallback_to_groq and settings.groq_api_key and settings.groq_model:
            return FallbackLLM(primary, _groq(settings, settings.groq_model), logger, ("FreeLLMAPI", "Groq"))
        return primary
    if settings.jarvis_llm_provider == "groq":
        return _groq(settings, model or settings.groq_model)
    return GeminiClient(settings.gemini_api_key, model or settings.gemini_model)


def make_check_llms(settings, logger=None) -> tuple[LLMClient | None, LLMClient | None, tuple[str, str, str]]:
    """The verifier and finalizer for think -> verify -> finalize (v1.20), plus the three model names for the note
    under a reply. They must be a different model from the thinker, and never get tools."""
    thinker = settings.llm_model
    if settings.jarvis_llm_provider == "groq":
        v, f = settings.groq_verifier_model, settings.groq_finalizer_model
        return make_llm(settings, v), make_llm(settings, f), (thinker, v, f)
    if settings.jarvis_llm_provider == "freellmapi":
        if settings.groq_api_key:  # a different provider and family; Groq is set up anyway (voice, Prompt Guard)
            v, f = settings.groq_verifier_model, settings.groq_finalizer_model
            return _groq(settings, v), _groq(settings, f), (thinker, v, f)
        v, f = settings.freellmapi_verifier_model, settings.freellmapi_finalizer_model
        return make_llm(settings, v), make_llm(settings, f), (thinker, v, f)
    llm = make_llm(settings)
    return llm, llm, (thinker, thinker, thinker)

