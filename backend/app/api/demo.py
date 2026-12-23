"""Demo API (CONTRACTS C8): play the customer on fresh sandbox NDRs, slot chips, chaos, and the
"Non-responder follow-up" reminder (C8.6). Prefix `/api/demo`.

- Behind `ENABLE_DEMO` (default off): a router dependency answers 404 before any body is read.
- Auth is structural (C6.0, the middleware); POST routes also pass the C6.1 CSRF checks.
- The demo tenant is `key_fingerprint(TMS_API_KEY)`; with the key empty every route is 503
  `demo_not_configured`. The key never leaves the server.
- Only conversations the demo created can be driven (`is_demo_conversation`, the C8 marker): the
  demo never touches a seeded, polled or organiser shipment, and refuses to mark an existing one
  (except the row our own webhook stored for the NDR this request created: `claim_for_demo`).
- Own TMS budget (`DEMO_BUDGET_PER_MIN` per rolling 60 s, per process), reserved before
  `get_client`, on top of the key's shared limiter; creates are paced by `DEMO_MIN_INTERVAL_S`.
- Every TMS write still goes through `outbox.execute` inside the orchestrator.
- Logs: route, status, conversation id, error id, exception type; never bodies, text, keys or PII.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from contextlib import ExitStack

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, func, select

from app.api import console
from app.api import eval as eval_api
from app.api.auth import console_user
from app.api.console import csrf_user
from app.config import Settings
from app.db import session_scope
from app.errlog import describe, new_error_id
from app.ingest.service import is_demo_conversation as _is_demo_conversation
from app.ingest.service import claim_for_demo, upsert_ndr
from app.locks import LockBusy, conversation_lock, shipment_lock
from app.models import Conversation, Message, Shipment, utcnow
from app.tms.client import Deadline, TmsError, client_for_conversation, get_client, key_fingerprint
from app.writeback import chaos

log = logging.getLogger("app.demo")

REASON_CODES = ("CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED", "CUSTOMER_REFUSED", "COD_NOT_READY")
LANGUAGES = ("en", "hi", "hinglish", "ta")
DEFAULT_NAME = "Demo Customer"
MAX_NAME = 40
MAX_TEXT = 4000
CREATE_COST = 2  # create + read (C8)
MESSAGE_COST = 4  # one write path: pre-check, two attempts, read-back (C8)
WINDOW_S = 60.0


def is_demo_conversation(session: Session, conv: Conversation | None) -> bool:
    """C8: `channel == "web"` and the shipment's earliest `ndr_received` has `source: "demo"`."""
    return _is_demo_conversation(session, conv)


# ---------------------------------------------------------------- budget (C8, R-06 F6)

class DemoBudget:
    """Demo TMS requests per rolling 60 s window and the create interval; in memory, per process."""

    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self._spent: deque[tuple[float, int]] = deque()
        self._last_create: float | None = None

    def reset(self) -> None:
        with self._lock:
            self._spent.clear()
            self._last_create = None

    def _retry_after(self, n: int, per_min: int, now: float) -> float | None:
        while self._spent and now - self._spent[0][0] >= WINDOW_S:
            self._spent.popleft()
        used = sum(c for _, c in self._spent)
        if used + n <= per_min:
            return None
        if n > per_min:
            return WINDOW_S
        freed = 0
        for t, c in self._spent:
            freed += c
            if used - freed + n <= per_min:
                return t + WINDOW_S - now
        return WINDOW_S  # pragma: no cover

    def reserve(self, n: int, per_min: int, *, min_interval_s: float | None = None) -> float | None:
        """Charge `n` units; None when it fits, else the seconds until it would (nothing charged).
        With `min_interval_s`, the create interval is checked first and recorded on success."""
        with self._lock:
            now = self.clock()
            if min_interval_s is not None and self._last_create is not None and now - self._last_create < min_interval_s:
                return self._last_create + min_interval_s - now
            wait = self._retry_after(n, per_min, now)
            if wait is not None:
                return wait
            self._spent.append((now, n))
            if min_interval_s is not None:
                self._last_create = now
            return None


BUDGET = DemoBudget()


# ---------------------------------------------------------------- helpers

def _flag_gate(request: Request) -> None:
    if not request.app.state.settings.enable_demo:
        raise HTTPException(status_code=404)  # {"detail": "Not Found"}, before any body is read


router = APIRouter(prefix="/api/demo", dependencies=[Depends(_flag_gate)])


def _cfg(request: Request) -> Settings:
    return request.app.state.settings


def _err(status: int, detail: str, headers: dict | None = None, **extra) -> JSONResponse:
    return JSONResponse({"detail": detail, **extra}, status_code=status, headers=headers)


def _not_configured() -> JSONResponse:
    return _err(503, "demo_not_configured")


def _rate_limited(wait: float) -> JSONResponse:
    return _err(429, "demo_rate_limited", {"Retry-After": str(max(1, math.ceil(wait)))})


def _internal(route: str, e: BaseException, cid: str | None = None) -> JSONResponse:
    eid = new_error_id()
    log.error("demo %s status=500 error_id=%s conversation=%s %s", route, eid, cid or "-", describe(e))
    return _err(500, "internal_error", error_id=eid)


def _orchestrator():
    """Seam: the same orchestrator the eval hooks use (tests patch `app.api.eval._orchestrator`)."""
    return eval_api._orchestrator()


def _agent_views(s: Session, conv: Conversation, after_id: int) -> list[dict]:
    """C6.5 items for the agent messages of `conv` with id above `after_id`."""
    sh = s.get(Shipment, conv.shipment_id)
    rows = s.exec(select(Message).where(Message.conversation_id == conv.id, Message.id > after_id,
                                        Message.role == "agent").order_by(Message.id)).all()
    mk = console._maskers(s, [(conv, sh)])[conv.id]
    delivery = console._deliveries(s, [conv])[conv.id]
    return [console.message_view(m, mk, {}, delivery) for m in rows]


def _last_message_id(s: Session, cid: str) -> int:
    return s.exec(select(func.max(Message.id)).where(Message.conversation_id == cid)).one() or 0


def _demo_exists(cid: str) -> bool:
    with session_scope() as s:
        return is_demo_conversation(s, s.get(Conversation, cid))


def _valid_name(raw) -> str | None:
    if raw is None:
        return DEFAULT_NAME
    if not isinstance(raw, str):
        return None
    name = raw.strip()
    if not (1 <= len(name) <= MAX_NAME) or not all(ch.isalpha() or ch == " " for ch in name):
        return None
    return name if any(ch.isalpha() for ch in name) else None


async def _conversation_id(raw: str) -> tuple[str | None, JSONResponse | None]:
    cid = console._canonical_id(raw)
    try:
        ok = cid is not None and await run_in_threadpool(_demo_exists, cid)
    except Exception as e:  # noqa: BLE001
        return None, _internal("lookup", e, cid)
    if not ok:
        return None, _err(404, "conversation_not_found")
    return cid, None


# ---------------------------------------------------------------- C8.1 config

@router.get("/config")
def config(request: Request, user: str = Depends(console_user)):
    cfg = _cfg(request)
    if not cfg.tms_api_key:
        return _not_configured()
    return {"enabled": True, "reason_codes": list(REASON_CODES), "languages": list(LANGUAGES),
            "min_interval_s": cfg.demo_min_interval_s, "budget_per_min": cfg.demo_budget_per_min,
            "chaos": {"lost_response_rate": chaos.lost_response_rate()}}


# ---------------------------------------------------------------- C8.2 create

@router.post("/ndrs")
async def create_ndr(request: Request, user: str = Depends(csrf_user)):
    cfg = _cfg(request)
    if not cfg.tms_api_key:
        return _not_configured()
    body = await console._json_object(request)
    if body is None:
        return _err(422, "invalid_request")
    reason, language, name = body.get("reason_code"), body.get("language"), _valid_name(body.get("customer_name"))
    if reason not in REASON_CODES or language not in LANGUAGES or name is None:
        return _err(422, "invalid_request")
    wait = BUDGET.reserve(CREATE_COST, cfg.demo_budget_per_min, min_interval_s=cfg.demo_min_interval_s)
    if wait is not None:
        log.info("demo create status=429")
        return _rate_limited(wait)
    try:
        status, payload, headers = await run_in_threadpool(_create, cfg, reason, language, name)
    except Exception as e:  # noqa: BLE001
        return _internal("create", e)
    log.info("demo create status=%d conversation=%s", status, payload.get("conversation_id", "-"))
    return JSONResponse(payload, status_code=status, headers=headers)


def _unavailable() -> tuple[int, dict, dict]:
    return 503, {"detail": "tms_unavailable"}, {"Retry-After": "5"}


def _create(cfg: Settings, reason: str, language: str, name: str) -> tuple[int, dict, dict | None]:
    client = get_client(cfg.tms_api_key)  # the key's one shared limiter (C2.3); default read headroom
    tenant = key_fingerprint(cfg.tms_api_key)
    try:
        created = client.create_sandbox_ndr(reason, language, name)
        awb = created.get("awb") if isinstance(created, dict) else None
        if not isinstance(awb, str) or not awb:
            log.error("demo create: sandbox answer without an awb")
            return _unavailable()
        ndr = client.get_ndr(awb, deadline=Deadline(cfg.tms_read_deadline_s))
    except TmsError as e:
        log.warning("demo create: tms error status=%s code=%s", e.status, e.code)
        return _unavailable()
    try:
        # The auto-start sweep takes the same lock, so one shipment never gets two greetings.
        with shipment_lock(tenant, awb, timeout=cfg.conversation_lock_wait_s):
            return _store_once_more(tenant, awb, ndr)
    except LockBusy:
        log.warning("demo create: shipment lock busy")
        return _unavailable()


def _store_once_more(tenant: str, awb: str, ndr: dict) -> tuple[int, dict, dict | None]:
    try:
        return _store(tenant, awb, ndr)
    except IntegrityError:
        log.info("demo create: another insert for the same awb came first; trying once more")
    try:
        return _store(tenant, awb, ndr)
    except IntegrityError:
        log.error("demo create: concurrent insert for the same awb; refused")
        return _unavailable()


def _store(tenant: str, awb: str, ndr: dict) -> tuple[int, dict, dict | None]:
    """Shipment, demo marker, conversation and greeting in one transaction."""
    orch = _orchestrator()
    with session_scope() as s:
        shipment = s.exec(select(Shipment).where(Shipment.tenant == tenant, Shipment.awb == awb)).first()
        if shipment is None:
            shipment, _new = upsert_ndr(s, tenant, ndr, source="demo")
        elif not claim_for_demo(s, shipment, ndr):
            # Not only our webhook's row: never mark someone else's shipment as a demo one.
            log.error("demo create: shipment already exists for a fresh sandbox awb; refused")
            return _unavailable()
        cid, _texts = orch.start_conversation(s, shipment, channel="web", tms_shipment=None)
        s.flush()
        conv = s.get(Conversation, cid)
        messages = _agent_views(s, conv, 0)
        out = {"conversation_id": cid, "awb": awb, "language": conv.language, "messages": messages}
    return 201, out, None


# ---------------------------------------------------------------- C8.3 play the customer

@router.post("/conversations/{conversation_id}/messages")
async def play(conversation_id: str, request: Request, user: str = Depends(csrf_user)):
    cfg = _cfg(request)
    if not cfg.tms_api_key:
        return _not_configured()
    cid, err = await _conversation_id(conversation_id)
    if err is not None:
        return err
    body = await console._json_object(request)
    text = body.get("text") if body else None
    if not isinstance(text, str) or not text.strip():
        return _err(422, "invalid_request")
    wait = BUDGET.reserve(MESSAGE_COST, cfg.demo_budget_per_min)
    if wait is not None:
        log.info("demo play status=429 conversation=%s", cid)
        return _rate_limited(wait)
    try:
        out = await run_in_threadpool(_play, cid, text[:MAX_TEXT], cfg.conversation_lock_wait_s)
    except Exception as e:  # noqa: BLE001
        return _internal("play", e, cid)
    if out is None:
        log.info("demo play status=503 conversation=%s", cid)
        return _err(503, "conversation_busy", {"Retry-After": "5"})
    log.info("demo play status=200 conversation=%s", cid)
    return {"messages": out}


def _play(cid: str, text: str, lock_wait_s: float) -> list[dict] | None:
    """One turn under the conversation lock (as the eval message hook, C4.4). None when busy."""
    orch = _orchestrator()
    with ExitStack() as stack:
        try:
            stack.enter_context(conversation_lock(cid, timeout=lock_wait_s))
        except LockBusy:
            return None
        with session_scope() as s:
            conv = s.get(Conversation, cid)
            before = _last_message_id(s, cid)
            client = client_for_conversation(conv)  # web: TMS_API_KEY, the demo tenant
            orch.handle_customer_message(s, client, conv, text)
            s.flush()
            return _agent_views(s, s.get(Conversation, cid), before)


# ---------------------------------------------------------------- C8.4 slot chips

@router.get("/conversations/{conversation_id}/slot-options")
async def slot_options(conversation_id: str, request: Request, user: str = Depends(console_user)):
    if not _cfg(request).tms_api_key:
        return _not_configured()
    cid, err = await _conversation_id(conversation_id)
    if err is not None:
        return err
    try:
        return await run_in_threadpool(_slot_options, cid)
    except Exception as e:  # noqa: BLE001
        return _internal("slot_options", e, cid)


def _slot_options(cid: str) -> dict:
    from app.agent import slots

    with session_scope() as s:
        conv = s.get(Conversation, cid)
        lang = conv.language if conv.language in LANGUAGES else "en"
    options = []
    for d, slot in slots.valid_options(utcnow()):
        label = slots.format_date_slot(d, slot, lang)
        options.append({"date": d.isoformat(), "slot": slot, "label": label, "text": label})
    return {"language": lang, "options": options}


# ---------------------------------------------------------------- C8.5 chaos

def _chaos_view() -> dict:
    return {"lost_response_rate": chaos.lost_response_rate(), "scope": "demo_conversations"}


@router.get("/chaos")
def get_chaos(request: Request, user: str = Depends(console_user)):
    if not _cfg(request).tms_api_key:
        return _not_configured()
    return _chaos_view()


@router.post("/chaos")
async def set_chaos(request: Request, user: str = Depends(csrf_user)):
    if not _cfg(request).tms_api_key:
        return _not_configured()
    body = await console._json_object(request)
    try:
        chaos.set_lost_response_rate(body.get("lost_response_rate") if body else None)
    except ValueError:
        return _err(422, "invalid_request")
    log.info("demo chaos set rate=%s by=%s", chaos.lost_response_rate(), "console")
    return _chaos_view()


# ---------------------------------------------------------------- C8.6 non-responder follow-up

def _remind_hook():
    """`app.agent.orchestrator.remind_now` (C1.1, added by C-09), or None while it is missing."""
    try:
        orch = _orchestrator()
    except ModuleNotFoundError:
        return None
    fn = getattr(orch, "remind_now", None)
    return fn if callable(fn) else None


@router.post("/conversations/{conversation_id}/remind")
async def remind(conversation_id: str, request: Request, user: str = Depends(csrf_user)):
    cfg = _cfg(request)
    if not cfg.tms_api_key:
        return _not_configured()
    cid, err = await _conversation_id(conversation_id)
    if err is not None:
        return err
    body = await console._json_object(request)
    if body is None:
        return _err(422, "invalid_request")
    hook = _remind_hook()
    if hook is None:
        log.info("demo remind status=501 conversation=%s", cid)
        return _err(501, "not_available")
    try:
        status, payload, headers = await run_in_threadpool(_remind, cid, hook, cfg.console_lock_wait_s)
    except Exception as e:  # noqa: BLE001
        return _internal("remind", e, cid)
    log.info("demo remind status=%d conversation=%s", status, cid)
    return JSONResponse(payload, status_code=status, headers=headers)


def _remind(cid: str, hook, lock_wait_s: float) -> tuple[int, dict, dict | None]:
    try:
        with conversation_lock(cid, timeout=lock_wait_s):
            with session_scope() as s:
                conv = s.exec(select(Conversation).where(Conversation.id == cid)
                              .execution_options(populate_existing=True)).first()
                if conv is None or not is_demo_conversation(s, conv):
                    return 404, {"detail": "conversation_not_found"}, None
                if conv.reminder_sent_at is not None:
                    return 409, {"detail": "reminder_already_sent"}, None
                before = _last_message_id(s, cid)
                now = utcnow()
                try:
                    sent = hook(s, conv, now, ignore_quiet_hours=True)  # quiet hours bypassed: demo only
                except Exception:
                    s.rollback()
                    raise
                if not sent:
                    s.rollback()
                    return 409, {"detail": "reminder_not_sent"}, None
                s.flush()
                conv = s.get(Conversation, cid)
                messages = _agent_views(s, conv, before)
                return 200, {"messages": messages, "reminder_sent_at": console.iso(conv.reminder_sent_at)}, None
    except LockBusy:
        return 503, {"detail": "conversation_busy"}, {"Retry-After": "5"}
