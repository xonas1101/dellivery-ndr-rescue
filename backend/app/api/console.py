"""Console API (CONTRACTS C6) and live updates (C7), prefix `/api/console`.

- Auth is structural (C6.0): B-08's deny-by-default middleware puts the user in
  `request.state.console_user`; every route reads it with `Depends(console_user)`, which is 401
  without it. Routes never check credentials themselves.
- Every response is built by an explicit view (C6.1): masked text, cut pincodes, phone last 4,
  initials; never `tms_api_key`, `context_json` or `response_json`.
- State-changing routes (takeover, hand-back, ops send) pass the CSRF checks of C6.1 after
  auth and before the body is read, then take `conversation_lock(id, CONSOLE_LOCK_WAIT_S)` and
  load the conversation fresh. A busy lock is 503 `conversation_busy` with nothing changed.
- Eval conversations are read-only here (C6.1): a takeover would silence the organisers' hooks.
- Ops text never reaches the TMS; it is stored as `Message(role="ops")` during a takeover only.
- The hand-back hook `app.agent.orchestrator.on_hand_back` is looked up lazily (C6.7, C1.2).
- The stream (C7.1) is an async generator: each poll opens a short DB session in the threadpool,
  builds plain dicts and closes it, so no pooled connection or threadpool token is held between
  polls. Rows created in the last SSE_LOOKBACK_S are re-read on every poll (late commits of
  lower ids), deduped per connection by (kind, id).
- Logs: route, status, conversation id, error id, exception type and frames; never bodies,
  text, credentials or PII.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import or_
from sqlmodel import Session, func, select

from app import metrics as metrics_mod
from app.api.auth import console_user
from app.api.views import Masker, cut, iso, mask_initials, mask_phone, mask_pincode, number, parse_json
from app.config import Settings
from app.db import session_scope
from app.errlog import describe, new_error_id
from app.locks import LockBusy, conversation_lock
from app.models import Conversation, Message, OptOut, Shipment, TimelineEvent, WritebackOp, ensure_utc, utcnow
from app.safety.guard import check_promise
from app.timeline import add_event
from app.tms.client import STATS_SINCE, health_snapshot, key_fingerprint
from app.writeback.outbox import NOT_SENT, is_unsent

log = logging.getLogger("app.console")

router = APIRouter(prefix="/api/console")

STATES = ("OPENED", "COLLECTING", "AWAITING_CONFIRMATION", "RESOLVED", "HANDOFF", "CLOSED")
OUTCOMES = ("reattempt", "address_update", "prepaid", "rto", "opt_out", "closed", "handoff", "no_reply", "none")
REASONS = ("CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED", "CUSTOMER_REFUSED", "COD_NOT_READY")
LANGUAGES = ("en", "hi", "hinglish", "ta")
CHANNELS = ("eval", "web")
SORTS = ("last_activity", "created_at", "cod_and_rto_cost_at_risk_inr", "sla_due")
UNRESOLVED_OUTCOMES = (None, "handoff", "no_reply")
OK_OP = ("succeeded", "verified")
MAX_OPS_TEXT = 2000
LAST_MESSAGE_CHARS = 140
LAST_ERROR_CHARS = 200
STREAM_BATCH = 500  # rows per kind per stream poll
LOOKBACK_CAP = 2000  # look-back rows per kind per poll at most
_AWB_PREFIX = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_TENANT = re.compile(r"^[0-9a-f]{1,64}$")
_CURSOR = re.compile(r"^m(\d{1,18})-e(\d{1,18})$")
MAX_ROW_ID = 2**31 - 1  # Postgres INTEGER primary keys

CATEGORIES = {
    "ndr_received": "ingest", "auto_start": "ingest",
    "conversation_started": "conversation", "conversation_closed": "conversation",
    "context_corrupt": "conversation", "reminder": "conversation",
    "intent": "understanding",
    "slot_checked": "slot", "pincode_checked": "slot",
    "confirm_back": "confirm",
    "write_not_sent": "writeback",
    "retry_applied": "retry", "retry_hook_failed": "retry",
    "handoff": "handoff", "handoff_resumed": "handoff",
    "guard_blocked": "safety", "opt_out": "safety",
    "takeover": "ops", "hand_back": "ops", "hand_back_applied": "ops", "ops_message": "ops",
    "tms_read_failed": "tms",
}

# Ops text that reads like a booking or change was made (C6.5 `warnings`); en / hi / hinglish.
_BOOKING_CLAIM = re.compile(
    r"(?<!\w)(?:booked|book\s+(?:kar|kr)\s+(?:diya|di|diye|dia)|confirmed|scheduled|re-?scheduled|updated|changed|"
    r"arranged|ho\s*(?:gaya|gayi|gya|gyi)|(?:kar|kr)\s+(?:diya|di|diye|dia)|"
    # R-05 L3: promises that it will happen ("ho jayega", "pakka", "guaranteed"); warn-only.
    r"ho\s*(?:jayega|jayegi|jaega|jaegi|jaayega|jaayegi)|pakka|guarantee[ds]?)(?!\w)"
    r"|बुक|हो\s*गया|हो\s*गई|कर\s*दिया|कर\s*दी|कन्फर्म|हो\s*जाएगा|हो\s*जाएगी|पक्का|गारंटी",
    re.IGNORECASE,
)
_NEGATION_BEFORE = re.compile(r"(?:\bnot|\bnahi|\bnahin|\bnhi|\bna|\bnever|नहीं|ना)\s+(?:\w+\s+)?$", re.IGNORECASE)


# ---------------------------------------------------------------- errors and helpers

class _Invalid(Exception):
    def __init__(self, param: str) -> None:
        super().__init__(param)
        self.param = param


def _err(status: int, detail: str, headers: dict | None = None, **extra) -> JSONResponse:
    return JSONResponse({"detail": detail, **extra}, status_code=status, headers=headers)


def _invalid_filter(param: str) -> JSONResponse:
    return _err(400, "invalid_filter", param=param)


def _not_found() -> JSONResponse:
    return _err(404, "conversation_not_found")


def _busy() -> JSONResponse:
    return _err(503, "conversation_busy", {"Retry-After": "5"})


def _internal(route: str, e: BaseException, conversation_id: str | None = None) -> JSONResponse:
    eid = new_error_id()
    log.error("console %s status=500 error_id=%s conversation=%s %s", route, eid, conversation_id or "-", describe(e))
    return _err(500, "internal_error", error_id=eid)


def _canonical_id(raw: str | None) -> str | None:
    try:
        return str(uuid.UUID(str(raw)))
    except (ValueError, AttributeError, TypeError):
        return None


def _cfg(request: Request) -> Settings:
    return request.app.state.settings


def parse_cursor(raw: str | None) -> tuple[int, int] | None:
    """`m<msg id>-e<event id>` -> (m, e); raises _Invalid on anything else."""
    if raw is None:
        return None
    m = _CURSOR.match(raw.strip())
    if not m:
        raise _Invalid("after")
    msg_id, event_id = int(m.group(1)), int(m.group(2))
    if msg_id > MAX_ROW_ID or event_id > MAX_ROW_ID:
        # Ids are 32-bit integer columns on Postgres; a larger value can't be a real cursor and
        # would make the query fail (integer out of range) instead of returning 400.
        raise _Invalid("after")
    return msg_id, event_id


def fmt_cursor(m: int, e: int) -> str:
    return f"m{m}-e{e}"


def current_cursor(session: Session) -> tuple[int, int]:
    m = session.exec(select(func.max(Message.id))).one() or 0
    e = session.exec(select(func.max(TimelineEvent.id))).one() or 0
    return int(m), int(e)


def _list_param(request: Request, name: str, allowed: tuple | None = None, pattern: re.Pattern | None = None) -> list | None:
    raw = request.query_params.get(name)
    if raw is None:
        return None
    values = [v.strip() for v in raw.split(",")]
    if not values or any(not v for v in values):
        raise _Invalid(name)
    for v in values:
        if allowed is not None and v not in allowed:
            raise _Invalid(name)
        if pattern is not None and not pattern.match(v):
            raise _Invalid(name)
        if len(v) > 128:
            raise _Invalid(name)
    return values


def _bool_param(request: Request, name: str) -> bool | None:
    raw = request.query_params.get(name)
    if raw is None:
        return None
    if raw not in ("true", "false"):
        raise _Invalid(name)
    return raw == "true"


def _int_param(request: Request, name: str, default: int, lo: int, hi: int | None) -> int:
    raw = request.query_params.get(name)
    if raw is None:
        return default
    if not re.fullmatch(r"\d{1,9}", raw.strip()):
        raise _Invalid(name)
    v = int(raw)
    if v < lo or (hi is not None and v > hi):
        raise _Invalid(name)
    return v


def _time_param(request: Request, name: str) -> datetime | None:
    raw = request.query_params.get(name)
    if raw is None:
        return None
    try:
        dt = datetime.fromisoformat(raw.strip())
    except ValueError:
        raise _Invalid(name) from None
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise _Invalid(name)
    return ensure_utc(dt)


def _detail(ev: TimelineEvent) -> dict:
    return parse_json(ev.detail_json, {})


# ---------------------------------------------------------------- CSRF (C6.1)

def _default_port(scheme: str) -> int | None:
    return {"http": 80, "https": 443}.get(scheme)


def _origin_key(origin: str) -> tuple[str, str, int | None] | None:
    try:
        o = urlsplit(origin.strip())
        scheme = o.scheme.lower()
        return (scheme, (o.hostname or "").lower(), o.port or _default_port(scheme)) if scheme and o.hostname else None
    except ValueError:
        return None


def _same_origin(origin: str, request: Request) -> bool:
    """The Origin equals the request's own origin (scheme, host, port as uvicorn sees them), or is
    listed in CSRF_TRUSTED_ORIGINS (empty in production; a dev proxy that rewrites Host sets it)."""
    key = _origin_key(origin)
    if key is None:
        return False
    url = request.url
    scheme = (url.scheme or "").lower()
    if key == (scheme, (url.hostname or "").lower(), url.port or _default_port(scheme)):
        return True
    trusted = getattr(request.app.state.settings, "csrf_trusted_origins", "") or ""
    return key in {_origin_key(t) for t in trusted.split(",") if t.strip()}


def csrf_user(request: Request, user: str = Depends(console_user)) -> str:
    """C6.1: runs after auth, before the body is read. 403 `csrf_rejected` on any failed check."""
    from fastapi import HTTPException

    h = request.headers
    sfs = h.get("sec-fetch-site")
    origin = h.get("origin")
    ctype = (h.get("content-type") or "").split(";", 1)[0].strip().lower()
    if ((sfs is not None and sfs.strip().lower() != "same-origin")
            or (origin is not None and not _same_origin(origin, request))
            or ctype != "application/json"
            or h.get("x-console") != "1"):
        raise HTTPException(status_code=403, detail="csrf_rejected")
    return user


async def _json_object(request: Request) -> dict | None:
    try:
        body = json.loads(await request.body())
    except (ValueError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


# ---------------------------------------------------------------- demo marker (C8, C6.5 `delivered`)

def demo_marker(session: Session, conv: Conversation) -> bool:
    """C8 rule: a `web` conversation whose shipment's earliest `ndr_received` has source "demo"."""
    if conv.channel != "web":
        return False
    ev = session.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == conv.shipment_id,
                                                  TimelineEvent.type == "ndr_received")
                      .order_by(TimelineEvent.id).limit(1)).first()
    return ev is not None and _detail(ev).get("source") == "demo"


def is_demo_conversation(session: Session, conv: Conversation) -> bool:
    """`app.api.demo.is_demo_conversation` once B-11 adds it (the one helper of C8), else the same
    rule here."""
    try:
        demo_mod = importlib.import_module("app.api.demo")
    except ModuleNotFoundError as e:
        if e.name != "app.api.demo":
            raise
        demo_mod = None
    fn = getattr(demo_mod, "is_demo_conversation", None) if demo_mod is not None else None
    if callable(fn):
        return bool(fn(session, conv))
    return demo_marker(session, conv)


# ---------------------------------------------------------------- hand-back hook (C6.7.1)

def _hand_back_hook() -> Callable | None:
    """`app.agent.orchestrator.on_hand_back` if it exists, else None (lazy, like
    `apply_retry_success`). Seam: tests monkeypatch this function."""
    try:
        from app.agent import orchestrator
    except ModuleNotFoundError as e:
        if e.name not in ("app.agent", "app.agent.orchestrator"):
            raise
        return None
    fn = getattr(orchestrator, "on_hand_back", None)
    return fn if callable(fn) else None


# ---------------------------------------------------------------- views

def sla(conv: Conversation, sh: Shipment, now: datetime, cfg: Settings) -> dict:
    """C6.3.1."""
    fc_due = ensure_utc(sh.attempted_at) + timedelta(minutes=cfg.sla_first_contact_min)
    fca = conv.first_contact_at
    if fca is not None:
        first = "met" if fca <= fc_due else "breached"
    else:
        first = "breached" if now > fc_due else "pending"
    resolve_due = fca + timedelta(minutes=cfg.sla_resolve_min) if fca is not None else None
    ra = conv.resolved_at
    if fca is None or (conv.state == "CLOSED" and ra is None):
        resolve = "n/a"
    elif ra is not None:
        resolve = "met" if ra <= resolve_due else "breached"
    elif conv.state != "CLOSED" and now > resolve_due:
        resolve = "breached"
    else:
        resolve = "pending"
    return {"first_contact": first, "first_contact_due_at": iso(fc_due), "resolve": resolve,
            "resolve_due_at": iso(resolve_due), "breached": "breached" in (first, resolve),
            "_due": min([d for s, d in ((first, fc_due), (resolve, resolve_due)) if s == "pending" and d is not None],
                        default=None)}


def cost_at_risk(conv: Conversation, sh: Shipment, cfg: Settings) -> int:
    if conv.outcome in UNRESOLVED_OUTCOMES:
        return int(round(float(sh.cod_amount or 0))) + int(cfg.rto_cost_inr)
    return 0


@dataclass
class _Light:
    conv: Conversation
    sh: Shipment
    sla: dict
    last_activity: datetime
    risk: int

    @property
    def needs_human(self) -> bool:
        return self.conv.state == "HANDOFF" and not self.conv.agent_paused


def _ops_message_times(session: Session, ids: list[str] | None) -> dict[str, datetime]:
    q = select(Message.conversation_id, func.max(Message.created_at)).where(Message.role == "ops")
    if ids is not None:
        if not ids:
            return {}
        q = q.where(Message.conversation_id.in_(ids))  # type: ignore[attr-defined]
    q = q.group_by(Message.conversation_id)
    return {cid: ensure_utc(at) for cid, at in session.exec(q).all() if at is not None}


def _light(conv: Conversation, sh: Shipment, ops_at: datetime | None, now: datetime, cfg: Settings) -> _Light:
    times = [t for t in (conv.created_at, conv.last_customer_at, conv.last_agent_at, ops_at) if t is not None]
    return _Light(conv, sh, sla(conv, sh, now, cfg), max(times), cost_at_risk(conv, sh, cfg))


def _maskers(session: Session, pairs: list[tuple[Conversation, Shipment]]) -> dict[str, Masker]:
    """One Masker per conversation, knowing every address it confirmed or wrote."""
    ids = [c.id for c, _ in pairs]
    extra: dict[str, list[dict]] = {cid: [] for cid in ids}
    if ids:
        for op in session.exec(select(WritebackOp).where(WritebackOp.conversation_id.in_(ids),  # type: ignore[union-attr]
                                                         WritebackOp.action == "address")).all():
            extra.setdefault(op.conversation_id, []).append(parse_json(op.payload_json, {}))
        for ev in session.exec(select(TimelineEvent).where(TimelineEvent.conversation_id.in_(ids),  # type: ignore[union-attr]
                                                           TimelineEvent.type == "confirm_back")).all():
            d = _detail(ev)
            if d.get("action") == "address" and isinstance(d.get("payload"), dict):
                extra.setdefault(ev.conversation_id, []).append(d["payload"])
    for c, _ in pairs:  # R-05 L2: the address still being collected or awaiting a yes/no
        extra[c.id].extend(_context_addresses(c))
    return {c.id: Masker(sh, extra.get(c.id, [])) for c, sh in pairs}


def _context_addresses(conv: Conversation) -> list[dict]:
    """Address parts in the conversation's context (never returned itself, C6.1): the partial
    `address` slot and a pending address confirm-back's payload."""
    ctx = parse_json(conv.context_json, {})
    out = []
    if isinstance(ctx.get("address"), dict):
        out.append(ctx["address"])
    pending = ctx.get("pending")
    if isinstance(pending, dict) and pending.get("action") == "address" and isinstance(pending.get("payload"), dict):
        out.append(pending["payload"])
    return [{k: a.get(k) if isinstance(a.get(k), str) else None for k in ("line1", "landmark", "pincode")} for a in out]


def _authors(session: Session, ids: list[str]) -> dict[int, str]:
    """message id -> ops user, from `ops_message` events (C6.5)."""
    out: dict[int, str] = {}
    if not ids:
        return out
    for ev in session.exec(select(TimelineEvent).where(TimelineEvent.conversation_id.in_(ids),  # type: ignore[union-attr]
                                                       TimelineEvent.type == "ops_message")).all():
        d = _detail(ev)
        if isinstance(d.get("message_id"), int) and isinstance(d.get("by"), str):
            out[d["message_id"]] = d["by"]
    return out


@dataclass
class _Delivery:
    """What decides `delivered` for one conversation's messages (C6.5)."""
    channel: str
    demo: bool
    tick_ids: set[int]  # agent messages created by `tick`: never returned by the eval hooks (C4.7)

    def delivered(self, msg: Message) -> bool:
        if msg.role == "customer":
            return True
        if msg.role not in ("agent", "ops"):
            return False  # system notes are never shown
        if self.channel == "eval":
            return msg.role == "agent" and msg.id not in self.tick_ids
        return self.demo  # web: only the demo chat page shows the thread (C8); auto-started ones reach nobody


def _deliveries(session: Session, convs: list[Conversation]) -> dict[str, _Delivery]:
    ids = [c.id for c in convs]
    tick_ids: dict[str, set[int]] = {cid: set() for cid in ids}
    if ids:
        for ev in session.exec(select(TimelineEvent).where(TimelineEvent.conversation_id.in_(ids),  # type: ignore[union-attr]
                                                           TimelineEvent.type.in_(("reminder", "handoff")))).all():  # type: ignore[attr-defined]
            d = _detail(ev)
            if isinstance(d.get("message_id"), int) and (ev.type == "reminder" or d.get("reason") == "no_reply"):
                tick_ids.setdefault(ev.conversation_id, set()).add(d["message_id"])
    return {c.id: _Delivery(c.channel, c.channel == "web" and is_demo_conversation(session, c), tick_ids.get(c.id, set()))
            for c in convs}


def message_view(msg: Message, masker: Masker, authors: dict[int, str], delivery: _Delivery | None = None) -> dict:
    return {"id": msg.id, "role": msg.role, "text": masker.text(msg.text, customer=msg.role == "customer"),
            "language": msg.language,
            "created_at": iso(msg.created_at), "author": authors.get(msg.id) if msg.role == "ops" else None,
            "delivered": delivery.delivered(msg) if delivery is not None else False}


def timeline_view(ev: TimelineEvent, masker: Masker) -> dict:
    t = ev.type
    category = "writeback" if t.startswith("writeback_") else CATEGORIES.get(t, "other")
    return {"id": ev.id, "type": t, "category": category, "conversation_id": ev.conversation_id,
            "created_at": iso(ev.created_at), "detail": masker.detail(_detail(ev))}


def build_items(session: Session, lights: list[_Light], cfg: Settings,
                maskers: dict[str, Masker] | None = None) -> list[dict]:
    """C6.3 inbox items for these conversations, in the given order."""
    pairs = [(lt.conv, lt.sh) for lt in lights]
    ids = [c.id for c, _ in pairs]
    if not ids:
        return []
    maskers = maskers or _maskers(session, pairs)
    last_ids = select(func.max(Message.id)).where(Message.conversation_id.in_(ids)).group_by(Message.conversation_id)  # type: ignore[attr-defined]
    last_msgs = {m.conversation_id: m for m in session.exec(select(Message).where(Message.id.in_(last_ids))).all()}  # type: ignore[union-attr]
    ops_by: dict[str, list[WritebackOp]] = {}
    for op in session.exec(select(WritebackOp).where(WritebackOp.conversation_id.in_(ids)).order_by(WritebackOp.id)).all():  # type: ignore[union-attr]
        ops_by.setdefault(op.conversation_id, []).append(op)
    awbs = {sh.awb for _, sh in pairs}
    opted = {(o.tenant, o.awb) for o in session.exec(select(OptOut).where(OptOut.awb.in_(awbs))).all()}  # type: ignore[attr-defined]

    items = []
    for lt in lights:
        c, sh, mk = lt.conv, lt.sh, maskers[lt.conv.id]
        lm = last_msgs.get(c.id)
        ops = ops_by.get(c.id, [])
        latest = ops[-1] if ops else None
        sla_view = {k: v for k, v in lt.sla.items() if not k.startswith("_")}
        items.append({
            "id": c.id, "awb": c.awb, "brand": c.brand, "reason_code": c.reason_code, "channel": c.channel,
            "tenant": sh.tenant, "state": c.state, "outcome": c.outcome, "language": c.language,
            "agent_paused": bool(c.agent_paused), "taken_over_by": c.taken_over_by, "needs_human": lt.needs_human,
            "opted_out": (sh.tenant, sh.awb) in opted, "customer_initials": mask_initials(sh.customer_name),
            "cod_amount": number(sh.cod_amount), "cod_and_rto_cost_at_risk_inr": lt.risk,
            "last_message": None if lm is None else {
                "role": lm.role, "text": cut(mk.text(lm.text, customer=lm.role == "customer"), LAST_MESSAGE_CHARS), "created_at": iso(lm.created_at)},
            "writeback": {"latest_action": latest.action if latest else None,
                          "latest_status": latest.status if latest else None,
                          "unresolved_ops": sum(1 for o in ops if o.status in ("pending", "failed"))},
            "created_at": iso(c.created_at), "first_contact_at": iso(c.first_contact_at),
            "last_customer_at": iso(c.last_customer_at), "resolved_at": iso(c.resolved_at),
            "last_activity_at": iso(lt.last_activity), "sla": sla_view,
        })
    return items


def lights_for(session: Session, conv_ids: list[str], now: datetime, cfg: Settings) -> list[_Light]:
    if not conv_ids:
        return []
    rows = session.exec(select(Conversation, Shipment).join(Shipment, Shipment.id == Conversation.shipment_id)
                        .where(Conversation.id.in_(conv_ids))).all()  # type: ignore[attr-defined]
    ops_at = _ops_message_times(session, conv_ids)
    by_id = {c.id: _light(c, sh, ops_at.get(c.id), now, cfg) for c, sh in rows}
    return [by_id[i] for i in conv_ids if i in by_id]


def op_view(op: WritebackOp, mk: Masker) -> dict:
    err = op.last_error
    if err and err.startswith(NOT_SENT):
        err = err[len(NOT_SENT):]
    return {"id": op.id, "action": op.action, "payload": mk.payload(parse_json(op.payload_json, {})),
            "status": op.status, "not_sent": is_unsent(op), "attempts": op.attempts, "executions": op.executions,
            "idempotency_key": op.idempotency_key, "next_retry_at": iso(op.next_retry_at),
            "last_error": cut(mk.text(err, system=True), LAST_ERROR_CHARS) if err else None,
            "created_at": iso(op.created_at), "updated_at": iso(op.updated_at)}


def shipment_view(sh: Shipment, mk: Masker) -> dict:
    items = []
    for it in parse_json(sh.items_json, []):
        if isinstance(it, dict):
            items.append({"sku": it.get("sku"), "name": it.get("name"), "qty": it.get("qty")})
    return {
        "awb": sh.awb, "ndr_id": sh.ndr_id, "brand": sh.brand, "reason_code": sh.reason_code,
        "courier_remark": mk.text(sh.courier_remark), "attempt_no": sh.attempt_no,
        "attempted_at": iso(sh.attempted_at), "payment_mode": sh.payment_mode, "cod_amount": number(sh.cod_amount),
        "tms_status": sh.tms_status, "preferred_language": sh.preferred_language,
        "customer": {"initials": mask_initials(sh.customer_name), "phone": mask_phone(sh.customer_phone)},
        "address": {"line1": mk.text(sh.address_line1) if sh.address_line1 else None, "city": sh.address_city or None,
                    "pincode": mask_pincode(sh.address_pincode)},
        "items": items,
    }


def control_view(conv: Conversation) -> dict:
    return {"id": conv.id, "state": conv.state, "agent_paused": bool(conv.agent_paused),
            "taken_over_by": conv.taken_over_by, "needs_human": conv.state == "HANDOFF" and not conv.agent_paused}


def booking_claim(text: str) -> bool:
    for m in _BOOKING_CLAIM.finditer(text):
        if not _NEGATION_BEFORE.search(text[:m.start()]):
            return True
    return False


# ---------------------------------------------------------------- C6.3 inbox

@router.get("/conversations")
def inbox(request: Request, user: str = Depends(console_user)):
    try:
        f = {
            "state": _list_param(request, "state", STATES),
            "outcome": _list_param(request, "outcome", OUTCOMES),
            "reason": _list_param(request, "reason", REASONS),
            "language": _list_param(request, "language", LANGUAGES),
            "brand": _list_param(request, "brand"),
            "channel": _list_param(request, "channel", CHANNELS),
            "tenant": _list_param(request, "tenant", pattern=_TENANT),
            "needs_human": _bool_param(request, "needs_human"),
            "taken_over": _bool_param(request, "taken_over"),
            "sla_breach": _bool_param(request, "sla_breach"),
        }
        awb = request.query_params.get("awb")
        if awb is not None and not _AWB_PREFIX.match(awb):
            raise _Invalid("awb")
        sort = request.query_params.get("sort", "last_activity")
        if sort not in SORTS:
            raise _Invalid("sort")
        order = request.query_params.get("order", "desc")
        if order not in ("asc", "desc"):
            raise _Invalid("order")
        page = _int_param(request, "page", 1, 1, None)
        per_page = _int_param(request, "per_page", 50, 1, 100)
    except _Invalid as e:
        return _invalid_filter(e.param)
    try:
        return JSONResponse(_inbox(_cfg(request), f, awb, sort, order, page, per_page))
    except Exception as e:  # noqa: BLE001
        return _internal("inbox", e)


def _inbox(cfg: Settings, f: dict, awb: str | None, sort: str, order: str, page: int, per_page: int) -> dict:
    now = utcnow()
    with session_scope() as s:
        cursor = current_cursor(s)
        q = select(Conversation, Shipment).join(Shipment, Shipment.id == Conversation.shipment_id)
        if f["channel"]:
            q = q.where(Conversation.channel.in_(f["channel"]))  # type: ignore[attr-defined]
        if f["tenant"]:
            q = q.where(Shipment.tenant.in_(f["tenant"]))  # type: ignore[attr-defined]
        rows = s.exec(q).all()
        ops_at = _ops_message_times(s, None)
        all_lights = [_light(c, sh, ops_at.get(c.id), now, cfg) for c, sh in rows]
        counts = {
            "open": sum(1 for lt in all_lights if lt.conv.state not in ("CLOSED", "RESOLVED")),
            "needs_human": sum(1 for lt in all_lights if lt.needs_human),
            "taken_over": sum(1 for lt in all_lights if lt.conv.agent_paused),
            "sla_breached": sum(1 for lt in all_lights if lt.sla["breached"]),
        }

        def keep(lt: _Light) -> bool:
            c = lt.conv
            if f["state"] and c.state not in f["state"]:
                return False
            if f["outcome"] and (c.outcome or "none") not in f["outcome"]:
                return False
            if f["reason"] and c.reason_code not in f["reason"]:
                return False
            if f["language"] and c.language not in f["language"]:
                return False
            if f["brand"] and c.brand not in f["brand"]:
                return False
            if f["needs_human"] is not None and lt.needs_human != f["needs_human"]:
                return False
            if f["taken_over"] is not None and bool(c.agent_paused) != f["taken_over"]:
                return False
            if f["sla_breach"] is not None and lt.sla["breached"] != f["sla_breach"]:
                return False
            if awb is not None and not c.awb.startswith(awb):
                return False
            return True

        lights = [lt for lt in all_lights if keep(lt)]
        lights.sort(key=lambda lt: lt.conv.id)
        reverse = order == "desc"
        if sort == "sla_due":
            with_due = [lt for lt in lights if lt.sla["_due"] is not None]
            without = [lt for lt in lights if lt.sla["_due"] is None]
            with_due.sort(key=lambda lt: lt.sla["_due"], reverse=reverse)
            lights = with_due + without
        else:
            key = {"last_activity": lambda lt: lt.last_activity, "created_at": lambda lt: lt.conv.created_at,
                   "cod_and_rto_cost_at_risk_inr": lambda lt: lt.risk}[sort]
            lights.sort(key=key, reverse=reverse)  # stable: ties keep the id order
        total = len(lights)
        start = (page - 1) * per_page
        page_lights = lights[start:start + per_page]
        items = build_items(s, page_lights, cfg)
    return {"items": items, "page": page, "per_page": per_page, "total": total,
            "next_page": page + 1 if start + per_page < total else None, "counts": counts,
            "cursor": fmt_cursor(*cursor)}


# ---------------------------------------------------------------- C6.9 TMS health (B-13)

HEALTH_COUNTERS = ("requests", "retries", "rate_limited", "server_errors", "network_errors", "replays", "budget_skips",
                   "pincode_cache_hits")


@router.get("/tms-health")
def tms_health(request: Request, user: str = Depends(console_user)):
    """Process memory only: no TMS call, no DB. Fields are picked one by one, never a key."""
    try:
        our_key = _cfg(request).tms_api_key
        ours = key_fingerprint(our_key) if our_key else None
        tenants = [{"tenant": fp, "role": "ours" if fp == ours else "eval", **{k: h[k] for k in HEALTH_COUNTERS},
                    "last_error_at": iso(h["last_error_at"]), "last_error_status": h["last_error_status"],
                    "limiter": {**h["limiter"], "paused_until": iso(h["limiter"]["paused_until"])}}
                   for fp, h in health_snapshot().items()]
        tenants.sort(key=lambda t: (t["role"] != "ours", t["tenant"]))
        return JSONResponse({"tenants": tenants, "since": iso(STATS_SINCE), "generated_at": iso(utcnow())})
    except Exception as e:  # noqa: BLE001
        return _internal("tms-health", e)


# ---------------------------------------------------------------- C6.4 detail

@router.get("/conversations/{conversation_id}")
def detail(conversation_id: str, request: Request, user: str = Depends(console_user)):
    cid = _canonical_id(conversation_id)
    if cid is None:
        return _not_found()
    try:
        body = _detail_view(cid, _cfg(request))
    except Exception as e:  # noqa: BLE001
        return _internal("detail", e, cid)
    return _not_found() if body is None else JSONResponse(body)


def _detail_view(cid: str, cfg: Settings) -> dict | None:
    now = utcnow()
    with session_scope() as s:
        cursor = current_cursor(s)
        lights = lights_for(s, [cid], now, cfg)
        if not lights:
            return None
        lt = lights[0]
        conv, sh = lt.conv, lt.sh
        maskers = _maskers(s, [(conv, sh)])
        mk = maskers[cid]
        item = build_items(s, lights, cfg, maskers)[0]
        ops = s.exec(select(WritebackOp).where(WritebackOp.conversation_id == cid).order_by(WritebackOp.id)).all()
        others = s.exec(select(Conversation).where(Conversation.shipment_id == conv.shipment_id, Conversation.id != cid)
                        .order_by(Conversation.created_at, Conversation.id)).all()
        item.update({
            "outcome_detail": mk.detail(parse_json(conv.outcome_json, {})),
            "reminder_sent_at": iso(conv.reminder_sent_at),
            "shipment": shipment_view(sh, mk),
            "ops": [op_view(op, mk) for op in ops],
            "other_conversations": [{"id": o.id, "state": o.state, "created_at": iso(o.created_at)} for o in others],
            "cursor": fmt_cursor(*cursor),
        })
        return item


# ---------------------------------------------------------------- C6.5 messages

@router.get("/conversations/{conversation_id}/messages")
def list_messages(conversation_id: str, request: Request, user: str = Depends(console_user)):
    cid = _canonical_id(conversation_id)
    if cid is None:
        return _not_found()
    try:
        after_id = _int_param(request, "after_id", 0, 0, None)
        limit = _int_param(request, "limit", 200, 1, 500)
    except _Invalid as e:
        return _invalid_filter(e.param)
    try:
        body = _messages_view(cid, after_id, limit)
    except Exception as e:  # noqa: BLE001
        return _internal("messages", e, cid)
    return _not_found() if body is None else JSONResponse(body)


def _messages_view(cid: str, after_id: int, limit: int) -> dict | None:
    with session_scope() as s:
        cursor = current_cursor(s)
        conv = s.get(Conversation, cid)
        if conv is None:
            return None
        sh = s.get(Shipment, conv.shipment_id)
        mk = _maskers(s, [(conv, sh)])[cid]
        rows = s.exec(select(Message).where(Message.conversation_id == cid, Message.id > after_id)
                      .order_by(Message.id).limit(limit + 1)).all()
        more = len(rows) > limit
        rows = rows[:limit]
        authors = _authors(s, [cid])
        delivery = _deliveries(s, [conv])[cid]
        return {"items": [message_view(m, mk, authors, delivery) for m in rows],
                "next_after_id": rows[-1].id if more and rows else None, "cursor": fmt_cursor(*cursor)}


@router.post("/conversations/{conversation_id}/messages")
async def ops_send(conversation_id: str, request: Request, user: str = Depends(csrf_user)):
    cid = _canonical_id(conversation_id)
    try:
        exists = cid is not None and await run_in_threadpool(_exists, cid)
    except Exception as e:  # noqa: BLE001
        return _internal("ops_send", e, cid)
    if not exists:
        return _not_found()
    body = await _json_object(request)
    text = body.get("text") if body else None
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_OPS_TEXT:
        return _err(422, "invalid_request")
    try:
        status, payload, headers = await run_in_threadpool(_ops_send, cid, text.strip(), user, _cfg(request))
    except Exception as e:  # noqa: BLE001
        return _internal("ops_send", e, cid)
    log.info("console ops_send status=%d conversation=%s", status, cid)
    return JSONResponse(payload, status_code=status, headers=headers)


def _exists(cid: str) -> bool:
    with session_scope() as s:
        return s.get(Conversation, cid) is not None


def _ops_send(cid: str, text: str, user: str, cfg: Settings) -> tuple[int, dict, dict | None]:
    try:
        with conversation_lock(cid, timeout=cfg.console_lock_wait_s):
            with session_scope() as s:
                conv = s.get(Conversation, cid)
                if conv is None:
                    return 404, {"detail": "conversation_not_found"}, None
                s.refresh(conv)
                if conv.channel == "eval":
                    return 409, {"detail": "eval_conversation_read_only"}, None
                if conv.state == "CLOSED":
                    return 409, {"detail": "conversation_closed"}, None
                if not conv.agent_paused:
                    return 409, {"detail": "not_taken_over"}, None
                if conv.taken_over_by not in (None, user):
                    return 409, {"detail": "taken_over_by_other", "taken_over_by": conv.taken_over_by}, None
                sh = s.get(Shipment, conv.shipment_id)
                if s.get(OptOut, (sh.tenant, sh.awb)) is not None:
                    return 409, {"detail": "opted_out"}, None
                verdict = check_promise(text)
                if verdict.blocked:
                    add_event(s, sh.id, "guard_blocked", {"reasons": list(verdict.reasons), "source": "ops", "by": user},
                              conversation_id=cid)
                    return 422, {"detail": "promise_blocked", "reasons": list(verdict.reasons)}, None
                warnings = []
                if booking_claim(text):
                    confirmed = s.exec(select(WritebackOp.id).where(WritebackOp.conversation_id == cid,
                                                                    WritebackOp.status.in_(OK_OP))).first()  # type: ignore[attr-defined]
                    if confirmed is None:
                        warnings.append("booking_claim_without_confirmed_op")
                sent_at = utcnow()
                msg = Message(conversation_id=cid, role="ops", text=text, language=None, created_at=sent_at)
                s.add(msg)
                # R-05 M1: silence (reminders, SLA) is measured from the latest message we sent,
                # an ops message included.
                conv.last_agent_at = sent_at
                s.add(conv)
                s.flush()
                add_event(s, sh.id, "ops_message", {"message_id": msg.id, "by": user}, conversation_id=cid)
                delivery = _deliveries(s, [conv])[cid]
                delivered = delivery.delivered(msg)
                mk = _maskers(s, [(conv, sh)])[cid]
                view = message_view(msg, mk, {msg.id: user}, delivery)
            return 201, {"message": view, "delivered": delivered, "warnings": warnings}, None
    except LockBusy:
        return 503, {"detail": "conversation_busy"}, {"Retry-After": "5"}


# ---------------------------------------------------------------- C6.6 timeline

@router.get("/conversations/{conversation_id}/timeline")
def timeline(conversation_id: str, request: Request, user: str = Depends(console_user)):
    cid = _canonical_id(conversation_id)
    if cid is None:
        return _not_found()
    try:
        after_id = _int_param(request, "after_id", 0, 0, None)
        limit = _int_param(request, "limit", 500, 1, 500)
    except _Invalid as e:
        return _invalid_filter(e.param)
    try:
        body = _timeline_view(cid, after_id, limit)
    except Exception as e:  # noqa: BLE001
        return _internal("timeline", e, cid)
    return _not_found() if body is None else JSONResponse(body)


def _event_scope(cid: str, shipment_id: int):
    return or_(TimelineEvent.conversation_id == cid,
               (TimelineEvent.conversation_id.is_(None)) & (TimelineEvent.shipment_id == shipment_id))  # type: ignore[union-attr]


def _timeline_view(cid: str, after_id: int, limit: int) -> dict | None:
    with session_scope() as s:
        cursor = current_cursor(s)
        conv = s.get(Conversation, cid)
        if conv is None:
            return None
        sh = s.get(Shipment, conv.shipment_id)
        mk = _maskers(s, [(conv, sh)])[cid]
        rows = s.exec(select(TimelineEvent).where(_event_scope(cid, conv.shipment_id), TimelineEvent.id > after_id)
                      .order_by(TimelineEvent.id).limit(limit + 1)).all()
        more = len(rows) > limit
        rows = rows[:limit]
        return {"items": [timeline_view(ev, mk) for ev in rows],
                "next_after_id": rows[-1].id if more and rows else None, "cursor": fmt_cursor(*cursor)}


# ---------------------------------------------------------------- C6.7 takeover / hand-back

@router.post("/conversations/{conversation_id}/takeover")
async def takeover(conversation_id: str, request: Request, user: str = Depends(csrf_user)):
    return await _control("takeover", conversation_id, request, user)


@router.post("/conversations/{conversation_id}/hand-back")
async def hand_back(conversation_id: str, request: Request, user: str = Depends(csrf_user)):
    return await _control("hand_back", conversation_id, request, user)


async def _control(route: str, conversation_id: str, request: Request, user: str):
    cid = _canonical_id(conversation_id)
    try:
        exists = cid is not None and await run_in_threadpool(_exists, cid)
    except Exception as e:  # noqa: BLE001
        return _internal(route, e, cid)
    if not exists:
        return _not_found()
    if await _json_object(request) is None:
        return _err(422, "invalid_request")
    fn = _takeover if route == "takeover" else _hand_back
    try:
        status, payload, headers = await run_in_threadpool(fn, cid, user, _cfg(request))
    except _HookFailed as e:
        return _internal(route, e.cause, cid)
    except Exception as e:  # noqa: BLE001
        return _internal(route, e, cid)
    log.info("console %s status=%d conversation=%s", route, status, cid)
    return JSONResponse(payload, status_code=status, headers=headers)


class _HookFailed(Exception):
    def __init__(self, cause: BaseException) -> None:
        super().__init__(type(cause).__name__)
        self.cause = cause


def _takeover(cid: str, user: str, cfg: Settings) -> tuple[int, dict, dict | None]:
    try:
        with conversation_lock(cid, timeout=cfg.console_lock_wait_s):
            with session_scope() as s:
                conv = s.get(Conversation, cid)
                if conv is None:
                    return 404, {"detail": "conversation_not_found"}, None
                s.refresh(conv)
                if conv.channel == "eval":
                    return 409, {"detail": "eval_conversation_read_only"}, None
                if conv.state == "CLOSED":
                    return 409, {"detail": "conversation_closed"}, None
                if conv.agent_paused and conv.taken_over_by not in (None, user):
                    return 409, {"detail": "taken_over_by_other", "taken_over_by": conv.taken_over_by}, None
                if conv.agent_paused and conv.taken_over_by == user:
                    return 200, control_view(conv), None  # idempotent: no change, no event
                conv.agent_paused = True
                conv.taken_over_by = user
                s.add(conv)
                add_event(s, conv.shipment_id, "takeover", {"by": user}, conversation_id=cid)
                view = control_view(conv)
            return 200, view, None
    except LockBusy:
        return 503, {"detail": "conversation_busy"}, {"Retry-After": "5"}


def _hand_back(cid: str, user: str, cfg: Settings) -> tuple[int, dict, dict | None]:
    try:
        with conversation_lock(cid, timeout=cfg.console_lock_wait_s):
            with session_scope() as s:
                conv = s.get(Conversation, cid)
                if conv is None:
                    return 404, {"detail": "conversation_not_found"}, None
                s.refresh(conv)
                if conv.channel == "eval":
                    return 409, {"detail": "eval_conversation_read_only"}, None
                if not conv.agent_paused:
                    return 409, {"detail": "not_taken_over"}, None
                if conv.taken_over_by not in (None, user):
                    return 409, {"detail": "taken_over_by_other", "taken_over_by": conv.taken_over_by}, None
                conv.agent_paused = False
                conv.taken_over_by = None
                s.add(conv)
                add_event(s, conv.shipment_id, "hand_back", {"by": user}, conversation_id=cid)
                hook = _hand_back_hook()
                if hook is not None:
                    try:
                        hook(s, conv, now=utcnow())
                    except Exception as e:  # noqa: BLE001  the scope rolls the whole hand-back back
                        raise _HookFailed(e) from e
                # The hook never touches these (C6.7.1); restate them in case it did.
                conv.agent_paused = False
                conv.taken_over_by = None
                s.add(conv)
                s.flush()
                view = control_view(conv)
            return 200, view, None
    except LockBusy:
        return 503, {"detail": "conversation_busy"}, {"Retry-After": "5"}


# ---------------------------------------------------------------- C6.11 me

@router.get("/me")
def me(user: str = Depends(console_user)):
    """The authenticated ops user name, the one takeover / hand-back / ops send record (C6.11)."""
    return {"user": user}


# ---------------------------------------------------------------- C6.8 metrics

@router.get("/metrics")
def metrics(request: Request, user: str = Depends(console_user)):
    try:
        since = _time_param(request, "since")
        until = _time_param(request, "until")
        channel = request.query_params.get("channel")
        if channel is not None and channel not in CHANNELS:
            raise _Invalid("channel")
        tenant = request.query_params.get("tenant")
        if tenant is not None and not _TENANT.match(tenant):
            raise _Invalid("tenant")
    except _Invalid as e:
        return _invalid_filter(e.param)
    try:
        now = utcnow()
        with session_scope() as s:
            body = metrics_mod.compute(s, _cfg(request), since=since, until=until or now, channel=channel,
                                       tenant=tenant, now=now)
    except Exception as e:  # noqa: BLE001
        return _internal("metrics", e)
    return JSONResponse(body)


# ---------------------------------------------------------------- C7 live updates

@dataclass
class Tail:
    """One stream connection's position: the cursor, and the (kind, id) rows already sent with
    their created_at (pruned once older than the look-back)."""
    m: int = 0
    e: int = 0
    conversation_id: str | None = None
    shipment_id: int | None = None
    sent: dict[tuple[str, int], datetime] = field(default_factory=dict)

    @property
    def cursor(self) -> str:
        return fmt_cursor(self.m, self.e)


def start_at_current(tail: Tail, cfg: Settings, now: datetime | None = None) -> None:
    """No cursor given: start at the current position and replay nothing. Rows visible now in
    the look-back are marked as sent; a lower id that commits later is still delivered."""
    now = now or utcnow()
    since = now - timedelta(seconds=cfg.sse_lookback_s)
    with Session(_engine(), expire_on_commit=False) as s:
        tail.m, tail.e = current_cursor(s)
        for kind, model in (("message", Message), ("timeline", TimelineEvent)):
            for rid, at in s.exec(select(model.id, model.created_at).where(model.created_at >= since)).all():
                tail.sent[(kind, rid)] = ensure_utc(at)


def _engine():
    from app import db

    return db.engine


def poll_changes(tail: Tail, cfg: Settings, *, limit: int = STREAM_BATCH, now: datetime | None = None) -> tuple[list[dict], bool]:
    """One poll: new rows above the cursor (up to `limit` per kind) plus rows created in the
    look-back window not yet sent on this connection. Returns ([{"event", "id", "data"}], more).
    Opens and closes its own short session; returns plain dicts."""
    now = now or utcnow()
    since = now - timedelta(seconds=cfg.sse_lookback_s)
    cid, sid = tail.conversation_id, tail.shipment_id
    out: list[dict] = []
    with Session(_engine(), expire_on_commit=False) as s:
        def fetch(model, scope):
            above = select(model).where(model.id > (tail.m if model is Message else tail.e))
            recent = select(model).where(model.id <= (tail.m if model is Message else tail.e), model.created_at >= since)
            if scope is not None:
                above, recent = above.where(scope), recent.where(scope)
            a = s.exec(above.order_by(model.id).limit(limit + 1)).all()
            r = s.exec(recent.order_by(model.id).limit(LOOKBACK_CAP)).all()
            kind = "message" if model is Message else "timeline"
            rows = [x for x in list(r) + list(a[:limit]) if (kind, x.id) not in tail.sent]
            return rows, len(a) > limit

        msgs, more_m = fetch(Message, Message.conversation_id == cid if cid else None)
        evs, more_e = fetch(TimelineEvent, _event_scope(cid, sid) if cid else None)
        rows = [("message", m) for m in msgs] + [("timeline", ev) for ev in evs]
        rows.sort(key=lambda kr: (ensure_utc(kr[1].created_at), 0 if kr[0] == "message" else 1, kr[1].id))

        touched: list[str] = []
        conv_ids = {r.conversation_id for _, r in rows if r.conversation_id}
        pairs = []
        if conv_ids:
            pairs = s.exec(select(Conversation, Shipment).join(Shipment, Shipment.id == Conversation.shipment_id)
                           .where(Conversation.id.in_(conv_ids))).all()  # type: ignore[attr-defined]
        maskers = _maskers(s, list(pairs))
        ship_maskers: dict[int, Masker] = {}
        authors = _authors(s, list(conv_ids)) if cid is not None else {}
        deliveries = _deliveries(s, [c for c, _ in pairs]) if cid is not None else {}

        for kind, row in rows:
            if kind == "message":
                tail.m = max(tail.m, row.id)
            else:
                tail.e = max(tail.e, row.id)
            tail.sent[(kind, row.id)] = ensure_utc(row.created_at)
            if row.conversation_id and row.conversation_id not in touched:
                touched.append(row.conversation_id)
            if cid is None:
                continue  # the inbox stream sends conversation snapshots only
            if kind == "message":
                mk = maskers.get(row.conversation_id) or Masker(None)
                out.append({"event": "message", "id": tail.cursor,
                            "data": {**message_view(row, mk, authors, deliveries.get(row.conversation_id)),
                                     "conversation_id": row.conversation_id}})
            else:
                mk = maskers.get(row.conversation_id) if row.conversation_id else None
                if mk is None:
                    if row.shipment_id not in ship_maskers:
                        ship_maskers[row.shipment_id] = Masker(s.get(Shipment, row.shipment_id))
                    mk = ship_maskers[row.shipment_id]
                out.append({"event": "timeline", "id": tail.cursor, "data": timeline_view(row, mk)})

        if touched:
            lights = lights_for(s, touched, now, cfg)
            for item in build_items(s, lights, cfg, {k: v for k, v in maskers.items() if k in touched} or None):
                out.append({"event": "conversation", "id": tail.cursor, "data": item})

    horizon = since - timedelta(seconds=5)
    for key in [k for k, at in tail.sent.items() if at < horizon]:
        del tail.sent[key]
    return out, (more_m or more_e)


def _sse(item: dict) -> str:
    return f"id: {item['id']}\nevent: {item['event']}\ndata: {json.dumps(item['data'], ensure_ascii=False)}\n\n"


def _stream_scope(request: Request) -> tuple[Tail, JSONResponse | None, bool]:
    """Parse the stream/changes query into a Tail. (tail, error response, cursor given)."""
    raw_cursor = request.headers.get("last-event-id") or request.query_params.get("after")
    try:
        cur = parse_cursor(raw_cursor)
    except _Invalid:
        return Tail(), _invalid_filter("after"), False
    tail = Tail()
    if cur is not None:
        tail.m, tail.e = cur
    raw_cid = request.query_params.get("conversation_id")
    if raw_cid is not None:
        cid = _canonical_id(raw_cid)
        if cid is None:
            return tail, _not_found(), False
        tail.conversation_id = cid
    return tail, None, cur is not None


def _bind_conversation(tail: Tail) -> bool:
    if tail.conversation_id is None:
        return True
    with Session(_engine()) as s:
        conv = s.get(Conversation, tail.conversation_id)
        if conv is None:
            return False
        tail.shipment_id = conv.shipment_id
        return True


@router.get("/stream")
async def stream(request: Request, user: str = Depends(console_user)):
    tail, error, has_cursor = _stream_scope(request)
    if error is not None:
        return error
    cfg = _cfg(request)
    try:
        if not await run_in_threadpool(_bind_conversation, tail):
            return _not_found()
        if not has_cursor:
            await run_in_threadpool(start_at_current, tail, cfg)
    except Exception as e:  # noqa: BLE001
        return _internal("stream", e, tail.conversation_id)
    return StreamingResponse(event_stream(request, tail, cfg), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def event_stream(request: Request, tail: Tail, cfg: Settings):
    """Async generator: never blocks the loop, never holds a DB connection between polls."""
    yield "retry: 3000\n\n"
    last_beat = time.monotonic()
    while True:
        if await request.is_disconnected():
            return
        try:
            items, more = await run_in_threadpool(poll_changes, tail, cfg)
        except Exception as e:  # noqa: BLE001  end the stream; the browser reconnects with Last-Event-ID
            eid = new_error_id()
            log.error("console stream error_id=%s conversation=%s %s", eid, tail.conversation_id or "-", describe(e))
            return
        for item in items:
            yield _sse(item)
        if time.monotonic() - last_beat >= cfg.sse_heartbeat_s:
            yield ": ping\n\n"
            last_beat = time.monotonic()
        if not more:
            await asyncio.sleep(cfg.sse_poll_s)


@router.get("/changes")
def changes(request: Request, user: str = Depends(console_user)):
    if request.headers.get("last-event-id") is None and request.query_params.get("after") is None:
        return _invalid_filter("after")
    tail, error, _ = _stream_scope(request)
    if error is not None:
        return error
    try:
        limit = _int_param(request, "limit", 200, 1, 500)
    except _Invalid as e:
        return _invalid_filter(e.param)
    try:
        if not _bind_conversation(tail):
            return _not_found()
        items, more = poll_changes(tail, _cfg(request), limit=limit)
    except Exception as e:  # noqa: BLE001
        return _internal("changes", e, tail.conversation_id)
    return JSONResponse({"items": items, "cursor": tail.cursor, "more": more})

