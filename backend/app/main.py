import logging
from contextlib import asynccontextmanager

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api import eval as eval_api
from app.api import webhooks
from app.config import Settings, get_settings
from app.db import init_db, session_scope, verify_schema
from app.safety.pii import install_log_filter

settings = get_settings()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
install_log_filter()
log = logging.getLogger("app")


def poll_active(cfg: Settings) -> bool:
    """Host polling runs only when switched on AND a key is configured (D1(e), R-00 F5)."""
    return bool(cfg.poll_enabled and cfg.tms_api_key)


def _make_poll_job(cfg: Settings):
    client = None

    def poll_job() -> None:
        nonlocal client
        try:
            from app.ingest.poller import poll_once
            from app.tms.client import TmsClient

            if client is None:
                client = TmsClient(cfg.tms_api_key)
            with session_scope() as s:
                stats = poll_once(s, client)
            log.info("poll: %s", stats)
        except Exception as e:  # noqa: BLE001
            # Type name only: exception text can carry URLs, bodies or bound values.
            log.warning("poll job failed: %s", type(e).__name__)

    return poll_job


def register_jobs(scheduler: BackgroundScheduler, cfg: Settings) -> None:
    if poll_active(cfg):
        scheduler.add_job(
            _make_poll_job(cfg), "interval", seconds=cfg.poll_interval_s, id="poll", max_instances=1, coalesce=True,
            replace_existing=True,
        )


def create_app(cfg: Settings | None = None) -> FastAPI:
    cfg = cfg or settings
    scheduler = BackgroundScheduler(timezone=cfg.timezone)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db()
        install_log_filter()  # uvicorn may have (re)configured its handlers by now
        verify_schema()  # a model change without a DB reset fails startup here (docs/DEPLOY.md section 6)
        # A broken app.agent.orchestrator raises here instead of silently falling back (C1).
        log.info("orchestrator: %s", eval_api.orchestrator_kind())
        register_jobs(scheduler, cfg)
        if scheduler.get_jobs():
            scheduler.start()
        yield
        if scheduler.running:
            scheduler.shutdown(wait=False)

    app = FastAPI(title="Dellivery NDR Rescue", version="0.1.0", lifespan=lifespan)
    app.state.settings = cfg
    app.state.scheduler = scheduler
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in cfg.cors_origins.split(",")],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Always mounted; a router dependency answers 404 unless ENABLE_EVAL_HOOKS (C4.2).
    app.include_router(eval_api.router)
    if cfg.webhook_secret:
        # Mounted only with a secret configured (R-00 F16); verification itself lands in B-08.
        app.include_router(webhooks.router)

    @app.get("/health")
    def health(request: Request):
        c: Settings = request.app.state.settings
        return {"ok": True, "eval_hooks": c.enable_eval_hooks, "llm": c.llm_provider, "poll": poll_active(c),
                "orchestrator": eval_api.orchestrator_kind()}

    return app


app = create_app()
