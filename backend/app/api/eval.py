"""Eval hooks for the organisers' automated tests (CONTRACTS C4). Contract, verbatim:

> POST /api/eval/conversations with {"awb", "tms_api_key"} starts the conversation for that
> shipment's NDR, reading it from the TMS sandbox with that key, and returns
> {"conversation_id", "messages": [{"text"}]}.
> POST /api/eval/conversations/{id}/messages with {"text"} delivers one customer message and
> returns the agent's replies {"messages": [{"text"}]} once it has finished acting on it
> (including any TMS write-back).

- Gated by ENABLE_EVAL_HOOKS through a router dependency that runs before the body is read,
  so the flag off is a 404 for any body (C4.2 option b). Handlers parse the body themselves;
  a malformed one is 422 {"detail": "invalid_request"} and the input is never echoed.
- Each tms_api_key is its own tenant: `get_client(key)` gives it its own client and limiter.
- The message route holds the per-conversation lock for the whole turn and responds only
  after the orchestrator returns, i.e. after any write-back finished or hit its deadline (D10).
- Logs carry route, status, latency, tenant fingerprint, conversation id and exception type
  names only: never the body, the key, the text or PII.

Orchestrator seam: `_orchestrator()` returns the module in use. It is `app.agent.orchestrator`
when that module exists, otherwise the stand-in below (greets, echoes, never writes). The
stand-in is chosen only on ModuleNotFoundError for that exact module; any other import error
propagates. B-05 deletes the stand-in.
"""
from __future__ import annotations

import importlib
import json
import logging
import re
import time
import types
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlmodel import Session

from app.config import Settings
from app.db import session_scope
from app.ingest.service import upsert_ndr
from app.locks import conversation_lock
from app.models import Conversation, Message, Shipment
from app.timeline import add_event
from app.tms.client import Deadline, TmsClient, TmsError, client_for_conversation, get_client, key_fingerprint

log = logging.getLogger("app.eval")

ORCHESTRATOR_MODULE = "app.agent.orchestrator"
MAX_TEXT = 4000
_AWB = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_BAD_KEY_CHARS = re.compile(r"[\s\x00-\x1f\x7f]")


# ---------------------------------------------------------------- C1 stand-in (deleted by B-05)

def _standin_start_conversation(session: Session, shipment: Shipment, *, channel: str, tms_api_key: str | None = None,
                                tms_shipment: dict | None = None, now: datetime | None = None) -> tuple[str, list[str]]:
    now = now or datetime.now(timezone.utc)
    conv = Conversation(
        id=str(uuid.uuid4()), shipment_id=shipment.id, awb=shipment.awb, brand=shipment.brand,
        reason_code=shipment.reason_code, channel=channel, tms_api_key=tms_api_key, first_contact_at=now,
    )
    session.add(conv)
    session.flush()
    text = (f"Hi, this is {shipment.brand} delivery support about your order {shipment.awb}. "
            "We could not deliver it. How can we help?")
    session.add(Message(conversation_id=conv.id, role="agent", text=text, language="en", created_at=now))
    conv.last_agent_at = now
    session.add(conv)
    return conv.id, [text]


def _standin_handle_customer_message(session: Session, client: TmsClient, conversation: Conversation, text: str, *,
                                     now: datetime | None = None) -> list[str]:
    from app.safety.pii import mask_pii

    now = now or datetime.now(timezone.utc)
    session.add(Message(conversation_id=conversation.id, role="customer", text=text, created_at=now))
    reply = f"Thanks, we got your message: {mask_pii(text[:200]).text}"
    session.add(Message(conversation_id=conversation.id, role="agent", text=reply, language="en", created_at=now))
    conversation.last_customer_at = now
    conversation.last_agent_at = now
    session.add(conversation)
    return [reply]


def _standin_tick(session: Session, *, now: datetime | None = None) -> int:
    return 0


STAND_IN = types.SimpleNamespace(
    __name__="app.api.eval.STAND_IN",
    start_conversation=_standin_start_conversation,
    handle_customer_message=_standin_handle_customer_message,
    tick=_standin_tick,
)


def resolve_orchestrator():
    """The real orchestrator module if it exists, else the stand-in. Only a missing
    `app.agent.orchestrator` falls back; any other import error propagates."""
    try:
        return importlib.import_module(ORCHESTRATOR_MODULE)
    except ModuleNotFoundError as e:
        if e.name != ORCHESTRATOR_MODULE:
            raise
        return STAND_IN


def orchestrator_kind() -> str:
    return "stand-in" if resolve_orchestrator() is STAND_IN else "real"


def _orchestrator():
    """Seam: the orchestrator the routes call. Tests monkeypatch this."""
    return resolve_orchestrator()


# ---------------------------------------------------------------- helpers

def _flag_gate(request: Request) -> None:
    cfg: Settings = request.app.state.settings
    if not cfg.enable_eval_hooks:
        raise HTTPException(status_code=404)  # {"detail": "Not Found"}, before any body is read


router = APIRouter(prefix="/api/eval", dependencies=[Depends(_flag_gate)])


def _detail(status: int, detail: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status, headers=headers)


def _invalid() -> JSONResponse:
    return _detail(422, "invalid_request")


async def _json_object(request: Request) -> dict | None:
    try:
        body = json.loads(await request.body())
    except (ValueError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


def _messages(texts: list) -> list[dict]:
    return [{"text": t} for t in texts if isinstance(t, str) and t]


def _log(route: str, status: int, started: float, tenant: str | None = None, conversation_id: str | None = None,
         error: str | None = None) -> None:
    log.info("eval %s status=%d latency_ms=%d tenant=%s conversation=%s error=%s", route, status,
             int((time.monotonic() - started) * 1000), tenant or "-", conversation_id or "-", error or "-")


# ---------------------------------------------------------------- start

@router.post("/conversations")
async def start_conversation(request: Request):
    started = time.monotonic()
    body = await _json_object(request)
    awb = body.get("awb") if body else None
    key = body.get("tms_api_key") if body else None
    if not isinstance(awb, str) or not isinstance(key, str):
        _log("start", 422, started)
        return _invalid()
    awb = awb.strip()
    if not _AWB.match(awb) or not (1 <= len(key) <= 256) or _BAD_KEY_CHARS.search(key):
        _log("start", 422, started)
        return _invalid()
    cfg: Settings = request.app.state.settings
    tenant = key_fingerprint(key)
    try:
        status, payload, headers = await run_in_threadpool(_start, awb, key, cfg.start_deadline_s)
    except Exception as e:  # noqa: BLE001  never re-raised: Starlette would log the traceback
        _log("start", 500, started, tenant, error=type(e).__name__)
        return _detail(500, "internal_error")
    _log("start", status, started, tenant, payload.get("conversation_id"))
    return JSONResponse(payload, status_code=status, headers=headers)


def _start(awb: str, key: str, start_deadline_s: float) -> tuple[int, dict, dict | None]:
    deadline = Deadline(start_deadline_s)
    client = get_client(key)
    tenant = key_fingerprint(key)
    try:
        ndr = client.get_ndr(awb, deadline=deadline)
    except TmsError as e:
        if e.deadline_exceeded or e.retryable or e.status is None or e.status == 429 or e.status >= 500:
            return 503, {"detail": "tms_unavailable"}, {"Retry-After": "5"}
        if e.status == 404:
            return 404, {"detail": "ndr_not_found"}, None
        if e.status in (401, 403):
            return 400, {"detail": "tms_key_rejected"}, None
        return 502, {"detail": "tms_error"}, None

    tms_shipment: dict | None = None
    read_failed: dict | None = None
    if deadline.remaining() > 0:
        try:
            tms_shipment = client.get_shipment(awb, deadline=deadline)
        except TmsError as e:  # best effort (C4.3 step 3)
            read_failed = {"call": "get_shipment", "status": e.status, "code": e.code, "deadline_exceeded": e.deadline_exceeded}
    else:
        read_failed = {"call": "get_shipment", "status": None, "code": None, "deadline_exceeded": True}

    orch = _orchestrator()
    with session_scope() as s:
        shipment, _ = upsert_ndr(s, tenant, ndr, source="eval")
        if tms_shipment is not None and isinstance(tms_shipment.get("status"), str):
            shipment.tms_status = tms_shipment["status"]
            s.add(shipment)
        if read_failed:
            add_event(s, shipment.id, "tms_read_failed", read_failed)
        conversation_id, texts = orch.start_conversation(s, shipment, channel="eval", tms_api_key=key, tms_shipment=tms_shipment)
    return 200, {"conversation_id": conversation_id, "messages": _messages(texts)}, None


# ---------------------------------------------------------------- message

def _canonical_id(raw: str) -> str | None:
    try:
        return str(uuid.UUID(raw))
    except (ValueError, AttributeError, TypeError):
        return None


def _eval_conversation_exists(conversation_id: str) -> bool:
    with session_scope() as s:
        conv = s.get(Conversation, conversation_id)
        return conv is not None and conv.channel == "eval"


@router.post("/conversations/{conversation_id}/messages")
async def post_message(conversation_id: str, request: Request):
    started = time.monotonic()
    cid = _canonical_id(conversation_id)
    try:
        exists = cid is not None and await run_in_threadpool(_eval_conversation_exists, cid)
    except Exception as e:  # noqa: BLE001
        _log("message", 500, started, error=type(e).__name__)
        return _detail(500, "internal_error")
    if not exists:
        _log("message", 404, started)
        return _detail(404, "conversation_not_found")
    body = await _json_object(request)
    text = body.get("text") if body else None
    if not isinstance(text, str):
        _log("message", 422, started, conversation_id=cid)
        return _invalid()
    try:
        texts, tenant = await run_in_threadpool(_handle, cid, text[:MAX_TEXT])
    except Exception as e:  # noqa: BLE001
        _log("message", 500, started, conversation_id=cid, error=type(e).__name__)
        return _detail(500, "internal_error")
    _log("message", 200, started, tenant, cid)
    return JSONResponse({"messages": _messages(texts)})


def _handle(conversation_id: str, text: str) -> tuple[list, str | None]:
    orch = _orchestrator()
    with conversation_lock(conversation_id):
        with session_scope() as s:
            conv = s.get(Conversation, conversation_id)
            client = client_for_conversation(conv)
            texts = orch.handle_customer_message(s, client, conv, text)
            return list(texts), client.tenant
