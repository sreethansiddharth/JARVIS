"""FastAPI app factory. Run from the project root: uvicorn backend.api.main:app --port 5000"""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from ..core.agent import Agent
from ..core.conversations import Conversations
from ..core.feedback import Feedback
from ..core.approvals import ApprovalService
from ..core.briefing import Briefing
from ..core import checkins as checkins_mod, spoken_approval
from ..brain.service import Brain
from ..study.service import StudyService, make_tools as study_tools
from ..study.store import StudyStore
from ..reminders import service as reminders_service
from ..tools import whatsapp_read
from ..brain.store import BrainStore
from ..core.config import PROJECT_ROOT, VERSION, Settings, load_settings_or_exit
from ..core.db import connect, init_db
from ..core.events import EventHub
from ..core.llm import make_check_llms, make_llm
from ..core.project_builder import ProjectBuilder
from ..core.project_runtime import Runtime
from ..core.projects import ProjectStore
from ..core.logger import ActivityLogger, Redactor
from ..claude_code import service as claude_service
from ..claude_code.store import ClaudeStore
from ..crew import service as crew_service
from ..gmail import service as gmail_service
from ..crew.store import CrewStore
from ..factory import chat_tools as factory_chat_tools
from ..factory.service import FactoryService
from ..factory.store import FactoryStore
from ..memory.store import MemoryStore
from ..voice.stt import make_transcriber
from ..voice.greet import speak_on_pc, time_greeting
from ..voice.wakeword import WakeWordService
from ..tools.registry import ToolContext, build_default_registry
from .auth import require_auth, token_matches
from .ratelimit import RateLimiter
from .security import LoginGuard, client_ip, is_loopback, security_headers, ws_origin_allowed
from .routes import activity, approvals, chat, radar as radar_routes, brain as brain_routes, checkins as checkins_routes, mcp_gateway, study as study_routes, reminders as reminders_routes, claude_code as claude_routes, crew as crew_routes, gmail as gmail_routes, factory as factory_routes, memories, projects, settings as settings_routes, voice, whatsapp as wa_routes

DEFAULT_DIST = PROJECT_ROOT / "frontend" / "dist"


def _open_dashboard(url: str) -> None:
    import webbrowser

    webbrowser.open(url)
WS_AUTH_TIMEOUT_SECONDS = 5


def create_app(settings: Settings | None = None, llm=None, search_fn=None, frontend_dist: Path | None = None,
               guard: LoginGuard | None = None, transcriber=None, wake_factory=None,
               project_llms: dict | None = None, check_runner=None, screenshot_fn=None, whatsapp=None,
               env_path: Path | None = None, factory_llm=None, factory_inline: bool = False, claude_run_fn=None,
               claude_open_editor=None, gmail=None, brain_scheduler: bool | None = None, pc_speak=None,
               open_browser=None, claude_open_vscode=None, study_llm=None, injection_guard=None, tts=None, radar_opts: dict | None = None, answer_check=None) -> FastAPI:
    if settings is None:  # loaded from .env, so a changed access token is saved back there
        settings = load_settings_or_exit()
        env_path = env_path or PROJECT_ROOT / ".env"

    settings.jarvis_workspace.mkdir(parents=True, exist_ok=True)
    local_ws = {"n": 0}  # dashboards connected from this PC itself (not the phone)
    init_db(settings.jarvis_db_path)
    redactor = Redactor()
    redactor.add_secret(settings.gemini_api_key)
    redactor.add_secret(settings.groq_api_key)
    redactor.add_secret(settings.freellmapi_api_key)
    redactor.add_secret(settings.jarvis_token_hash)
    logger = ActivityLogger(settings.jarvis_log_dir, settings.jarvis_db_path, redactor)
    hub = EventHub()
    logger.add_listener(lambda entry: hub.publish({"type": "activity", "entry": entry}))

    if llm is None:
        llm = make_llm(settings, logger=logger)
    memory = MemoryStore(settings.jarvis_db_path, logger)
    if transcriber is None:
        transcriber = make_transcriber(settings)
    wake = None
    if settings.jarvis_wake_word:  # optional and OFF by default; a detection only tells the dashboard to start listening
        def on_wake() -> None:
            # A dashboard open on THIS PC opens voice chat and greets you itself. Otherwise the PC greets you through
            # its speakers and opens the dashboard. Either way nothing is approved or run.
            if local_ws["n"] == 0:
                (pc_speak or speak_on_pc)(f"{time_greeting(settings.jarvis_user_name)} Opening your dashboard.")
                try:
                    (open_browser or _open_dashboard)(f"http://127.0.0.1:{settings.jarvis_port}/")
                except Exception:  # noqa: BLE001
                    pass
            hub.publish({"type": "wake"})

        wake = (wake_factory or WakeWordService)(on_wake=on_wake, logger=logger, threshold=settings.jarvis_wake_threshold)
    ctx = ToolContext(workspace=settings.jarvis_workspace, logger=logger, memory=memory,
                      extra_roots=tuple(settings.extra_folders),
                      pc_actions_file=settings.jarvis_db_path.parent / "pc_actions.json",
                      blocked_roots=(PROJECT_ROOT, settings.jarvis_db_path, settings.jarvis_log_dir,
                                     settings.jarvis_db_path.parent / "whatsapp",
                                     settings.jarvis_db_path.parent / "projects",
                                     settings.jarvis_db_path.parent / "factory",
                                     settings.jarvis_workspace / ".jarvis-brain"))  # the brain's own notes
    link = laptop_queue = cloud_link = None
    if settings.is_cloud:
        # v1.5: tools that need the laptop's disk run there. The cloud never drives a browser or watches a microphone,
        # but it offers send_whatsapp when sending is on (the laptop does the sending).
        from ..link.cloud import LaptopLink, LaptopQueue
        from ..link.remote import RemoteRegistry

        redactor.add_secret(settings.jarvis_link_token_hash)
        link = LaptopLink(settings.jarvis_link_token_hash, logger, hub)
        registry = RemoteRegistry(link)
        for t in build_default_registry(search_fn, settings.jarvis_phone_country_code,
                                        object() if settings.jarvis_whatsapp_send else None).all():
            registry.register(t)
        whatsapp, wake = None, None
    else:
        if whatsapp is None and settings.jarvis_whatsapp_send:
            from ..tools.whatsapp_web import WhatsAppService
            whatsapp = WhatsAppService(settings.jarvis_db_path.parent / "whatsapp", settings.jarvis_whatsapp_daily_cap,
                                       logger=logger)
        registry = build_default_registry(search_fn, settings.jarvis_phone_country_code, whatsapp, pc_actions=True)
    project_store = ProjectStore(settings.jarvis_db_path)
    approval_service = ApprovalService(
        settings.jarvis_db_path, registry, ctx,
        protected_roots=[settings.jarvis_db_path.parent, settings.jarvis_log_dir],
        projects=project_store, auto_daily_cap=settings.jarvis_auto_approve_daily_cap,
    )
    approval_service.expire_stale()
    if link is not None:
        laptop_queue = LaptopQueue(settings.jarvis_db_path, logger)
        approval_service.laptop_queue = laptop_queue
        link.on_connect.append(lambda: laptop_queue.flush(approval_service))
    elif settings.jarvis_cloud_url:
        from ..link.laptop import LinkClient

        redactor.add_secret(settings.jarvis_link_token)
        cloud_link = LinkClient(settings.jarvis_cloud_url, settings.jarvis_link_token, registry, ctx,
                                approval_service, logger)

    # Project Builder: one model client per role (planner / builder / integration), so a stronger model can be routed
    # to planning and integration. Roles without their own model fall back to the main one.
    if project_llms is None and settings.llm_configured:
        def _role(model: str):
            return make_llm(settings, model or None)
        project_llms = {"planner": _role(settings.jarvis_model_planner), "builder": _role(settings.jarvis_model_builder),
                        "integration": _role(settings.jarvis_model_integration)}
    builder = None
    if project_llms and not settings.is_cloud:  # the Project Builder works directly on the disk: laptop only
        project_llms = {"planner": project_llms.get("planner") or project_llms["builder"],
                        "builder": project_llms["builder"],
                        "integration": project_llms.get("integration") or project_llms["builder"]}
        builder = ProjectBuilder(Runtime(
            store=project_store, approvals=approval_service, ctx=ctx, logger=logger, settings=settings, llms=project_llms,
            data_dir=settings.jarvis_db_path.parent / "projects", check_runner=check_runner, screenshot_fn=screenshot_fn))
        builder.recover()

    # v1.6 Agent Factory: its own tables and model client; saves its agents propose go through the approval gate.
    if factory_llm is None and settings.llm_configured:
        factory_llm = make_llm(settings, settings.jarvis_model_factory or None) if settings.jarvis_model_factory else llm
    factory = FactoryService(FactoryStore(settings.jarvis_db_path), settings, logger, llm=factory_llm,
                             approvals=approval_service, workspace=settings.jarvis_workspace,
                             workers=settings.jarvis_factory_workers, inline=factory_inline)
    if factory_llm is not None:  # without a model there is nothing a factory agent could run
        for t in factory_chat_tools.make_tools(factory):
            registry.register(t)
        if link is not None:  # the factory's data lives on this server, not on the laptop
            registry.cloud_tools |= factory_chat_tools.TOOL_NAMES
    factory.recover()

    # v1.7 Task Crew: several tasks at once, one agent each, same tools and approval gate as chat.
    crew = crew_service.Crew(CrewStore(settings.jarvis_db_path), llm, registry, ctx, approval_service, logger, hub,
                             settings.jarvis_db_path, parallel=settings.jarvis_crew_parallel)
    if llm is not None:
        for t in crew_service.make_tools(crew):
            registry.register(t)
        if link is not None:  # the crew runs on this server; its agents' file tools still go to the laptop
            registry.cloud_tools |= {*crew_service.TOOL_NAMES, crew_service.INTERNAL_START}
    crew.recover()

    # v1.8 Claude Code projects: JARVIS opens the folder in VS Code and runs Claude Code there (laptop only); its
    # questions and commands come back to the dashboard.
    claude = None
    if not settings.is_cloud:
        claude = claude_service.ClaudeCodeService(ClaudeStore(settings.jarvis_db_path), ctx, approval_service, logger,
                                                  hub, run_fn=claude_run_fn, open_editor=claude_open_editor,
                                                  open_claude=claude_open_vscode,
                                                  model=settings.jarvis_claude_model,
                                                  max_turns=settings.jarvis_claude_max_turns)
        for t in claude_service.make_tools(claude):
            registry.register(t)  # VS Code mode works without the SDK; background mode reports it is missing
        claude.recover()

    # v1.9 Gmail, read-only: laptop only, sign-in kept in Windows Credential Manager, only masked snippets reach the model.
    if gmail is None and settings.jarvis_gmail and not settings.is_cloud and gmail_service.keyring_available():
        gmail = gmail_service.GmailService(logger, redactor)
    if gmail is not None and not settings.is_cloud:
        for t in gmail_service.make_tools(gmail):
            registry.register(t)
    else:
        gmail = None

    llm_status: dict = {"reachable": None, "last_check": None}

    def record_llm(ok: bool) -> None:
        llm_status["reachable"] = ok
        llm_status["last_check"] = datetime.now(timezone.utc).isoformat()

    agent = (Agent(llm, registry, ctx, settings.jarvis_db_path, approval_service, status_cb=record_llm)
             if llm else None)
    conversations = Conversations(settings.jarvis_db_path)  # v1.15 multiple chats
    feedback = Feedback(settings.jarvis_db_path, logger)  # v1.18 thumbs up/down
    # v1.18 Prompt Guard 2 on untrusted tool output: the real server only (tests pass their own), needs a Groq key
    if (injection_guard is None and env_path is not None and settings.jarvis_injection_guard
            and settings.groq_api_key):
        from ..security.injection_guard import InjectionGuard

        injection_guard = InjectionGuard(settings.groq_api_key, logger)
    if tts is None and env_path is not None and settings.groq_api_key:  # v1.18 natural voice (falls back to the browser)
        from ..voice.tts import OrpheusTTS

        tts = OrpheusTTS(settings.groq_api_key, logger)

    # v1.19 AI Radar: daily AI papers/news/patents -> gists -> (two approvals) Claude Code upgrades on a git branch
    radar = None
    if not settings.is_cloud:
        from ..radar import service as radar_service

        opts = dict(radar_opts or {})
        claude_run = opts.pop("claude_run", None)
        if claude_run is None and claude is not None and claude.available and radar_opts is None:
            claude_run = claude.run_fn
        local_brain = settings.jarvis_llm_provider == "local"  # one slow model: no automatic scans, small batches
        for k, v in (("auto", not local_brain), ("per_scan", 4 if local_brain else 10), ("batch", 2 if local_brain else 10)):
            opts.setdefault(k, v)
        radar = radar_service.Radar(settings.jarvis_db_path, llm, logger, approval_service,
                                    repo=opts.pop("repo", PROJECT_ROOT), data_dir=settings.jarvis_db_path.parent,
                                    hub=hub, search_fn=search_fn, guard=injection_guard, claude_run=claude_run,
                                    model=settings.jarvis_claude_model, **opts)
        for t in radar_service.make_tools(radar):
            registry.register(t)
        approval_service.decision_hooks.append(radar.on_decision)
    if agent is not None:
        agent.conversations = conversations
        if settings.jarvis_llm_provider == "groq":  # v1.19: stay under Groq's tokens-per-minute cap
            agent.prompt_budget = settings.jarvis_prompt_budget_chars
        elif settings.jarvis_llm_provider == "local":  # v1.22: stay inside the local model's working memory
            agent.prompt_budget = int((settings.local_num_ctx - settings.local_num_predict) * 3 * 0.9)
            agent.split_prompt = True  # keep the start of the prompt identical, so Ollama can reuse its cache
            agent.compact_prompt = True
        # v1.20 think -> verify -> finalize (the real server builds it from .env; tests pass their own)
        # on a CPU, two more passes of the SAME small model cost minutes for little gain: local checks only when forced
        local_skips = settings.jarvis_llm_provider == "local" and settings.jarvis_answer_check != "always"
        if answer_check is None and env_path is not None and settings.jarvis_answer_check != "off" and not local_skips:
            from ..core.answer_check import AnswerCheck

            verifier, finalizer, names = make_check_llms(settings, logger)
            answer_check = AnswerCheck(verifier, finalizer, logger, settings.jarvis_answer_check, names=names)
        agent.answer_check = answer_check
        agent.feedback = feedback
        agent.injection_guard = injection_guard

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        hub.bind(asyncio.get_running_loop())
        if link is not None:
            link.bind(asyncio.get_running_loop())
        if cloud_link is not None:
            cloud_link.start()
        if wake:
            wake.start()
        if brain is not None and (brain_scheduler if brain_scheduler is not None else env_path is not None):
            brain.start_scheduler()
        if settings.jarvis_llm_provider == "local" and env_path is not None and hasattr(llm, "warm_up"):
            def _warm() -> None:  # load the model, then have it read JARVIS's fixed instructions
                llm.warm_up()
                if agent is not None:
                    agent.warm_up()

            threading.Thread(target=_warm, daemon=True, name="local-model-warmup").start()
        if radar is not None and env_path is not None:
            radar.start_scheduler()
        if env_path is not None:  # the real server (tests call reminders.tick() themselves)
            reminders.start()
        logger.log("startup", "JARVIS started", version=VERSION, host=settings.jarvis_host,
                   port=settings.jarvis_port, llm_provider=settings.jarvis_llm_provider, llm_configured=agent is not None,
                   workspace=str(settings.jarvis_workspace))
        if not is_loopback(settings.jarvis_host):
            logger.log("network_exposure_warning", f"Configured to listen on {settings.jarvis_host}: reachable from "
                       "other devices. Prefer JARVIS_HOST=127.0.0.1 with `tailscale serve`.", host=settings.jarvis_host)
        yield
        if cloud_link is not None:
            await cloud_link.stop()
        if wake:
            wake.stop()
        factory.shutdown()
        if brain is not None:
            brain.stop_scheduler()
        if radar is not None:
            radar.stop_scheduler()
        reminders.stop()
        logger.log("shutdown", "JARVIS stopped")

    app = FastAPI(title="JARVIS", version=VERSION, lifespan=lifespan)
    app.state.settings = settings
    app.state.env_path = env_path  # None: the access token cannot be changed from the dashboard
    app.state.logger = logger
    app.state.agent = agent
    app.state.conversations = conversations
    app.state.feedback = feedback
    app.state.injection_guard = injection_guard
    app.state.tts = tts
    app.state.approvals = approval_service
    app.state.project_store = project_store
    app.state.builder = builder
    app.state.factory = factory
    app.state.crew = crew
    app.state.claude = claude
    app.state.gmail = gmail
    # v1.13 WhatsApp reading (laptop only, through the same linked WhatsApp Web session) and reminders.
    if whatsapp is not None and not settings.is_cloud:
        for t in whatsapp_read.make_tools(whatsapp):
            registry.register(t)

    def reminder_due(r: dict) -> None:
        text = f"**Reminder:** {r['text']}"
        try:
            with connect(settings.jarvis_db_path) as conn:
                conn.execute("INSERT INTO chat_messages (created_at, role, content) VALUES (?,?,?)",
                             (datetime.now(timezone.utc).isoformat(), "assistant", text))
        except Exception:  # noqa: BLE001
            pass
        hub.publish({"type": "chat", "role": "assistant", "id": uuid.uuid4().hex, "content": text, "origin": "reminder"})
        if local_ws["n"] == 0 and not settings.is_cloud:  # nobody is looking at a dashboard here: say it out loud
            (pc_speak or speak_on_pc)(f"{settings.jarvis_user_name.capitalize()}, a reminder: {r['text']}")

    # v1.16 Study Retrieval: ToC-based document Q&A (laptop only; ingest/delete are approval cards).
    study = None
    if not settings.is_cloud:
        study = StudyService(StudyStore(settings.jarvis_db_path), study_llm if study_llm is not None else llm, logger, ctx,
                             settings.jarvis_db_path.parent / "study" / "uploads")
        for t in study_tools(study):
            registry.register(t)

    # v1.14: approvals by voice/text (code, not the AI), "what's waiting?", and check-ins.
    spoken_approvals = spoken_approval.SpokenApprovals(approval_service, logger)
    for t in spoken_approval.make_tools(approval_service):
        registry.register(t)
    checkins = checkins_mod.Checkins(settings.jarvis_db_path, logger)
    for t in checkins_mod.make_tools(checkins):
        registry.register(t)

    reminders = reminders_service.Reminders(settings.jarvis_db_path, logger, hub, on_due=reminder_due)
    for t in reminders_service.make_tools(reminders):
        registry.register(t)

    # v1.11 brain: observe -> propose (never acts), laptop only.
    brain = None
    if not settings.is_cloud:
        brain = Brain(BrainStore(settings.jarvis_db_path), llm, registry, ctx, approval_service, logger, hub,
                      data_dir=settings.jarvis_db_path.parent / "brain", workspace=settings.jarvis_workspace,
                      max_iterations=settings.jarvis_brain_max_iterations,
                      max_tool_calls=settings.jarvis_brain_max_tool_calls,
                      timeout=settings.jarvis_brain_timeout_seconds, daily_calls=settings.jarvis_brain_daily_calls,
                      daily_tokens=settings.jarvis_brain_daily_tokens)
        brain.recover()
    app.state.brain = brain
    app.state.radar = radar
    app.state.reminders = reminders
    app.state.study = study
    app.state.spoken_approvals = spoken_approvals
    app.state.checkins = checkins
    app.state.briefing = Briefing(settings.jarvis_user_name, approval_service, claude, crew, gmail, logger,
                                  reminders=reminders)
    app.state.factory_limiter = RateLimiter(120, 60)
    app.state.hub = hub
    app.state.transcriber = transcriber
    app.state.wake = wake
    app.state.whatsapp = whatsapp
    app.state.voice_limiter = RateLimiter(20, 60)
    app.state.memory = memory
    app.state.guard = guard or LoginGuard()
    app.state.llm_status = llm_status
    app.state.approval_limiter = RateLimiter(30, 60)
    app.state.started_at = time.monotonic()
    app.state.link = link  # cloud: the laptop connection (None elsewhere)
    app.state.laptop_queue = laptop_queue
    app.state.cloud_link = cloud_link  # laptop: the connection to the cloud (None when not linked)

    # CORS: the dashboard is same-origin, so by default NO cross-origin caller is allowed. Extra origins
    # (e.g. your Tailscale https name) come from JARVIS_ALLOWED_ORIGINS. Added before the headers middleware
    # below so that one wraps it.
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"], allow_headers=["Authorization", "Content-Type"], max_age=600,
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in security_headers(request.headers.get("host"), request.headers.get("x-forwarded-proto"),
                                     request.url.path).items():
            response.headers.setdefault(k, v)
        return response

    def uptime() -> float:
        return round(time.monotonic() - app.state.started_at, 1)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": VERSION, "uptime_seconds": uptime()}

    @app.get("/api/status", dependencies=[Depends(require_auth)])
    def status():
        out = {
            "status": "ok", "version": VERSION, "uptime_seconds": uptime(), "role": settings.jarvis_role,
            "pending_approvals": len(approval_service.list("pending")),
            "gemini": {"configured": agent is not None, "provider": settings.llm_provider_label, **llm_status},
        }
        if link is not None:
            queued = laptop_queue.queued()
            out["laptop"] = {**link.status(), "queued": len(queued), "queued_jobs": [q["summary"] for q in queued[:10]]}
        if cloud_link is not None:
            out["cloud_link"] = cloud_link.status()
        return out

    @app.get("/api/safety/trifecta", dependencies=[Depends(require_auth)])
    def trifecta_audit():
        from ..security import trifecta

        return {"tools": trifecta.audit(t.name for t in registry.all() if not t.internal)}

    net_last: dict = {}

    @app.get("/api/system", dependencies=[Depends(require_auth)])
    def system_stats():
        """v1.19 dashboard tiles: this PC's CPU, memory, GPU and network, plus the model and the agents."""
        import time as _time

        out: dict = {"cpu": None, "memory": None, "gpu": None, "network": None,
                     "model": settings.llm_model or None,
                     "provider": settings.llm_provider_label}
        try:
            import psutil

            out["cpu"] = psutil.cpu_percent(interval=None)
            out["memory"] = psutil.virtual_memory().percent
            io, now = psutil.net_io_counters(), _time.monotonic()
            if net_last:
                dt = max(now - net_last["t"], 0.001)
                out["network"] = round(((io.bytes_recv + io.bytes_sent) - net_last["b"]) / dt / 1024, 1)  # KB/s
            net_last.update(t=now, b=io.bytes_recv + io.bytes_sent)
        except Exception:  # noqa: BLE001 - psutil missing or blocked: the tiles show "-"
            pass
        out["gpu"] = "none"  # no CUDA GPU on this PC; JARVIS runs on hosted models
        brain_s = app.state.brain.status() if app.state.brain is not None else None
        out["agents"] = [
            {"name": "Brain", "state": "n/a" if not brain_s else "stopped (kill switch)" if brain_s["killed"] else
             "running" if brain_s["running"] else "on" if brain_s.get("enabled") else "off"},
            {"name": "AI Radar", "state": ("scanning" if radar.status()["scanning"] else "standby") if radar else "n/a",
             "detail": radar.meta("last_scan") or None if radar else None},
            {"name": "Claude Code", "state": "ready" if claude is not None and claude.available else "not installed"},
            {"name": "Wake word", "state": "listening" if wake and wake.status().get("running") else "off"},
        ]
        return out

    @app.get("/api/briefing", dependencies=[Depends(require_auth)])
    def briefing():
        return app.state.briefing.build()

    app.include_router(mcp_gateway.router, prefix="/api")  # v1.17: its own key + loopback check, not the dashboard token

    # Everything else under /api requires auth.
    for r in (activity.router, chat.router, approvals.router, settings_routes.router, memories.router, voice.router, projects.router,
              wa_routes.router, factory_routes.router, crew_routes.router,
              claude_routes.router, gmail_routes.router, brain_routes.router,
              reminders_routes.router, checkins_routes.router, study_routes.router, radar_routes.router):
        app.include_router(r, prefix="/api", dependencies=[Depends(require_auth)])

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        """Live events. Auth is the first message ({"type":"auth","token":...}) so the token never appears in a URL."""
        await ws.accept()
        ip = client_ip(ws.client.host if ws.client else None, ws.headers.get("x-forwarded-for"))
        if not ws_origin_allowed(ws.headers.get("origin"), ws.headers.get("host"), ws.headers.get("x-forwarded-host"),
                                 settings.allowed_origins):
            logger.log("ws_origin_rejected", "WebSocket from an unexpected origin refused", ip=ip,
                       origin=ws.headers.get("origin"), host=ws.headers.get("host"))
            await ws.close(code=4403)
            return
        wait = app.state.guard.retry_after(ip)
        if wait:
            logger.log("auth_blocked", "WebSocket from locked-out address refused", ip=ip, path="/ws", retry_after=wait)
            await ws.close(code=4429)
            return
        ok = False
        try:
            first = await asyncio.wait_for(ws.receive_json(), timeout=WS_AUTH_TIMEOUT_SECONDS)
            ok = (isinstance(first, dict) and first.get("type") == "auth" and isinstance(first.get("token"), str)
                  and token_matches(first["token"], settings.jarvis_token_hash))
        except Exception:  # noqa: BLE001 - timeout, bad JSON, disconnect: all mean "not authenticated"
            ok = False
        if not ok:
            count, locked = app.state.guard.record_failure(ip)
            logger.log("auth_failed", "Rejected WebSocket connection", ip=ip, path="/ws", failures_in_window=count)
            if locked:
                logger.log("auth_lockout", "Too many failed attempts; address locked out", ip=ip,
                           block_seconds=app.state.guard.block)
            try:
                await ws.close(code=4401)
            except Exception:  # noqa: BLE001
                pass
            return
        app.state.guard.record_success(ip)
        queue = hub.subscribe()
        local = is_loopback(ip)
        if local:
            local_ws["n"] += 1

        async def pump():
            while True:
                await ws.send_json(await queue.get())

        pump_task = asyncio.create_task(pump())
        try:
            await ws.send_json({"type": "ready"})
            while True:
                await ws.receive_text()  # clients send nothing after auth; this detects disconnects
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            pump_task.cancel()
            hub.unsubscribe(queue)
            if local:
                local_ws["n"] -= 1

    if link is not None:
        @app.websocket("/ws/laptop")
        async def laptop_endpoint(ws: WebSocket):
            """The laptop link (v1.5). The first frame must be {"type":"hello","token":<link secret>}."""
            ip = client_ip(ws.client.host if ws.client else None, ws.headers.get("x-forwarded-for"))
            await link.serve(ws, ip, app.state.guard)

    _mount_frontend(app, frontend_dist if frontend_dist is not None else DEFAULT_DIST)
    return app


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    """Serve the built React app (with SPA fallback). Registered last so /api and /ws always win."""
    index = dist / "index.html"
    if not index.is_file():
        return
    root = dist.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    def frontend(full_path: str):
        if full_path == "api" or full_path.startswith("api/") or full_path == "ws" or full_path.startswith("ws/"):
            raise HTTPException(404, "Not found.")
        target = (root / full_path).resolve() if full_path else index
        if full_path and target.is_file() and root in target.parents:
            headers = ({"Cache-Control": "no-cache"} if full_path in ("sw.js", "manifest.json")
                       else {"Cache-Control": "public, max-age=31536000, immutable"} if full_path.startswith("assets/")
                       else {})
            return FileResponse(target, headers=headers)
        if full_path and "." in full_path.rsplit("/", 1)[-1]:
            raise HTTPException(404, "Not found.")  # a missing asset must not be answered with index.html
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()
