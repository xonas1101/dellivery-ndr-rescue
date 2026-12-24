import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles

from app.api import console, demo
from app.api import eval as eval_api
from app.api import webhooks
from app.api.auth import ConsoleAuthMiddleware, SecurityHeadersMiddleware, auth_configured
from app.config import Settings, get_settings
from app.db import init_db, session_scope, verify_schema
from app.errlog import describe, new_error_id
from app.idle import ActivityMiddleware, IdleGate
from app.models import utcnow
from app.safety.pii import install_log_filter

settings = get_settings()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
install_log_filter()
webhooks.install_secret_redaction()
log = logging.getLogger("app")


def cors_origins(cfg: Settings) -> list[str]:
    """Exact origins allowed cross-origin (B-08). Empty by default: the console and its API are one
    origin (D2), so no CORS header is ever sent. A "*" entry is dropped: never a wildcard."""
    out = []
    for o in (cfg.cors_origins or "").split(","):
        o = o.strip().rstrip("/")
        if not o:
            continue
        if o == "*":
            log.warning("CORS_ORIGINS: '*' ignored (wildcard origins are never allowed)")
            continue
        out.append(o)
    return out


def build_commit() -> str:
    """The deployed commit for /health (R-00c F9): Render's built-in RENDER_GIT_COMMIT, cut to 7
    characters; "unknown" when unset. Never reads .git at runtime."""
    sha = (os.environ.get("RENDER_GIT_COMMIT") or "").strip()
    return sha[:7] if sha else "unknown"


def llm_state() -> str:
    """The effective LLM fallback for /health: "gemini" only when it would really be called
    (provider gemini AND a key), through the same check the extractor uses (C-08)."""
    from app.llm import extract

    return "gemini" if extract.enabled() else "none"


def poll_active(cfg: Settings) -> bool:
    """Host polling runs only when switched on AND a key is configured (D1(e), R-00 F5)."""
    return bool(cfg.poll_enabled and cfg.tms_api_key)


def autostart_active(cfg: Settings) -> bool:
    """Auto-start (B-16, C2.7) runs only when switched on, with our key, and with an ingest
    source for our tenant: polling, or the webhook (mounted with WEBHOOK_SECRET)."""
    return bool(cfg.autostart_enabled and cfg.tms_api_key and (poll_active(cfg) or webhooks.webhook_enabled(cfg)))


def demo_active(cfg: Settings) -> bool:
    """The demo (C8) can create conversations and ops only when switched on AND our key is set."""
    return bool(cfg.enable_demo and cfg.tms_api_key)


def retry_active(cfg: Settings) -> bool:
    """The write-back retry job runs whenever something can create ops: the eval hooks, polling,
    auto-started conversations or the demo (B-11: a demo-only deploy still resumes its writes)."""
    return bool(cfg.enable_eval_hooks or poll_active(cfg) or autostart_active(cfg) or demo_active(cfg))


def tick_active(cfg: Settings) -> bool:
    """The reminder / no-reply pass (C-07) runs whenever the scheduler runs, i.e. whenever
    conversations can exist: the same switches as the retry job (eval hooks, polling, auto-start, demo).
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


def _make_retry_job(cfg: Settings, gate: IdleGate | None = None):
    def retry_job() -> None:
        if gate and not gate.due("retry"):
            return
        try:
            from app.writeback.outbox import retry_failed

            with session_scope() as s:
                stats = retry_failed(s)
            if stats.get("selected") or stats.get("reconciled") or stats.get("errors"):
                if gate:
                    gate.touch()  # more may be due soon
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


def _make_tick_job(cfg: Settings, gate: IdleGate | None = None):
    def tick_job() -> None:
        if gate and not gate.due("tick"):
            return
        try:
            from app.agent import orchestrator

            with session_scope() as s:
                changed = orchestrator.tick(s)  # commits per conversation, catches its own per-conversation errors
            if changed:
                if gate:
                    gate.touch()  # a reminder is followed by the no-reply handoff
                log.info("tick: changed=%s", changed)
        except Exception as e:  # noqa: BLE001
            log.error("tick job failed error_id=%s %s", new_error_id(), describe(e))

    return tick_job


def register_jobs(scheduler: BackgroundScheduler, cfg: Settings, started_at: datetime | None = None,
                  gate: IdleGate | None = None) -> None:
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
            _make_retry_job(cfg, gate), "interval", seconds=cfg.retry_interval_s, id="retry", max_instances=1, coalesce=True,
            replace_existing=True,
        )
    if tick_active(cfg):
        scheduler.add_job(
            _make_tick_job(cfg, gate), "interval", seconds=cfg.tick_interval_s, id="tick", max_instances=1, coalesce=True,
            replace_existing=True,
        )


class FrontendFiles(StaticFiles):
    """The static export (C3.11): `html=True` serves `x/index.html` for `/x/` (trailing-slash
    layout) and `404.html` for a miss. Paths under /api/ and /health are never answered from the
    export, so an unknown API path stays a JSON 404.

    Pages are revalidated on every load (`no-cache`, answered 304 by ETag): a page the browser
    re-used after a redeploy would ask for chunks that no longer exist. Files under _next/static/
    have a content hash in their name, so they are cached for good (`private`: they sit behind auth)."""

    async def get_response(self, path: str, scope):
        p = path.replace("\\", "/").lstrip("/")
        if p == "api" or p.startswith("api/") or p == "health":
            raise StarletteHTTPException(status_code=404)
        response = await super().get_response(path, scope)
        hashed = p.startswith("_next/static/") and response.status_code in (200, 304)
        response.headers["cache-control"] = "private, max-age=31536000, immutable" if hashed else "no-cache"
        return response


def frontend_dir(cfg: Settings) -> Path | None:
    """FRONTEND_DIR when it holds an index.html, else None (warned when set but unusable)."""
    raw = (cfg.frontend_dir or "").strip()
    if not raw:
        return None
    d = Path(raw)
    if not (d / "index.html").is_file():
        log.warning("FRONTEND_DIR has no index.html: static frontend not served")
        return None
    return d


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
    gate = IdleGate(cfg.job_active_window_s, cfg.job_idle_interval_s)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db()
        install_log_filter()  # uvicorn may have (re)configured its handlers by now
        webhooks.install_secret_redaction()
        verify_schema()  # a model change without a DB reset fails startup here (docs/DEPLOY.md section 6)
        # Hooks on and no (or a broken) app.agent.orchestrator: startup fails here (C1).
        log.info("orchestrator: %s", check_orchestrator(cfg))
        register_jobs(scheduler, cfg, gate=gate)
        if scheduler.get_jobs():
            scheduler.start()
        yield
        if scheduler.running:
            scheduler.shutdown(wait=False)

    docs = cfg.enable_api_docs  # off in production; when on, still behind console auth (C6.0)
    app = FastAPI(title="Dellivery NDR Rescue", version="0.1.0", lifespan=lifespan,
                  docs_url="/docs" if docs else None, redoc_url="/redoc" if docs else None,
                  openapi_url="/openapi.json" if docs else None)
    app.state.settings = cfg
    app.state.scheduler = scheduler
    app.state.idle_gate = gate
    webhook_on = webhooks.webhook_enabled(cfg)
    if cfg.webhook_secret and not webhook_on:
        log.warning("WEBHOOK_SECRET is shorter than %d characters: webhook not mounted", webhooks.WEBHOOK_SECRET_MIN)
    # Middleware, innermost first (Starlette wraps each new one around the previous):
    # 0. marks API writes that passed auth as activity, for the background jobs (app.idle).
    app.add_middleware(ActivityMiddleware, gate=gate)
    # 1. deny-by-default console auth (C6.0): everything but /health, /api/eval/* and the mounted
    #    webhook needs HTTP Basic credentials; it sets request.state.console_user for the routes.
    app.add_middleware(ConsoleAuthMiddleware, settings=cfg, webhook_mounted=webhook_on)
    # 2. CORS only for explicitly listed origins, never with credentials (B-08). Outside auth, so
    #    a preflight is answered without credentials; it grants nothing by itself.
    origins = cors_origins(cfg)
    if origins:
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=False,
                           allow_methods=["GET", "POST"], allow_headers=["Content-Type", "X-Console"])
    # 3. security headers on every response, the auth rejections included.
    app.add_middleware(SecurityHeadersMiddleware)
    # Always mounted; a router dependency answers 404 unless ENABLE_EVAL_HOOKS (C4.2).
    app.include_router(eval_api.router)
    # Console API and stream (C6, C7). Every route reads the user from request.state through
    # app.api.auth.console_user, set by ConsoleAuthMiddleware.
    app.include_router(console.router)
    # Demo (C8): always mounted; a router dependency answers 404 unless ENABLE_DEMO.
    app.include_router(demo.router)
    if webhook_on:
        # Mounted only with a secret configured (R-00 F16); the routes check it (C6.0).
        app.include_router(webhooks.router)

    # GET and HEAD (R-05 L1: C6.0 lists both as open). HEAD is a second route kept out of the
    # schema, so OpenAPI has no duplicate operation id.
    @app.head("/health", include_in_schema=False)
    @app.get("/health")
    def health(request: Request):
        c: Settings = request.app.state.settings
        return {"ok": True, "eval_hooks": c.enable_eval_hooks, "llm": llm_state(), "poll": poll_active(c),
                "autostart": autostart_active(c), "tick": tick_active(c), "orchestrator": eval_api.orchestrator_kind(),
                "console_auth": auth_configured(c), "webhook": webhooks.webhook_enabled(c), "commit": build_commit(),
                "demo": demo_active(c), "frontend": request.app.state.frontend}

    # The static export last, so every API route and /health take precedence (C3.11). Inside the
    # console-auth middleware like everything else: every page and asset needs credentials.
    static = frontend_dir(cfg)
    app.state.frontend = static is not None
    if static is not None:
        app.mount("/", FrontendFiles(directory=str(static), html=True), name="frontend")

    return app


app = create_app()
