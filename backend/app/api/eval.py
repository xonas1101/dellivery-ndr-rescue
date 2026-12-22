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
- Start: the NDR read keeps the write headroom free while writes are queued on the key (else
  it may use the whole window, v1.3.1); the best-effort shipment read is made
  only when the key's rate budget allows (C2.3, C4.3). When it is skipped or fails, the
  orchestrator is told the TMS state is unknown (`tms_state_unknown=True`, C1.1).
- The message route holds the per-conversation lock for the whole turn (bounded wait,
  CONVERSATION_LOCK_WAIT_S) and responds only after the orchestrator returns, i.e. after
  any write-back finished or hit its deadline (D10).
- Logs carry route, status, latency, tenant fingerprint, conversation id and exception type
  names (plus frame summaries and an error id on a 500): never the body, the key, the text or PII.

Orchestrator seam: `_orchestrator()` returns `app.agent.orchestrator`; tests monkeypatch it.
There is no fallback: with the hooks on, startup fails if the module is missing (C1).
"""
from __future__ import annotations

import functools
import importlib
import inspect
import json
import logging
import re
import time
import uuid
from contextlib import ExitStack

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from app.config import Settings, get_settings
from app.db import session_scope
from app.errlog import describe, new_error_id
from app.ingest.service import upsert_ndr
from app.locks import LockBusy, conversation_lock
from app.models import Conversation
from app.timeline import add_event
from app.tms.client import Deadline, TmsError, client_for_conversation, get_client, key_fingerprint

log = logging.getLogger("app.eval")

ORCHESTRATOR_MODULE = "app.agent.orchestrator"
MAX_TEXT = 4000
START_NDR_ROUNDS = 2  # the start's NDR read: one more round of the client's retries after an all-5xx round
START_RETRY_MIN_S = 1.0  # a second round only with at least this much of the start deadline left
_AWB = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_BAD_KEY_CHARS = re.compile(r"[\s\x00-\x1f\x7f]")


# ---------------------------------------------------------------- orchestrator (C1)

def load_orchestrator():
    """The orchestrator module. Raises if it is missing or broken."""
    return importlib.import_module(ORCHESTRATOR_MODULE)


def orchestrator_kind() -> str:
    """"real" when the module imports, "missing" when it does not exist. Any other import
    error propagates (a broken orchestrator fails startup)."""
    try:
        load_orchestrator()
    except ModuleNotFoundError as e:
        if e.name != ORCHESTRATOR_MODULE:
            raise
        return "missing"
    return "real"


def _orchestrator():
    """Seam: the orchestrator the routes call. Tests monkeypatch this."""
    return load_orchestrator()


@functools.lru_cache(maxsize=32)
def _accepts_kw(fn, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def accepts_kw(fn, name: str) -> bool:
    """Whether `fn` takes keyword `name` (or **kwargs). Lets the start route pass the
    `tms_state_unknown` hint (C1.1) only to an orchestrator that understands it."""
    try:
        return _accepts_kw(fn, name)
    except TypeError:  # unhashable callable
        return False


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


def _internal_error(route: str, started: float, e: BaseException, tenant: str | None = None,
                    conversation_id: str | None = None) -> JSONResponse:
    """C4.2 + M1: 500 {"detail": "internal_error"}; the log has an error id, the type and frame
    summaries, never the message. Not re-raised (Starlette would log the traceback)."""
    eid = new_error_id()
    log.error("eval %s status=500 error_id=%s conversation=%s %s", route, eid, conversation_id or "-", describe(e))
    _log(route, 500, started, tenant, conversation_id, error=f"{type(e).__name__} error_id={eid}")
    return _detail(500, "internal_error")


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
        status, payload, headers = await run_in_threadpool(_start, awb, key, cfg)
    except Exception as e:  # noqa: BLE001  never re-raised: Starlette would log the traceback
        return _internal_error("start", started, e, tenant)
    _log("start", status, started, tenant, payload.get("conversation_id"))
    return JSONResponse(payload, status_code=status, headers=headers)


def _server_side(e: TmsError) -> bool:
    """A round that failed on 5xx / network errors only: worth one more round. Never a 429 (the
    limiter pauses the key), a deadline, a 4xx, an unreadable 2xx or a skipped request."""
    return (not e.shape and not e.deadline_exceeded and not e.budget_skipped
            and (e.status is None or e.status >= 500))


def _read_ndr(client, awb: str, deadline: Deadline) -> dict:
    """The start's NDR read (C4.3). A read: keeps the write headroom free only while a write-path
    call waits on the key (N2b, C2.3). The client already retries 5xx with backoff; when a whole
    round of attempts still failed server-side and the start deadline has time left, one more
    round is made (START_NDR_ROUNDS), so a burst of random 5xx is not a 503 for the organisers."""
    for round_no in range(1, START_NDR_ROUNDS + 1):
        try:
            return client.get_ndr(awb, deadline=deadline, conditional_headroom=True)
        except TmsError as e:
            if round_no == START_NDR_ROUNDS or not _server_side(e) or deadline.remaining() < START_RETRY_MIN_S:
                raise
            log.warning("eval start ndr read: retrying after a failed round status=%s attempts=%s", e.status, e.attempts)
    raise AssertionError("unreachable")  # pragma: no cover


def _start(awb: str, key: str, cfg: Settings) -> tuple[int, dict, dict | None]:
    deadline = Deadline(cfg.start_deadline_s)
    client = get_client(key)
    tenant = key_fingerprint(key)
    try:
        ndr = _read_ndr(client, awb, deadline)
    except TmsError as e:
        if e.shape:
            # M5: the TMS answered 2xx with a body we cannot read. Not "unavailable": a 502.
            log.error("eval start tms_error: unparseable NDR response tenant=%s", tenant)
            return 502, {"detail": "tms_error"}, None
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
            # Best effort and optional (C4.3 step 3): only when the key's budget allows, so the
            # write path keeps its slots; the outbox pre-check reads the shipment again anyway.
            tms_shipment = client.get_shipment(awb, deadline=deadline, headroom=cfg.tms_optional_headroom, wait=False)
        except TmsError as e:
            read_failed = {"call": "get_shipment", "status": e.status, "code": e.code, "deadline_exceeded": e.deadline_exceeded}
            if e.budget_skipped:
                read_failed["skipped"] = "rate_budget"
    else:
        read_failed = {"call": "get_shipment", "status": None, "code": None, "deadline_exceeded": True}

    orch = _orchestrator()
    kwargs: dict = {}
    if tms_shipment is None and accepts_kw(orch.start_conversation, "tms_state_unknown"):
        kwargs["tms_state_unknown"] = True  # silent-failure M2: opt-out/booking state not read

    for attempt in (1, 2):
        try:
            with session_scope() as s:
                shipment, _ = upsert_ndr(s, tenant, ndr, source="eval")
                if tms_shipment is not None and isinstance(tms_shipment.get("status"), str):
                    shipment.tms_status = tms_shipment["status"]
                    s.add(shipment)
                if read_failed:
                    add_event(s, shipment.id, "tms_read_failed", read_failed)
                conversation_id, texts = orch.start_conversation(s, shipment, channel="eval", tms_api_key=key,
                                                                 tms_shipment=tms_shipment, **kwargs)
            break
        except IntegrityError:
            # R-04 F7: a simultaneous start inserted the same (tenant, AWB) first. The scope
            # rolled back; the second pass finds that row (upsert_ndr is idempotent).
            if attempt == 2:
                raise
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
        return _internal_error("message", started, e, conversation_id=cid)
    if not exists:
        _log("message", 404, started)
        return _detail(404, "conversation_not_found")
    body = await _json_object(request)
    text = body.get("text") if body else None
    if not isinstance(text, str):
        _log("message", 422, started, conversation_id=cid)
        return _invalid()
    cfg: Settings = request.app.state.settings
    try:
        out = await run_in_threadpool(_handle, cid, text[:MAX_TEXT], cfg.conversation_lock_wait_s)
    except Exception as e:  # noqa: BLE001
        return _internal_error("message", started, e, conversation_id=cid)
    if out is None:
        # L3: another message to this conversation held the lock past the bounded wait.
        _log("message", 503, started, conversation_id=cid, error="conversation_busy")
        return _detail(503, "conversation_busy", {"Retry-After": "5"})
    texts, tenant = out
    _log("message", 200, started, tenant, cid)
    return JSONResponse({"messages": _messages(texts)})


def _handle(conversation_id: str, text: str, lock_wait_s: float | None = None) -> tuple[list, str | None] | None:
    """One turn under the conversation lock. None if the lock was not acquired in time."""
    orch = _orchestrator()
    wait = get_settings().conversation_lock_wait_s if lock_wait_s is None else lock_wait_s
    with ExitStack() as stack:
        try:
            stack.enter_context(conversation_lock(conversation_id, timeout=wait))
        except LockBusy:
            return None  # only the conversation-lock acquisition is `conversation_busy`
        # Anything raised inside the turn, a stray LockBusy included, is a 500 (never a 503): the
        # outbox turns its own shipment-lock timeouts into honest `unconfirmed` results.
        with session_scope() as s:
            conv = s.get(Conversation, conversation_id)
            client = client_for_conversation(conv)
            texts = orch.handle_customer_message(s, client, conv, text)
            return list(texts), client.tenant
