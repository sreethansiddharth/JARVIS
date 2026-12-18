"""Settings loader. Fails closed: the server refuses to start without a token hash or workspace."""
from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VERSION = "1.22.0"


class ConfigError(Exception):
    pass


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    # Which model provider answers chat, plans and builds projects: "gemini" (default), "groq", "freellmapi" or "local".
    jarvis_llm_provider: str = "gemini"
    gemini_api_key: str = ""
    gemini_model: str = ""
    groq_api_key: str = ""
    groq_model: str = ""
    groq_stt_model: str = "whisper-large-v3-turbo"  # Groq speech-to-text model for voice input
    # gpt-oss models on Groq: low/medium/high. Reasoning tokens count toward the free tier's 8000 tokens/minute.
    groq_reasoning_effort: str = "low"
    # v1.21 FreeLLMAPI: a router YOU run (github.com/tashfeenahmed/freellmapi) that stacks many providers' free tiers.
    # Needs its unified key. The default model is the top of its catalog that has tools and a usable free quota.
    freellmapi_api_key: str = ""
    freellmapi_base_url: str = "http://127.0.0.1:3001/v1"
    freellmapi_model: str = "qwen/qwen3.8-max:free"
    freellmapi_verifier_model: str = "auto:smart"  # only used when there is no Groq key for the verifier (v1.20)
    freellmapi_finalizer_model: str = "auto:fast"
    freellmapi_fallback_to_groq: bool = True
    # v1.22 LOCAL brain: an open model running on THIS PC through Ollama. No API, no key, nothing leaves the PC.
    local_base_url: str = "http://127.0.0.1:11434"
    local_model: str = "qwen3.5:4b"  # tested best for tool use on this CPU (a dense Qwen3 4B reused its cache but called tools badly)
    local_num_ctx: int = 8192  # the model's working memory in tokens (more = slower and more RAM)
    local_num_predict: int = 768  # longest reply, in tokens
    local_keep_alive: str = "2h"  # keep the model loaded between messages (a reload costs 10-60 s)
  # answer with Groq when FreeLLMAPI is down or out of quota
    jarvis_token_hash: str
    jarvis_workspace: Path
    jarvis_host: str = "127.0.0.1"
    jarvis_port: int = 5000
    jarvis_wake_word: bool = False  # optional local "Hey Jarvis" detection (needs extra packages); OFF by default
    jarvis_wake_threshold: float = 0.6
    # Send WhatsApp messages from your own account via WhatsApp Web after you approve each one (link it in Settings)
    jarvis_whatsapp_send: bool = False
    jarvis_whatsapp_daily_cap: int = 30
    jarvis_phone_country_code: str = ""  # used for WhatsApp drafts when a number has no country code, e.g. 91
    # --- v1.4 Project Builder ---
    jarvis_project_call_budget: int = 300  # max model calls per project (planner + agents); pauses when used up
    jarvis_auto_approve_daily_cap: int = 200  # max auto-approved Tier 1 actions per project per day
    jarvis_agent_max_tool_calls: int = 40  # tool calls one sub-agent may make
    jarvis_check_timeout_seconds: int = 180  # a single check command may run this long
    # Optional per-role model routing (for the active provider). Empty = use GEMINI_MODEL / GROQ_MODEL. Routing to an external coding tool is not implemented.
    jarvis_model_planner: str = ""
    jarvis_model_builder: str = ""
    jarvis_model_integration: str = ""
    jarvis_external_coding_tool: str = ""
    # Folders outside the workspace the file tools may also use (full paths, comma-separated), e.g. Downloads.
    # Every change there is Tier 3 (its own approval). JARVIS's own folder is always refused.
    jarvis_extra_folders: str = ""
    jarvis_allowed_origins: str = ""  # comma-separated extra dashboard origins, e.g. https://pc.tail1234.ts.net
    # --- v1.5 Cloud + laptop ---
    # "local" (default): everything runs on this PC. "cloud": an always-on server; laptop tools (files, git, projects,
    # installs, WhatsApp sending) are run by the laptop over the laptop link, and queued while it is offline.
    jarvis_role: str = "local"
    jarvis_link_token_hash: str = ""  # cloud: SHA-256 of the laptop link secret
    jarvis_cloud_url: str = ""  # laptop: e.g. https://jarvis-cloud.tail1234.ts.net - empty = no link
    jarvis_link_token: str = ""  # laptop: the link secret itself (python -m backend.scripts.make_link_token)
    # --- v1.6 Agent Factory ---
    jarvis_factory_monthly_calls: int = 300  # default monthly model-call budget for a new organization
    jarvis_factory_max_upload_mb: int = 10
    jarvis_factory_workers: int = 2  # background jobs (document processing, evaluations, runs) at the same time
    jarvis_factory_cost_per_1k_tokens: float = 0.0  # for cost ESTIMATES only; 0 = don't show a cost
    jarvis_model_factory: str = ""  # optional model for factory agents (active provider); empty = the main model
    # --- v1.7 Task Crew ---
    jarvis_crew_parallel: int = 2  # task agents calling the model at the same moment (free tiers limit tokens/minute)
    # --- v1.8 Claude Code projects ---
    jarvis_claude_model: str = ""  # e.g. sonnet / opus; empty = your Claude Code default
    jarvis_claude_max_turns: int = 300  # per run (the first build, or one follow-up message)
    # --- v1.9 Gmail (read-only) ---
    jarvis_gmail: bool = False  # opt-in; the sign-in itself is kept in Windows Credential Manager
    # --- v1.10 Personality ---
    jarvis_user_name: str = "sir"  # what JARVIS calls you in greetings and briefings ("sir", or your name)
    # --- v1.11 Brain (observe -> propose; never acts) ---
    jarvis_brain_max_iterations: int = 10  # model calls per run
    jarvis_brain_max_tool_calls: int = 25  # tool calls per run
    jarvis_brain_timeout_seconds: int = 240  # per run
    jarvis_brain_daily_calls: int = 40  # model calls per day, all runs together
    jarvis_brain_daily_tokens: int = 200000  # ESTIMATED tokens per day (provider token counts aren't available)
    # --- v1.17 ---
    # v1.20 think -> verify -> finalize: auto (substantial answers), always, or off
    jarvis_answer_check: str = "auto"
    groq_verifier_model: str = "qwen/qwen3.8-27b"  # a different model family checks the draft
    groq_finalizer_model: str = "openai/gpt-oss-20b"  # a third model writes the final answer
    jarvis_prompt_budget_chars: int = 22000  # v1.19 (Groq): bigger requests offer only the tools needed
    jarvis_injection_guard: bool = True  # v1.18: score untrusted tool output with Prompt Guard 2 (needs GROQ_API_KEY)
    jarvis_router_log: bool = False  # opt-in: log requests + chosen tools locally, for training a small router model
    jarvis_log_dir: Path = Path("./data/logs")
    jarvis_db_path: Path = Path("./data/jarvis.db")

    @field_validator("jarvis_token_hash", "jarvis_workspace", mode="before")
    @classmethod
    def _not_blank(cls, v):
        if v is None or str(v).strip() == "":
            raise ValueError("must not be empty")
        return v

    @field_validator("jarvis_token_hash")
    @classmethod
    def _hash_format(cls, v: str) -> str:
        v = v.strip().lower()
        if len(v) != 64 or any(c not in "0123456789abcdef" for c in v):
            raise ValueError("must be a SHA-256 hex digest (run: python -m backend.scripts.make_token)")
        return v

    @field_validator("jarvis_log_dir", "jarvis_db_path")
    @classmethod
    def _anchor(cls, v: Path) -> Path:
        # Relative paths are anchored to the project root, not the current directory.
        return (v if v.is_absolute() else PROJECT_ROOT / v).resolve()

    @field_validator("jarvis_workspace")
    @classmethod
    def _workspace(cls, v: Path) -> Path:
        return Path(v).expanduser().resolve()

    @field_validator("jarvis_llm_provider")
    @classmethod
    def _provider(cls, v: str) -> str:
        v = (v or "gemini").strip().lower()
        if v not in ("gemini", "groq", "freellmapi", "local"):
            raise ValueError("must be 'gemini', 'groq', 'freellmapi' or 'local'")
        return v

    @field_validator("local_base_url")
    @classmethod
    def _local_url(cls, v: str) -> str:
        v = (v or "").strip().rstrip("/")
        scheme, _, rest = v.partition("://")
        host = rest.split("/", 1)[0].rsplit(":", 1)[0].strip("[]").lower()
        if scheme == "https" or (scheme == "http" and host in ("127.0.0.1", "::1", "localhost")):
            return v
        raise ValueError("must start with https:// (plain http only for 127.0.0.1 / localhost)")

    @field_validator("freellmapi_base_url")
    @classmethod
    def _freellmapi_url(cls, v: str) -> str:
        # the unified key travels in this request: plain http only to this PC
        v = (v or "").strip().rstrip("/")
        scheme, _, rest = v.partition("://")
        host = rest.split("/", 1)[0].rsplit(":", 1)[0].strip("[]").lower()
        if scheme == "https" or (scheme == "http" and host in ("127.0.0.1", "::1", "localhost")):
            return v if v.endswith("/v1") else v + "/v1"
        raise ValueError("must start with https:// (plain http only for 127.0.0.1 / localhost)")

    @field_validator("jarvis_host")
    @classmethod
    def _host(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be empty")
        return v

    @field_validator("jarvis_role")
    @classmethod
    def _role(cls, v: str) -> str:
        v = (v or "local").strip().lower()
        if v not in ("local", "cloud"):
            raise ValueError("must be 'local' or 'cloud'")
        return v

    @field_validator("jarvis_cloud_url")
    @classmethod
    def _cloud_url(cls, v: str) -> str:
        v = (v or "").strip().rstrip("/")
        if not v:
            return ""
        scheme, _, rest = v.partition("://")
        host = rest.split("/", 1)[0].rsplit(":", 1)[0].strip("[]").lower()
        if scheme == "https" or (scheme == "http" and host in ("127.0.0.1", "::1", "localhost")):
            return v
        raise ValueError("must start with https:// (plain http only for 127.0.0.1)")

    @model_validator(mode="after")
    def _network_exposure_needs_token(self):
        # Redundant with the required-field check, but states the rule explicitly (spec R0.5.1).
        if self.jarvis_host.lower().strip("[]") not in ("127.0.0.1", "::1", "localhost") and not self.jarvis_token_hash:
            raise ValueError("refusing to bind to a non-loopback host without JARVIS_TOKEN_HASH")
        return self

    @model_validator(mode="after")
    def _link_settings(self):
        if self.jarvis_role == "cloud":
            h = self.jarvis_link_token_hash.strip().lower()
            if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
                raise ValueError("JARVIS_ROLE=cloud needs JARVIS_LINK_TOKEN_HASH (run: python -m "
                                 "backend.scripts.make_link_token on the laptop)")
            self.jarvis_link_token_hash = h
            if self.jarvis_cloud_url:
                raise ValueError("JARVIS_CLOUD_URL is for the laptop; the cloud server must not set it")
        elif self.jarvis_cloud_url and len(self.jarvis_link_token.strip()) < 32:
            raise ValueError("JARVIS_CLOUD_URL needs JARVIS_LINK_TOKEN (run: python -m backend.scripts.make_link_token)")
        return self

    @property
    def is_cloud(self) -> bool:
        return self.jarvis_role == "cloud"

    # ---- the active model provider ----
    @property
    def llm_provider_label(self) -> str:
        return {"groq": "Groq", "freellmapi": "FreeLLMAPI", "local": "Local (Ollama)"}.get(self.jarvis_llm_provider, "Gemini")

    @property
    def llm_api_key(self) -> str:
        return {"groq": self.groq_api_key, "freellmapi": self.freellmapi_api_key, "local": ""}.get(
            self.jarvis_llm_provider, self.gemini_api_key)

    @property
    def llm_model(self) -> str:
        return {"groq": self.groq_model, "freellmapi": self.freellmapi_model, "local": self.local_model}.get(
            self.jarvis_llm_provider, self.gemini_model)

    @property
    def llm_configured(self) -> bool:
        if self.jarvis_llm_provider == "local":  # no key: the model just has to be named
            return bool(self.local_model)
        return bool(self.llm_api_key and self.llm_model)

    @property
    def llm_env_hint(self) -> str:
        if self.jarvis_llm_provider == "local":
            return "LOCAL_MODEL in .env (JARVIS_LLM_PROVIDER=local) and run: ollama pull <that model>"
        p = self.jarvis_llm_provider.upper()
        return f"{p}_API_KEY and {p}_MODEL in .env (JARVIS_LLM_PROVIDER={self.jarvis_llm_provider})"

    @property
    def extra_folders(self) -> list[Path]:
        """JARVIS_EXTRA_FOLDERS that exist (missing ones are skipped), resolved, without the drive root."""
        out = []
        for raw in self.jarvis_extra_folders.split(","):
            p = Path(raw.strip()).expanduser()
            if raw.strip() and p.is_absolute() and p.is_dir() and p.resolve().parent != p.resolve():
                out.append(p.resolve())
        return out

    @property
    def allowed_origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.jarvis_allowed_origins.split(",") if o.strip()]


def load_settings() -> Settings:
    try:
        return Settings()  # type: ignore[call-arg]
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']).upper()}: {err['msg']}" for err in e.errors()
        )
        raise ConfigError(f"Invalid configuration - {problems}. See .env.example.") from None


def load_settings_or_exit() -> Settings:
    try:
        return load_settings()
    except ConfigError as e:
        print(f"\nJARVIS cannot start: {e}\n", file=sys.stderr)
        raise SystemExit(1)


@lru_cache
def get_settings() -> Settings:
    return load_settings_or_exit()
