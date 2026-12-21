import logging
from contextlib import asynccontextmanager

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import webhooks
from app.config import get_settings
from app.db import init_db, session_scope

settings = get_settings()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("app")
scheduler = BackgroundScheduler(timezone=settings.timezone)


_poll_client = None


def _poll_job():
    from app.ingest.poller import poll_once
    from app.tms.client import TmsClient

    global _poll_client
    if _poll_client is None:
        _poll_client = TmsClient(settings.tms_api_key)
    with session_scope() as s:
        stats = poll_once(s, _poll_client)
    log.info("poll: %s", stats)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if settings.tms_api_key:
        scheduler.add_job(_poll_job, "interval", seconds=settings.poll_interval_s, id="poll", max_instances=1, coalesce=True)
    if scheduler.get_jobs():
        scheduler.start()
    yield
    if scheduler.running:
        scheduler.shutdown(wait=False)


app = FastAPI(title="Dellivery NDR Rescue", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(webhooks.router)


@app.get("/health")
def health():
    return {"ok": True, "eval_hooks": settings.enable_eval_hooks, "llm": settings.llm_provider}
