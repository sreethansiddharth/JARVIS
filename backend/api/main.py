"""FastAPI app factory. Run from the project root: uvicorn backend.api.main:app --port 5000"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from ..core.config import VERSION, Settings, load_settings_or_exit
from ..core.db import init_db
from ..core.logger import ActivityLogger, Redactor
from .auth import require_auth
from .routes import activity


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings_or_exit()

    settings.jarvis_workspace.mkdir(parents=True, exist_ok=True)
    init_db(settings.jarvis_db_path)
    redactor = Redactor()
    redactor.add_secret(settings.gemini_api_key)
    redactor.add_secret(settings.jarvis_token_hash)
    logger = ActivityLogger(settings.jarvis_log_dir, settings.jarvis_db_path, redactor)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.log("startup", "JARVIS started", version=VERSION, host=settings.jarvis_host,
                   port=settings.jarvis_port, workspace=str(settings.jarvis_workspace))
        yield
        logger.log("shutdown", "JARVIS stopped")

    app = FastAPI(title="JARVIS", version=VERSION, lifespan=lifespan)
    app.state.settings = settings
    app.state.logger = logger
    app.state.started_at = time.monotonic()

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": VERSION, "uptime_seconds": round(time.monotonic() - app.state.started_at, 1)}

    # Everything else under /api requires auth.
    app.include_router(activity.router, prefix="/api", dependencies=[Depends(require_auth)])
    return app


app = create_app()
