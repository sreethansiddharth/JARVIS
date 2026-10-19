from backend.core.llm import LLMError, LLMResponse, _rate_limit_error, _retry_after_seconds
from backend.core.project_builder import RetryingLLM

DAILY = ("429 RESOURCE_EXHAUSTED. Quota exceeded for metric: "
         "generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 20, "
         "model: gemini-3.8-flash\nPlease retry in 19h3m13.752948692s.")
MINUTE = "429 RESOURCE_EXHAUSTED. Quota exceeded per minute. Please retry in 41.2s."


def test_retry_after_parsing():
    assert round(_retry_after_seconds(DAILY)) == 19 * 3600 + 3 * 60 + 14
    assert _retry_after_seconds(MINUTE) == 41.2
    assert _retry_after_seconds("no hint here") is None
    # Groq: "ms" is milliseconds, not minutes (misreading it made a 0.45 s wait look like a used-up daily quota)
    assert _retry_after_seconds("Please try again in 450ms. Need more tokens?") == 0.45
    assert _retry_after_seconds("Please try again in 2m3.5s.") == 123.5
    assert _retry_after_seconds("Please try again in 1h0m0s.") == 3600


def test_groq_millisecond_wait_is_a_short_retryable_limit():
    e = _rate_limit_error("Rate limit reached for model `openai/gpt-oss-20b` on tokens per minute (TPM): Limit 8000, "
                          "Used 7900, Requested 512. Please try again in 723ms.", "Groq")
    assert e.retryable and e.retry_after == 0.723 and "daily" not in str(e)


def test_daily_quota_is_not_retryable_and_says_so():
    e = _rate_limit_error(DAILY)
    assert e.status == 429 and not e.retryable
    assert "daily quota" in str(e) and "19 hour" in str(e)


def test_short_rate_limit_is_retryable():
    e = _rate_limit_error(MINUTE)
    assert e.status == 429 and e.retryable
    assert LLMError("x", 503).retryable and not LLMError("x", 502).retryable


class Seq:
    def __init__(self, *steps):
        self.steps, self.calls = list(steps), 0

    def generate(self, *a):
        self.calls += 1
        s = self.steps.pop(0)
        if isinstance(s, Exception):
            raise s
        return s


def test_retrying_llm_gives_up_at_once_on_daily_quota():
    llm, waits = Seq(_rate_limit_error(DAILY)), []
    try:
        RetryingLLM(llm, waits.append).generate([], [], "")
    except LLMError as e:
        assert "daily quota" in str(e)
    else:
        raise AssertionError("expected LLMError")
    assert llm.calls == 1 and waits == []


def test_retrying_llm_retries_short_limits():
    ok = LLMResponse(text="hi")
    llm, waits = Seq(_rate_limit_error(MINUTE), ok), []
    assert RetryingLLM(llm, waits.append).generate([], [], "") is ok
    assert llm.calls == 2 and waits == [5]
