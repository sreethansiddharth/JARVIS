"""FastAPI app factory. Run from the project root: uvicorn backend.api.main:app --port 5000"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from ..core.config import VERSION, Settings, load_settings_or_exit
from ..core.db import init_db
from ..core.logger import ActivityLogger, Redactor
from .auth import require_auth
from ..core.agent import Agent
from ..core.approvals import ApprovalService
from .ratelimit import RateLimiter
from ..core.llm import GeminiClient
from ..tools.registry import ToolContext, build_default_registry
from .routes import activity, approvals, chat, settings as settings_routes


def create_app(settings: Settings | None = None, llm=None, search_fn=None) -> FastAPI:
    settings = settings or load_settings_or_exit()

    settings.jarvis_workspace.mkdir(parents=True, exist_ok=True)
    init_db(settings.jarvis_db_path)
    redactor = Redactor()
    redactor.add_secret(settings.gemini_api_key)
    redactor.add_secret(settings.jarvis_token_hash)
    logger = ActivityLogger(settings.jarvis_log_dir, settings.jarvis_db_path, redactor)

    if llm is None and settings.gemini_api_key and settings.gemini_model:
        llm = GeminiClient(settings.gemini_api_key, settings.gemini_model)
    ctx = ToolContext(workspace=settings.jarvis_workspace, logger=logger)
    registry = build_default_registry(search_fn)
    approval_service = ApprovalService(
        settings.jarvis_db_path, registry, ctx,
        protected_roots=[settings.jarvis_db_path.parent, settings.jarvis_log_dir],
    )
    approval_service.expire_stale()
    agent = Agent(llm, registry, ctx, settings.jarvis_db_path, approval_service) if llm else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.log("startup", "JARVIS started", version=VERSION, host=settings.jarvis_host,
                   port=settings.jarvis_port, gemini_configured=agent is not None, workspace=str(settings.jarvis_workspace))
        yield
        logger.log("shutdown", "JARVIS stopped")

    app = FastAPI(title="JARVIS", version=VERSION, lifespan=lifespan)
    app.state.settings = settings
    app.state.logger = logger
    app.state.agent = agent
    app.state.approvals = approval_service
    app.state.approval_limiter = RateLimiter(30, 60)
    app.state.started_at = time.monotonic()

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": VERSION, "uptime_seconds": round(time.monotonic() - app.state.started_at, 1)}

    # Everything else under /api requires auth.
    app.include_router(activity.router, prefix="/api", dependencies=[Depends(require_auth)])
    app.include_router(chat.router, prefix="/api", dependencies=[Depends(require_auth)])
    app.include_router(approvals.router, prefix="/api", dependencies=[Depends(require_auth)])
    app.include_router(settings_routes.router, prefix="/api", dependencies=[Depends(require_auth)])
    return app


app = create_app()
