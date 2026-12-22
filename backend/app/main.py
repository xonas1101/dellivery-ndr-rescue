import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api import console
from app.api import eval as eval_api
from app.api import webhooks
from app.config import Settings, get_settings
from app.db import init_db, session_scope, verify_schema
from app.errlog import describe, new_error_id
from app.models import utcnow
from app.safety.pii import install_log_filter

settings = get_settings()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
install_log_filter()
log = logging.getLogger("app")


def poll_active(cfg: Settings) -> bool:
    """Host polling runs only when switched on AND a key is configured (D1(e), R-00 F5)."""
    return bool(cfg.poll_enabled and cfg.tms_api_key)


def autostart_active(cfg: Settings) -> bool:
    """Auto-start (B-16, C2.7) runs only when switched on, with our key, and with an ingest
    source for our tenant: polling, or the webhook (mounted with WEBHOOK_SECRET)."""
    return bool(cfg.autostart_enabled and cfg.tms_api_key and (poll_active(cfg) or cfg.webhook_secret))


def retry_active(cfg: Settings) -> bool:
    """The write-back retry job runs whenever something can create ops: the eval hooks, polling
    or auto-started conversations."""
    return bool(cfg.enable_eval_hooks or poll_active(cfg) or autostart_active(cfg))


def tick_active(cfg: Settings) -> bool:
    """The reminder / no-reply pass (C-07) runs whenever the scheduler runs, i.e. whenever
    conversations can exist: the same switches as the retry job (eval hooks, polling, auto-start).
    Not gated on POLL_ENABLED alone: eval and web conversations both need it."""
    return retry_active(cfg)


def make_autostarter(cfg: Settings, since: datetime):
    """The AutoStarter for our tenant, on the key's shared client and limiter (C2.2, C2.3)."""
    from app.ingest.autostart import AutoStarter
    from app.tms.client import get_client

    return AutoStarter(
        client=get_client(cfg.tms_api_key), since=since, max_age_min=cfg.autostart_max_age_min,
        optional_headroom=cfg.tms_optional_headroom, read_deadline_s=cfg.tms_read_deadline_s,
        lock_timeout_s=cfg.write_deadline_s + 5.0, batch=cfg.autostart_batch,
    )


def _make_poll_job(cfg: Settings, clock=time.monotonic, started_at: datetime | None = None):
    from app.ingest.poller import PollState

    state = PollState()
    since = started_at or utcnow()

    def poll_job() -> None:
        try:
            from app.ingest.poller import poll_once
            from app.tms.client import get_client

            # Once caught up, a cycle runs at most every POLL_IDLE_INTERVAL_S (B-05).
            if state.caught_up and clock() - state.last_run < cfg.poll_idle_interval_s:
                return
            state.last_run = clock()
            client = get_client(cfg.tms_api_key)  # shares the key's limiter with every other caller
            kwargs = {}
            if autostart_active(cfg):
                # Fresh NDRs are greeted within the cycle that ingests them (B-16).
                kwargs["on_new"] = make_autostarter(cfg, since).on_new
            with session_scope() as s:
                stats = poll_once(s, client, state=state, max_pages=cfg.poll_max_pages, headroom=cfg.tms_optional_headroom,
                                  **kwargs)
            log.info("poll: %s", stats)
        except Exception as e:  # noqa: BLE001
            # Type name and frames only: exception text can carry URLs, bodies or bound values.
            log.warning("poll job failed: %s", describe(e))

    return poll_job


def _make_retry_job(cfg: Settings):
    def retry_job() -> None:
        try:
            from app.writeback.outbox import retry_failed

            with session_scope() as s:
                stats = retry_failed(s)
            if stats.get("selected") or stats.get("reconciled") or stats.get("errors"):
                log.info("retry: %s", stats)
        except Exception as e:  # noqa: BLE001
            log.error("retry job failed: %s", describe(e))

    return retry_job


def _make_autostart_job(cfg: Settings, started_at: datetime):
    def autostart_job() -> None:
        try:
            with session_scope() as s:
                stats = make_autostarter(cfg, started_at).sweep(s)
            if stats.get("attempted") or stats.get("errors"):
                log.info("autostart: %s", stats)
        except Exception as e:  # noqa: BLE001
            log.error("autostart job failed: %s", describe(e))

    return autostart_job


def _make_tick_job(cfg: Settings):
    def tick_job() -> None:
        try:
            from app.agent import orchestrator

            with session_scope() as s:
                changed = orchestrator.tick(s)  # commits per conversation, catches its own per-conversation errors
            if changed:
                log.info("tick: changed=%s", changed)
        except Exception as e:  # noqa: BLE001
            log.error("tick job failed error_id=%s %s", new_error_id(), describe(e))

    return tick_job


def register_jobs(scheduler: BackgroundScheduler, cfg: Settings, started_at: datetime | None = None) -> None:
    started_at = started_at or utcnow()  # auto-start skips NDRs attempted before this (B-16)
    if poll_active(cfg):
        scheduler.add_job(
            _make_poll_job(cfg, started_at=started_at), "interval", seconds=cfg.poll_interval_s, id="poll", max_instances=1, coalesce=True,
            replace_existing=True,
        )
    if autostart_active(cfg):
        scheduler.add_job(
            _make_autostart_job(cfg, started_at), "interval", seconds=cfg.autostart_interval_s, id="autostart",
            max_instances=1, coalesce=True, replace_existing=True,
        )
    if retry_active(cfg):
        scheduler.add_job(
            _make_retry_job(cfg), "interval", seconds=cfg.retry_interval_s, id="retry", max_instances=1, coalesce=True,
            replace_existing=True,
        )
    if tick_active(cfg):
        scheduler.add_job(
            _make_tick_job(cfg), "interval", seconds=cfg.tick_interval_s, id="tick", max_instances=1, coalesce=True,
            replace_existing=True,
        )


def check_orchestrator(cfg: Settings) -> str:
    """C1: with the eval hooks on, the real orchestrator must import (there is no fallback):
    startup fails otherwise. With them off a missing module is reported, a broken one still fails."""
    if cfg.enable_eval_hooks:
        eval_api.load_orchestrator()
        return "real"
    return eval_api.orchestrator_kind()


def create_app(cfg: Settings | None = None) -> FastAPI:
    cfg = cfg or settings
    scheduler = BackgroundScheduler(timezone=cfg.timezone)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db()
        install_log_filter()  # uvicorn may have (re)configured its handlers by now
        verify_schema()  # a model change without a DB reset fails startup here (docs/DEPLOY.md section 6)
        # Hooks on and no (or a broken) app.agent.orchestrator: startup fails here (C1).
        log.info("orchestrator: %s", check_orchestrator(cfg))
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
    # Console API and stream (C6, C7). Every route reads the user from request.state through
    # app.api.auth.console_user, which is 401 until B-08's deny-by-default middleware sets it.
    app.include_router(console.router)
    if cfg.webhook_secret:
        # Mounted only with a secret configured (R-00 F16); verification itself lands in B-08.
        app.include_router(webhooks.router)

    @app.get("/health")
    def health(request: Request):
        c: Settings = request.app.state.settings
        return {"ok": True, "eval_hooks": c.enable_eval_hooks, "llm": c.llm_provider, "poll": poll_active(c),
                "autostart": autostart_active(c), "tick": tick_active(c), "orchestrator": eval_api.orchestrator_kind()}

    return app


app = create_app()
