"""Idempotent write-back to the TMS.

1. The intent is stored in the outbox (writebackop) with a deterministic
   Idempotency-Key *before* the TMS is called, and marked dispatched (attempts
   bumped) before the request goes out, so a crash mid-request is never
   mistaken for "never sent".
2. The client retries 5xx/timeouts with the same key, so a write whose
   response was lost is deduplicated by the TMS. A 2xx with
   `idempotent-replay: true` is success. Only 2xx is success, and a 2xx whose
   write summary does not show the write is confirmed by a read-back first (H1).
3. After an attempt whose outcome is unknown (timeout, network error, 5xx) the
   shipment is read back *before* the next re-send (R-04 F3): if the write is
   visible the op is `verified` at once. If every retry fails, the shipment is
   read back: `verified` if the write is there, otherwise `failed` (ops queue;
   resumable under the same key).
4. 4xx mapping (R-00 F1a, R-02 R2-11):
   - 401/403/404, or a 4xx without a TMS error code: `failed` (config/auth),
     never `rejected`.
   - 409: read back; `verified` if landed, else `failed` (blocking) until the
     meaning of a 409 is verified on the real TMS.
   - another 4xx after a lost/5xx/timeout attempt under the same key (this call
     or an earlier one): read back; `verified` if landed, else `rejected`.
   - otherwise `rejected`.
   A read-back that fails or returns garbage is `failed`, never "not landed".
5. Calling execute() again for the same intent never calls the TMS twice once
   it has succeeded.
6. Never double-book a re-attempt (couriers are penalised; the real TMS accepts
   a second, different booking). For a *different* re-attempt on the same NDR:
   a. local guard (F1b): blocked if the NDR has a re-attempt op that is pending,
      failed, succeeded, verified, or rejected after its first attempt;
   b. TMS guard (F1c): before any re-attempt write, the shipment is read; if the
      TMS already shows a booking for the current NDR (`next_attempt`, or a
      REATTEMPT_SCHEDULED after the latest DELIVERY_FAILED), a different slot is
      blocked and the same slot is `verified` without writing. If the read fails,
      the intent is `failed` (fail closed).
   A later NDR on the same AWB (a new DELIVERY_FAILED) may book its own re-attempt.
7. Everything above runs under `app.locks.shipment_lock(tenant, awb)`, taken
   inside execute()/resume() so every caller is covered (R2-01). Order (CONTRACTS
   C1.2): commit -> lock (wait counts against the deadline) -> fresh reads -> done
   short-circuit -> local guard -> TMS pre-check -> intent + commit -> HTTP
   (+ read-back) -> result + commit -> release. Single process only (D2).
8. D10: one execute() runs inside Deadline(WRITE_DEADLINE_S): lock wait, pre-check,
   attempts, backoff and the read-back. The client stops starting write attempts
   READBACK_RESERVE_S before the end, so a read-back always runs. Not visible by
   then -> `unconfirmed`, op left as it was (pending) and resumable under the same
   key; a lock timeout -> `unconfirmed` with nothing stored or sent (except an
   `opt_out` intent, which is stored `pending` so the retry job sends it, H3).
9. An existing non-final op for the same key is re-sent under that key as one
   more execution (R-01 N1). The orchestrator never re-confirms within a
   conversation (C1.3 rule 14), so only the retry job does this, via resume().
   R-04 N1 (v1.3.1): an execution whose result is `failed`/`unconfirmed` with `landed="no"`
   (nothing reached the TMS) gets no `next_retry_at` and its last_error is prefixed NOT_SENT;
   the retry job never selects it. Only the customer's own "yes" (execute() again, same key)
   re-sends it, and `cancel_unsent` marks it `rejected` when the customer declines, proposes
   something else, STOPs or is closed for abuse. `opt_out` is exempt (H3).
10. Nothing escapes execute()/resume() (H2): an unexpected exception is logged with
    an error id, its type and frame summaries, the session is rolled back and the
    result is `unconfirmed` with `landed="unknown"`; the op stays resumable.
"""
from __future__ import annotations

import hashlib
import json
import logging
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.config import get_settings
from app.errlog import describe, new_error_id
from app.locks import LockBusy, conversation_lock, shipment_lock
from app.models import Conversation, Shipment, TimelineEvent, WritebackOp
from app.timeline import add_event
from app.tms import adapter
from app.tms.client import Deadline, TmsClient, TmsError, get_client
from app.writeback import chaos

log = logging.getLogger("writeback")

DONE = {"succeeded", "verified"}
FINAL = DONE | {"rejected"}
# Re-attempt op states that block a *different* re-attempt for the same NDR (F1b).
# `rejected` blocks only when it came after the first attempt (WritebackOp.attempts > 1).
BLOCKING = {"pending", "failed", "succeeded", "verified"}
CONFIG_STATUSES = {401, 403, 404}
# Retry-job backoff after a `failed` or `unconfirmed` execution (C3.4): 30 s doubling, capped.
RETRY_BASE_S = 30
RETRY_MAX_S = 600
# WritebackResult.error when resume() found the shipment lock busy (the retry job skips the op).
LOCK_BUSY = "shipment_lock_busy"
# Retries of the final read-back GET (its deadline bounds it too): a failing TMS read must not
# burn the key's 30/min budget that the next conversation's start needs.
READBACK_MAX_RETRIES = 2
# Conversation outcomes the retry job may replace after an `ok` resume (C3.6).
RECONCILABLE_OUTCOMES = (None, "handoff", "no_reply")
ACTION_OUTCOME = {"reattempt": "reattempt", "address": "address_update", "prepaid": "prepaid", "rto": "rto", "opt_out": "opt_out"}
# R-04 N1: last_error prefix of an op whose last result was `landed="no"`. The retry job never
# selects it; only the customer's own "yes" (execute() again, same key) re-sends it.
NOT_SENT = "not_sent: "
# Shipment-lock wait for cancel_unsent (it runs inside a customer turn).
CANCEL_LOCK_TIMEOUT_S = 2.0
# Set while resume() runs (the retry job): `_finish` then adds `"via": "retry"` to the ok event, so
# reconcile can tell the retry job's successes from the orchestrator's own (R-04 N3 follow-up).
_RESUMING: ContextVar[bool] = ContextVar("outbox_resuming", default=False)
VIA_RETRY = '"via": "retry"'  # how json.dumps renders that detail key (add_event's default separators)
# Event marking that apply_retry_success ran for an op (written by the hook, or by the outbox if not).
RETRY_APPLIED = "retry_applied"
# R-06 F8: one event {op_id, error_id} per raising hook run, written in its own commit after the
# rollback. An op with RETRY_HOOK_MAX_FAILURES of them is no longer handed to the hook.
RETRY_HOOK_FAILED = "retry_hook_failed"
RETRY_HOOK_MAX_FAILURES = 3


@dataclass
class WritebackResult:
    status: str  # succeeded | verified | rejected | failed | duplicate_blocked | unconfirmed
    op_id: int | None
    response: dict | None = None
    error: str | None = None
    replayed: bool = False  # the TMS answered with `idempotent-replay: true`
    landed: str | None = None  # on `failed`/`unconfirmed`: "unknown" (may have landed) or "no" (never sent / not visible)

    @property
    def ok(self) -> bool:
        return self.status in DONE


class WriteLanded(Exception):
    """Raised from the client's between-attempts hook: the read-back shows the write landed."""

    def __init__(self, attempts: int):
        super().__init__("write visible on read-back")
        self.attempts = attempts


# ---------------------------------------------------------------- keys

def normalize_payload(action: str, payload: dict) -> dict:
    p = {k: v for k, v in payload.items() if v not in (None, "")}
    if action == "address":
        p["pincode"] = str(p.get("pincode", "")).strip()
        p["line1"] = " ".join(str(p.get("line1", "")).split())
        if "landmark" in p:
            p["landmark"] = " ".join(str(p["landmark"]).split())
        if "city" in p:
            p["city"] = " ".join(str(p["city"]).split())
    if action == "reattempt":
        # The intent is (date, slot) only: the adapter adds the TMS `note`, so the key never
        # varies with free text and the same booking always gets the same key.
        p = {"date": str(p["date"]).strip(), "slot": str(p["slot"]).strip().lower()}
    return p


def idempotency_key(tenant: str, awb: str, ndr_id: str, action: str, payload: dict) -> str:
    canonical = json.dumps(normalize_payload(action, payload), sort_keys=True, ensure_ascii=False)
    raw = f"{tenant}|{awb}|{ndr_id}|{action}|{canonical}"
    return "ndr-" + hashlib.sha256(raw.encode()).hexdigest()[:40]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _blocks(op: WritebackOp) -> bool:
    return op.status in BLOCKING or (op.status == "rejected" and op.attempts > 1)


def _fresh_op(session: Session, key: str) -> WritebackOp | None:
    return session.exec(select(WritebackOp).where(WritebackOp.idempotency_key == key).execution_options(populate_existing=True)).first()


def _fresh_op_by_id(session: Session, op_id: int) -> WritebackOp | None:
    return session.exec(select(WritebackOp).where(WritebackOp.id == op_id).execution_options(populate_existing=True)).first()


def _landed(action: str, payload: dict, shipment: dict) -> bool:
    landed = adapter.write_landed(action, payload, shipment)
    if action == "reattempt":
        # A stale next_attempt from an earlier NDR is not our booking (R2-13).
        landed = landed and adapter.existing_reattempt(shipment) is not None
    return landed


def _blocked(session: Session, shipment: Shipment, payload: dict, conversation_id: str | None, reason: str, detail: dict, op_id: int | None) -> WritebackResult:
    add_event(session, shipment.id, "writeback_blocked", {"action": "reattempt", "payload": payload, "reason": reason, **detail}, conversation_id)
    session.commit()
    log.info("writeback blocked op=%s action=reattempt reason=%s", op_id, reason)
    return WritebackResult("duplicate_blocked", op_id, error="A different re-attempt is already booked or in progress for this NDR")


# ---------------------------------------------------------------- execute

def execute(
    session: Session,
    client: TmsClient,
    shipment: Shipment,
    action: str,
    payload: dict,
    *,
    conversation_id: str | None = None,
    deadline: Deadline | None = None,
) -> WritebackResult:
    """Write one intent to the TMS, at most once, inside `deadline`
    (default Deadline(WRITE_DEADLINE_S)), following the C1.2 order.

    - The shipment-lock wait counts against the deadline. On a lock timeout the result
      is `unconfirmed`: no op row is created or changed (except a new `opt_out` intent,
      stored `pending` for the retry job), no TMS call is made, and a
      `writeback_unconfirmed` event with reason `shipment_lock_timeout` is added.
    - An existing op for this key that is not final (`pending`, `failed`) is re-sent
      under the same Idempotency-Key, inside this deadline, as one execution (R-01 N1).
    - If the deadline runs out before the outcome is known (after the mandatory
      read-back), the result is `unconfirmed` and the op stays resumable.
    - Never raises (H2): an unexpected error is `unconfirmed`, `landed="unknown"`.
    """
    deadline = deadline or Deadline(get_settings().write_deadline_s)
    if action == "address" and not payload.get("city"):
        payload = {**payload, "city": shipment.address_city}  # the TMS address write always carries city
    payload = normalize_payload(action, payload)
    key = idempotency_key(shipment.tenant, shipment.awb, shipment.ndr_id, action, payload)
    ndr_id = shipment.ndr_id
    try:
        session.commit()  # no SQLite write transaction is held while waiting for the lock
        with shipment_lock(shipment.tenant, shipment.awb, timeout=deadline.remaining()):
            try:
                return _execute_locked(session, client, shipment, action, payload, key, ndr_id, conversation_id, deadline)
            except Exception as e:  # H2: nothing escapes
                return _internal_error(session, shipment, action, payload, key, conversation_id, deadline, e)
    except LockBusy:
        try:
            return _lock_timeout(session, shipment, action, payload, key, ndr_id, conversation_id, deadline)
        except Exception as e:  # H2
            return _internal_error(session, shipment, action, payload, key, conversation_id, deadline, e)
    except Exception as e:  # H2: e.g. the first commit
        return _internal_error(session, shipment, action, payload, key, conversation_id, deadline, e)


def _internal_error(session: Session, shipment: Shipment, action: str, payload: dict, key: str,
                    conversation_id: str | None, deadline: Deadline, e: BaseException) -> WritebackResult:
    """H2/M1: log type + frames (never the message), roll back, keep the op resumable and
    report `unconfirmed` with `landed="unknown"`. Recording the event is best effort."""
    eid = new_error_id()
    log.error("writeback unexpected error error_id=%s action=%s %s", eid, action, describe(e))
    try:
        session.rollback()
    except Exception:  # noqa: BLE001
        pass
    op_id: int | None = None
    try:
        op = _fresh_op(session, key)
        if op is not None:
            op_id = op.id
            if op.status in DONE:  # committed before the error: the write is known to have landed
                return WritebackResult(op.status, op.id, json.loads(op.response_json or "{}"))
            if op.status not in FINAL:
                op.last_error = f"internal error {eid}: {type(e).__name__}"
                op.next_retry_at = _retry_at(op)
                op.updated_at = _now()
                session.add(op)
        add_event(session, shipment.id, "writeback_unconfirmed", {
            "action": action, "payload": payload, "idempotency_key": key, "attempts": op.attempts if op else 0,
            "error": f"internal error {eid}", "deadline_s": deadline.seconds, "reason": "internal_error",
            "op_id": op_id, "landed": "unknown", "error_id": eid,
        }, conversation_id)
        session.commit()
    except Exception as e2:  # noqa: BLE001
        log.error("writeback could not record error_id=%s %s", eid, describe(e2))
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass
    return WritebackResult("unconfirmed", op_id, error=f"internal error {eid}", landed="unknown")


def _lock_timeout(session: Session, shipment: Shipment, action: str, payload: dict, key: str, ndr_id: str,
                  conversation_id: str | None, deadline: Deadline) -> WritebackResult:
    """C1.2 step 3: nothing reached the TMS in this call, and an existing op row is not
    changed (R-01 N2: `next_retry_at` stays as it was).

    H3: a STOP must still reach the TMS, so a *new* `opt_out` intent is stored `pending`
    (with a retry time) for the retry job; `opt_out` has no slot to conflict with.
    M6: `landed` is "unknown" when an existing op was already sent (`attempts > 0`)."""
    op = _fresh_op(session, key)
    created = False
    if op is None and action == "opt_out":
        new = WritebackOp(shipment_id=shipment.id, ndr_id=ndr_id, conversation_id=conversation_id, action=action,
                          payload_json=json.dumps(payload, ensure_ascii=False), idempotency_key=key,
                          next_retry_at=_now() + timedelta(seconds=RETRY_BASE_S))
        session.add(new)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            op = _fresh_op(session, key)
        else:
            op, created = new, True
            add_event(session, shipment.id, "writeback_requested", {"action": action, "payload": payload, "idempotency_key": key}, conversation_id)
    op_id = op.id if op else None
    landed = "unknown" if op is not None and op.attempts > 0 else "no"
    error = "another write for this shipment is still in progress"
    detail = {
        "action": action, "payload": payload, "idempotency_key": key, "attempts": op.attempts if op else 0,
        "error": error, "deadline_s": deadline.seconds, "reason": "shipment_lock_timeout", "op_id": op_id, "landed": landed,
    }
    if created:
        detail["op_created"] = True
    add_event(session, shipment.id, "writeback_unconfirmed", detail, conversation_id)
    session.commit()
    log.warning("writeback op=%s action=%s status=unconfirmed reason=shipment_lock_timeout created=%s", op_id, action, created)
    return WritebackResult("unconfirmed", op_id, error=error, landed=landed)


def _execute_locked(session: Session, client: TmsClient, shipment: Shipment, action: str, payload: dict, key: str,
                    ndr_id: str, conversation_id: str | None, deadline: Deadline) -> WritebackResult:
    op = _fresh_op(session, key)
    if op and op.status in DONE:
        return WritebackResult(op.status, op.id, json.loads(op.response_json or "{}"))

    if action == "reattempt":
        # F1b: our own outbox, read fresh (another thread may have just committed).
        others = session.exec(
            select(WritebackOp).where(
                WritebackOp.shipment_id == shipment.id,
                WritebackOp.ndr_id == ndr_id,
                WritebackOp.action == "reattempt",
                WritebackOp.idempotency_key != key,
            ).execution_options(populate_existing=True)
        ).all()
        other = next((o for o in others if _blocks(o)), None)
        if other:
            return _blocked(session, shipment, payload, conversation_id, "reattempt_already_booked", {"existing_op": other.id, "existing_status": other.status}, other.id)

    def ensure_op() -> WritebackOp:
        nonlocal op
        if op:
            return op
        new = WritebackOp(shipment_id=shipment.id, ndr_id=ndr_id, conversation_id=conversation_id, action=action, payload_json=json.dumps(payload, ensure_ascii=False), idempotency_key=key)
        session.add(new)
        try:
            session.flush()
        except IntegrityError:
            # Same intent inserted concurrently (another process): continue with that row.
            session.rollback()
            op = _fresh_op(session, key)
            if op is None:  # L2: an explicit error, not an assert (asserts vanish under -O)
                raise RuntimeError("intent insert conflicted but no row exists for the key")
            return op
        add_event(session, shipment.id, "writeback_requested", {"action": action, "payload": payload, "idempotency_key": key}, conversation_id)
        op = new
        return op

    if action == "reattempt":
        # F1c: the TMS's own view (a read, before the intent row). Our own earlier attempt,
        # if it landed, matches this payload, so it never blocks its own retry.
        try:
            current = client.get_shipment(shipment.awb, deadline=deadline, headroom=0)
        except Exception as e:  # TmsError, or anything unexpected: fail closed, never escape
            if not isinstance(e, TmsError):
                log.error("writeback pre-check unexpected error action=%s %s", action, describe(e))
            op = ensure_op()
            if op.status in DONE:
                return WritebackResult(op.status, op.id, json.loads(op.response_json or "{}"))
            landed = "unknown" if op.attempts > 0 else "no"
            if isinstance(e, TmsError) and e.deadline_exceeded:
                # D10: out of time before the guard could answer. Nothing new was sent; the op
                # (pending if new) blocks a different slot and stays resumable.
                op.last_error = f"pre-check: {e}"
                return _unconfirmed(session, shipment, op, action, payload, key, conversation_id, deadline,
                                    "could not check the shipment before the write deadline", landed, getattr(e, "code", None))
            op.status = "failed"  # resumable under the same key; blocks a different slot meanwhile
            op.last_error = f"pre-check: {e}" if isinstance(e, TmsError) else f"pre-check: {type(e).__name__}"
            return _finish(session, shipment, op, action, payload, key, WritebackResult("failed", op.id, error="could not check the shipment for an existing re-attempt", landed=landed), conversation_id, getattr(e, "code", None))
        existing = adapter.existing_reattempt(current)
        if existing:
            if adapter.write_landed(action, payload, current):
                op = ensure_op()
                op.status = "verified"
                op.response_json = json.dumps({"verified_from": "pre_check"})
                return _finish(session, shipment, op, action, payload, key, WritebackResult("verified", op.id, {"verified_from": "pre_check"}), conversation_id)
            if op:
                # This intent can no longer be written: stop retrying it. The TMS booking keeps blocking.
                op.status = "rejected"
                op.last_error = "a different re-attempt is booked in the TMS"
                op.next_retry_at = None
                op.updated_at = _now()
                session.add(op)
            return _blocked(session, shipment, payload, conversation_id, "tms_has_reattempt",
                            {"existing_op": None, "tms_booking": {k: existing[k] for k in ("date", "slot", "count", "source")}}, op.id if op else None)

    op = ensure_op()
    if op.status in DONE:
        return WritebackResult(op.status, op.id, json.loads(op.response_json or "{}"))
    return _dispatch(session, client, shipment, op, action, payload, key, conversation_id, deadline)


def _probe(client: TmsClient, awb: str, action: str, payload: dict, deadline: Deadline) -> Callable[[int], None]:
    """R-04 F3: between write attempts whose outcome is unknown, one quick read (no retries,
    at most one write-attempt timeout, never touching the read-back reserve). If the write
    is visible, raise WriteLanded so the loop stops at once instead of re-sending until the
    deadline. A probe that fails switches probing off for the rest of this execution, so a
    failing read path does not spend the key's budget on every attempt."""
    s = get_settings()
    off = [False]

    def probe(attempts: int) -> None:
        avail = deadline.remaining() - s.readback_reserve_s
        if off[0] or avail <= 0.05:
            return
        try:
            current = client.get_shipment(awb, deadline=Deadline(min(s.tms_write_attempt_timeout_s, avail)), headroom=0, max_retries=0)
        except TmsError:
            off[0] = True
            return  # unknown: the client re-sends under the same key
        if _landed(action, payload, current):
            raise WriteLanded(attempts)

    return probe


def _dispatch(session: Session, client: TmsClient, shipment: Shipment, op: WritebackOp, action: str, payload: dict, key: str,
              conversation_id: str | None, deadline: Deadline) -> WritebackResult:
    uncertain_before = op.attempts > 0  # an earlier execute() sent this key without a clean answer
    # C8.5 demo chaos: resolved once per execution, before the commit (no read transaction is held
    # across the TMS call). Only demo conversations; never eval ones, whatever key they use. Both
    # ids: an eval conversation can re-use an op a demo conversation created (R-07 F3). Never in the
    # retry job, which knows only the conversation that created the op (R-08 L3).
    try:
        chaos_on = not _RESUMING.get() and chaos.applies(session, conversation_id) and chaos.applies(session, op.conversation_id)
    except Exception as e:  # noqa: BLE001  chaos must never break a real write
        log.warning("writeback chaos check failed op=%s %s", op.id, describe(e))
        chaos_on = False
    op.attempts += 1  # dispatched: survives a crash mid-request
    op.executions += 1  # one execution, however many HTTP attempts it makes (R-01 N1)
    op.updated_at = _now()
    session.add(op)
    session.commit()  # intent (and dispatch mark) durable before we write to the TMS

    extra: dict = {}
    code: str | None = None
    result: WritebackResult | None = None
    resp = None
    verify: tuple[str, TmsError] | None = None  # (not_landed status, write error): read back after the except block
    try:
        resp = client.write(action, shipment.awb, payload, key, deadline=deadline,
                            between_attempts=_probe(client, shipment.awb, action, payload, deadline))
    except WriteLanded as wl:
        op.attempts += max(wl.attempts, 1) - 1
        op.status = "verified"
        op.response_json = json.dumps({"verified_from": "interim_read"})
        result = WritebackResult("verified", op.id, {"verified_from": "interim_read"})
    except TmsError as e:
        code = e.code
        op.last_error = f"{e} {json.dumps(e.body)[:300]}"
        if e.deadline_exceeded and e.attempts == 0:
            # M6: no request left in this execution (no limiter slot or no time): undo the
            # dispatch mark so `attempts`/`executions` count only what was really sent.
            op.attempts -= 1
            op.executions -= 1
            if not uncertain_before:
                result = WritebackResult("unconfirmed", op.id, error="no write attempt fitted in the deadline", landed="no")
            else:
                verify = ("failed", e)
        else:
            op.attempts += max(e.attempts, 1) - 1
            uncertain = e.uncertain or uncertain_before
            if e.deadline_exceeded or e.retryable or e.status is None or e.status < 400:
                verify = ("failed", e)
            elif e.status in CONFIG_STATUSES or not e.code:
                op.status = "failed"
                op.last_error = f"config/auth: TMS {e.status} {e.code or 'no error code'}"
                log.error("writeback config/auth failure op=%s action=%s status=%s code=%s", op.id, action, e.status, e.code)
                result = WritebackResult("failed", op.id, e.body, op.last_error, landed="unknown" if uncertain else "no")
            elif e.status == 409:
                verify = ("failed", e)
            elif uncertain:
                verify = ("rejected", e)
            else:
                op.status = "rejected"
                result = WritebackResult("rejected", op.id, e.body, str(e))
    else:
        op.attempts += resp.attempts - 1
        if chaos_on and chaos.drop():
            # C8.5: the TMS took the write but we "lost" its response. Recover as for a real lost
            # response: interim read-back, then a re-send under the same Idempotency-Key.
            extra["chaos_lost_response"] = True
            log.info("writeback chaos: response dropped op=%s action=%s", op.id, action)
            resp, result, code = _after_lost_response(client, shipment, op, action, payload, key, deadline)
    if result is None and resp is not None:
        if adapter.is_write_summary(resp.body) and not adapter.write_landed(action, payload, resp.body):
            # H1 (R2-10): a 2xx whose own summary does not show the write is not success on its
            # face: read the shipment back inside this deadline.
            extra["summary_mismatch"] = True
            log.warning("writeback summary mismatch op=%s action=%s", op.id, action)
            result = _confirm_summary(client, shipment, action, payload, op, resp.body, resp.replayed, deadline)
        else:
            op.status = "succeeded"
            op.response_json = json.dumps(resp.body, ensure_ascii=False)
            result = WritebackResult("succeeded", op.id, resp.body, replayed=resp.replayed)
    # H2: the read-back runs outside the except clause; a non-TmsError raised here reaches
    # execute()'s guard, which reports `unconfirmed` and keeps the op resumable.
    if verify is not None:
        result = _verify(client, shipment, action, payload, op, not_landed=verify[0], write_err=verify[1],
                         deadline=deadline, uncertain_before=uncertain_before)
    assert result is not None
    if result.status == "unconfirmed":
        reason = "summary_mismatch" if extra.get("summary_mismatch") else "deadline"
        return _unconfirmed(session, shipment, op, action, payload, key, conversation_id, deadline, result.error or "",
                            result.landed or "unknown", code, reason=reason, extra=extra)
    return _finish(session, shipment, op, action, payload, key, result, conversation_id, code, extra)


def _after_lost_response(client: TmsClient, shipment: Shipment, op: WritebackOp, action: str, payload: dict, key: str,
                         deadline: Deadline):
    """C8.5: the path after an (injected) lost 2xx. Returns (response, result, error code): a
    response from the same-key re-send for the caller's normal 2xx handling, or a final result."""
    try:
        _probe(client, shipment.awb, action, payload, deadline)(op.attempts)
    except WriteLanded:
        op.status = "verified"
        op.response_json = json.dumps({"verified_from": "interim_read"})
        return None, WritebackResult("verified", op.id, {"verified_from": "interim_read"}), None
    op.attempts += 1
    try:
        resp = client.write(action, shipment.awb, payload, key, deadline=deadline,
                            between_attempts=_probe(client, shipment.awb, action, payload, deadline))
    except WriteLanded as wl:
        op.attempts += max(wl.attempts, 1) - 1
        op.status = "verified"
        op.response_json = json.dumps({"verified_from": "interim_read"})
        return None, WritebackResult("verified", op.id, {"verified_from": "interim_read"}), None
    except TmsError as e:
        op.attempts += max(e.attempts, 1) - 1
        op.last_error = f"{e} {json.dumps(e.body)[:300]}"
        # The first attempt landed (its response was dropped): the outcome is uncertain, read back.
        return None, _verify(client, shipment, action, payload, op, not_landed="failed", write_err=e,
                             deadline=deadline, uncertain_before=True), e.code
    op.attempts += resp.attempts - 1
    return resp, None, None


def _retry_at(op: WritebackOp) -> datetime:
    return _now() + timedelta(seconds=min(RETRY_MAX_S, RETRY_BASE_S * 2 ** max(0, op.executions - 1)))


def _unconfirmed(session: Session, shipment: Shipment, op: WritebackOp, action: str, payload: dict, key: str,
                 conversation_id: str | None, deadline: Deadline, error: str, landed: str, code: str | None,
                 reason: str = "deadline", extra: dict | None = None) -> WritebackResult:
    """D10: the outcome is not known (deadline, or a 2xx summary the read-back could not
    confirm). The op keeps its status (`pending` for a new intent) and is resumable under
    the same key."""
    result = WritebackResult("unconfirmed", op.id, error=error, landed=landed)
    return _finish(session, shipment, op, action, payload, key, result, conversation_id, code,
                   {**(extra or {}), "deadline_s": deadline.seconds, "reason": reason, "op_id": op.id})


def is_unsent(op: WritebackOp) -> bool:
    """R-04 N1: the op's last result was `landed="no"` (nothing reached the TMS)."""
    return (op.last_error or "").startswith(NOT_SENT)


def _not_unsent():
    """SQL filter: ops not marked `landed="no"` (a NULL last_error is not marked)."""
    return or_(WritebackOp.last_error.is_(None), ~WritebackOp.last_error.startswith(NOT_SENT))  # type: ignore[union-attr]


def _mark_unsent(op: WritebackOp, unsent: bool, error: str | None) -> None:
    """Set or clear the NOT_SENT marker on last_error after a failed/unconfirmed execution."""
    current = op.last_error or ""
    if unsent:
        if not current.startswith(NOT_SENT):
            op.last_error = NOT_SENT + (current or error or "nothing reached the TMS")
    elif current.startswith(NOT_SENT):
        op.last_error = current[len(NOT_SENT):] or None


def _finish(session: Session, shipment: Shipment, op: WritebackOp, action: str, payload: dict, key: str, result: WritebackResult,
            conversation_id: str | None, code: str | None = None, extra: dict | None = None) -> WritebackResult:
    op.updated_at = _now()
    # The retry job picks up `failed` and `unconfirmed` executions after a backoff (C3.4),
    # except one that never reached the TMS (R-04 N1): only the customer's own "yes" (execute
    # again under the same key) re-sends it. Opt-out is the exception: it is the customer's STOP,
    # has no slot to double-book, and must reach the TMS (H3).
    retryable = result.status in ("failed", "unconfirmed")
    unsent = retryable and result.landed == "no" and action != "opt_out"
    if retryable:
        _mark_unsent(op, unsent, result.error)
    op.next_retry_at = _retry_at(op) if retryable and not unsent else None
    detail = {"action": action, "payload": payload, "idempotency_key": key, "attempts": op.attempts, "error": result.error, **(extra or {})}
    if result.replayed:
        detail["replayed"] = True
    if result.ok and _RESUMING.get():
        detail["via"] = "retry"
    if result.status in ("failed", "unconfirmed"):
        detail["landed"] = result.landed or "unknown"
    add_event(session, shipment.id, f"writeback_{result.status}", detail, conversation_id)
    if result.ok:
        # Mirror the real TMS (FINDINGS #4): only re-attempt and RTO change the shipment status;
        # address, prepaid and opt-out leave it as it was. Prepaid makes payment_mode PREPAID_PENDING.
        if action == "reattempt":
            shipment.tms_status = "REATTEMPT_SCHEDULED"
        elif action == "rto":
            shipment.tms_status = "RTO_CONFIRMED"
        elif action == "prepaid":
            shipment.payment_mode = "PREPAID_PENDING"
        session.add(shipment)
    else:
        log.warning("writeback op=%s action=%s status=%s attempts=%d code=%s", op.id, action, result.status, op.attempts, code)
    session.add(op)
    session.commit()
    return result


def _confirm_summary(client: TmsClient, shipment: Shipment, action: str, payload: dict, op: WritebackOp, body: dict,
                     replayed: bool, deadline: Deadline) -> WritebackResult:
    """H1: a 2xx whose summary lacks the write. `verified` only if the read-back shows it;
    otherwise `unconfirmed` with `landed="unknown"` (op status unchanged, resumable)."""
    try:
        current = client.get_shipment(shipment.awb, deadline=deadline, headroom=0, max_retries=READBACK_MAX_RETRIES)
    except TmsError as e:
        op.last_error = f"2xx summary without the write; read-back: {e}"
        return WritebackResult("unconfirmed", op.id, body, "2xx without the write in its summary; read-back failed", landed="unknown")
    if _landed(action, payload, current):
        op.status = "verified"
        op.response_json = json.dumps({"verified_from": "read_back", "summary_mismatch": True})
        return WritebackResult("verified", op.id, {"verified_from": "read_back"}, replayed=replayed)
    op.last_error = "2xx summary without the write; read-back: not visible"
    return WritebackResult("unconfirmed", op.id, body, "2xx without the write in its summary or on read-back", landed="unknown")


def _verify(client: TmsClient, shipment: Shipment, action: str, payload: dict, op: WritebackOp, not_landed: str,
            write_err: TmsError, deadline: Deadline, uncertain_before: bool = False) -> WritebackResult:
    """Read the shipment back, on whatever time the deadline has left (at least the
    read-back reserve when the write loop stopped for the deadline). The read-back GET is
    not counted in op.attempts (write attempts only).

    When the write loop ran out of time, or the read-back itself does, an outcome that is
    not visibly landed is `unconfirmed` (op status unchanged), never `failed`/`rejected`."""
    timed_out = write_err.deadline_exceeded
    try:
        current = client.get_shipment(shipment.awb, deadline=deadline, headroom=0, max_retries=READBACK_MAX_RETRIES)
    except TmsError as e:
        op.last_error = f"write: {write_err}; read-back: {e}"
        if timed_out or e.deadline_exceeded:
            return WritebackResult("unconfirmed", op.id, error="write outcome unknown at the deadline", landed="unknown")
        op.status = "failed"
        return WritebackResult("failed", op.id, error="write outcome unknown and read-back failed", landed="unknown")
    if _landed(action, payload, current):
        op.status = "verified"
        op.response_json = json.dumps({"verified_from": "read_back"})
        return WritebackResult("verified", op.id, {"verified_from": "read_back"})
    op.last_error = f"write: {write_err}; read-back: not visible"
    if timed_out:
        sent = write_err.attempts > 0 or uncertain_before
        return WritebackResult("unconfirmed", op.id, error="write not confirmed before the deadline", landed="unknown" if sent else "no")
    op.status = not_landed
    if not_landed == "rejected":
        return WritebackResult("rejected", op.id, write_err.body, f"{write_err} (not visible on read-back)")
    return WritebackResult(not_landed, op.id, write_err.body, f"{write_err} (not visible on read-back)", landed="no" if not (write_err.retryable or write_err.status == 409) else "unknown")


# ---------------------------------------------------------------- resume (B-05, C3.4)

def resume(session: Session, client: TmsClient, op: WritebackOp, *, now: datetime | None = None,
           deadline: Deadline | None = None, lock_timeout: float | None = None) -> WritebackResult:
    """Retry one existing op: the only way an op is resumed (C1.3 rule 14; the retry job calls it).

    - Uses the op's own `ndr_id`, `action`, stored payload and Idempotency-Key; never
      recomputes them from the shipment's current NDR.
    - Takes the shipment lock (wait = `lock_timeout`, default the deadline's time left) and
      follows the C1.2 order, inside `deadline` (default Deadline(WRITE_DEADLINE_S)).
    - A `reattempt` whose slot is no longer bookable at `now`, or any op (except `opt_out`)
      whose NDR was superseded, is read back only and never re-written: `verified` if it
      landed, otherwise a give-up with reason `slot_expired` / `superseded_ndr`.
    - Lock busy: `unconfirmed` with error LOCK_BUSY, nothing recorded or sent.
    - Never raises (H2)."""
    now = now or _now()
    deadline = deadline or Deadline(get_settings().write_deadline_s)
    op_id, action, key = op.id, op.action, op.idempotency_key
    payload = json.loads(op.payload_json or "{}")
    shipment = session.get(Shipment, op.shipment_id)
    if shipment is None:
        return WritebackResult("failed", op_id, error="the op's shipment no longer exists", landed="unknown")
    token = _RESUMING.set(True)
    try:
        return _resume(session, client, op, shipment, op_id, action, key, payload, now, deadline, lock_timeout)
    finally:
        _RESUMING.reset(token)


def _resume(session: Session, client: TmsClient, op: WritebackOp, shipment: Shipment, op_id: int, action: str, key: str,
            payload: dict, now: datetime, deadline: Deadline, lock_timeout: float | None) -> WritebackResult:
    try:
        session.commit()
        wait = deadline.remaining() if lock_timeout is None else lock_timeout
        with shipment_lock(shipment.tenant, shipment.awb, timeout=wait):
            try:
                return _resume_locked(session, client, shipment, op_id, now, deadline)
            except Exception as e:  # H2
                return _internal_error(session, shipment, action, payload, key, op.conversation_id, deadline, e)
    except LockBusy:
        return WritebackResult("unconfirmed", op_id, error=LOCK_BUSY, landed="unknown" if op.attempts > 0 else "no")
    except Exception as e:  # H2
        return _internal_error(session, shipment, action, payload, key, op.conversation_id, deadline, e)


def _slot_still_ok(payload: dict, now: datetime) -> bool:
    from app.agent import slots  # lazy: keeps the outbox importable without the agent package

    try:
        d = date.fromisoformat(str(payload.get("date")))
    except (TypeError, ValueError):
        return False
    return slots.check(d, payload.get("slot"), now) == "ok"


def _resume_locked(session: Session, client: TmsClient, shipment: Shipment, op_id: int, now: datetime,
                   deadline: Deadline) -> WritebackResult:
    op = _fresh_op_by_id(session, op_id)
    if op is None:
        return WritebackResult("failed", op_id, error="op not found", landed="unknown")
    if op.status in FINAL:
        return WritebackResult(op.status, op.id, json.loads(op.response_json or "{}"))
    payload = json.loads(op.payload_json or "{}")
    reason = None
    if op.action != "opt_out" and op.ndr_id != shipment.ndr_id:
        reason = "superseded_ndr"
    elif op.action == "reattempt" and not _slot_still_ok(payload, now):
        reason = "slot_expired"
    if reason:
        return _read_back_only(session, client, shipment, op, payload, reason, deadline)
    res = _execute_locked(session, client, shipment, op.action, payload, op.idempotency_key, op.ndr_id, op.conversation_id, deadline)
    if res.status == "duplicate_blocked":
        # Another booking for this NDR exists (local op or TMS): this intent can never be written.
        again = _fresh_op_by_id(session, op_id)
        if again is not None and again.status not in FINAL:
            again.status = "rejected"
            again.last_error = "a different re-attempt is booked for this NDR"
            again.next_retry_at = None
            again.updated_at = _now()
            session.add(again)
            session.commit()
    return res


def _read_back_only(session: Session, client: TmsClient, shipment: Shipment, op: WritebackOp, payload: dict, reason: str,
                    deadline: Deadline) -> WritebackResult:
    try:
        current = client.get_shipment(shipment.awb, deadline=deadline, headroom=0, max_retries=READBACK_MAX_RETRIES)
    except TmsError as e:
        return give_up(session, op, reason, landed="unknown", error=f"read-back: {e}")
    if _landed(op.action, payload, current):
        op.status = "verified"
        op.response_json = json.dumps({"verified_from": "read_back"})
        return _finish(session, shipment, op, op.action, payload, op.idempotency_key,
                       WritebackResult("verified", op.id, {"verified_from": "read_back"}), op.conversation_id)
    return give_up(session, op, reason, landed="no")


def give_up(session: Session, op: WritebackOp, reason: str, *, landed: str = "unknown", error: str | None = None) -> WritebackResult:
    """C3.4 give-up: status `failed`, `next_retry_at` null, a `writeback_gave_up` event."""
    op.status = "failed"
    op.next_retry_at = None
    op.updated_at = _now()
    op.last_error = f"gave up: {reason}" + (f"; {error}" if error else "")
    session.add(op)
    add_event(session, op.shipment_id, "writeback_gave_up", {
        "action": op.action, "idempotency_key": op.idempotency_key, "op_id": op.id, "executions": op.executions,
        "reason": reason, "landed": landed,
    }, op.conversation_id)
    session.commit()
    log.warning("writeback gave up op=%s action=%s reason=%s executions=%d", op.id, op.action, reason, op.executions)
    return WritebackResult("failed", op.id, error=f"gave up: {reason}", landed=landed)


def cancel_unsent(session: Session, shipment: Shipment, *, reason: str) -> int | bool:
    """R-04 N1: mark every op for the shipment's current NDR whose last result was
    `landed="no"` (never reached the TMS) and which is still `pending`/`failed` as `rejected`
    (`next_retry_at` null, `last_error` = reason, a `writeback_cancelled` event), so nothing the
    customer did not confirm is booked later. Ops that may have been sent (`landed="unknown"`)
    and `opt_out` ops are left alone (lead decision: they stay retryable).

    Commits the caller's session first, then takes the shipment lock for at most
    CANCEL_LOCK_TIMEOUT_S. Returns the number of ops cancelled, or **False** when the lock was
    busy (nothing changed; check with `is False`, since 0 == False)."""
    session.commit()  # no SQLite write transaction is held while waiting for the lock
    try:
        with shipment_lock(shipment.tenant, shipment.awb, timeout=CANCEL_LOCK_TIMEOUT_S):
            ops = session.exec(select(WritebackOp).where(
                WritebackOp.shipment_id == shipment.id,
                WritebackOp.ndr_id == shipment.ndr_id,
                WritebackOp.status.in_(["pending", "failed"]),  # type: ignore[attr-defined]
                WritebackOp.action != "opt_out",
            ).execution_options(populate_existing=True)).all()
            n = 0
            for op in ops:
                if not is_unsent(op):
                    continue
                op.status = "rejected"
                op.next_retry_at = None
                op.last_error = reason
                op.updated_at = _now()
                session.add(op)
                add_event(session, op.shipment_id, "writeback_cancelled", {
                    "action": op.action, "idempotency_key": op.idempotency_key, "op_id": op.id,
                    "reason": reason, "landed": "no",
                }, op.conversation_id)
                n += 1
            session.commit()
            if n:
                log.info("writeback cancelled unsent ops=%d reason=%s", n, reason)
            return n
    except LockBusy:
        log.warning("writeback cancel_unsent shipment lock busy reason=%s", reason)
        return False


# ---------------------------------------------------------------- retry job (B-05, C2.4, C3.4)

def _strikes(session: Session, op: WritebackOp) -> int:
    """Unsuccessful outcomes recorded for this op (failed/unconfirmed events under its key).
    Counts executions that never reached the HTTP write too (e.g. a failing pre-check), which
    `executions` does not."""
    rows = session.exec(select(TimelineEvent.id).where(
        TimelineEvent.shipment_id == op.shipment_id,
        TimelineEvent.type.in_(["writeback_failed", "writeback_unconfirmed"]),  # type: ignore[attr-defined]
        TimelineEvent.detail_json.contains(op.idempotency_key),  # type: ignore[attr-defined]
    )).all()
    return len(rows)


def _default_client(op: WritebackOp, conv: Conversation | None) -> TmsClient | None:
    """The op's own key: the organiser key of its eval conversation (D9), else TMS_API_KEY."""
    if conv is not None and conv.channel == "eval":
        key = conv.tms_api_key
    else:
        key = get_settings().tms_api_key
    return get_client(key) if key else None


def due_ops(session: Session, now: datetime, limit: int, op_ids: list[int] | None = None) -> list[WritebackOp]:
    """C3.4 selection: `failed`/`pending` with next_retry_at <= now, plus `pending` with no
    schedule whose last update is older than 2 x WRITE_DEADLINE_S (the process died mid-write).
    Ops in flight have a fresh updated_at and are skipped. Never an op whose last result was
    `landed="no"` (R-04 N1: only the customer's own "yes" re-sends it)."""
    stale = now - timedelta(seconds=2 * get_settings().write_deadline_s)
    q = select(WritebackOp).where(or_(
        and_(WritebackOp.status.in_(["failed", "pending"]), WritebackOp.next_retry_at.is_not(None), WritebackOp.next_retry_at <= now),  # type: ignore[attr-defined, union-attr]
        and_(WritebackOp.status == "pending", WritebackOp.next_retry_at.is_(None), WritebackOp.updated_at < stale),  # type: ignore[attr-defined, union-attr]
    ), _not_unsent())
    if op_ids is not None:
        q = q.where(WritebackOp.id.in_(op_ids))  # type: ignore[union-attr]
    q = q.order_by(WritebackOp.id).limit(limit).execution_options(populate_existing=True)
    return list(session.exec(q).all())


def retry_failed(session: Session, *, now: datetime | None = None,
                 client_for: Callable[[WritebackOp, Shipment], TmsClient | None] | None = None,
                 limit: int | None = None, op_ids: list[int] | None = None) -> dict:
    """One retry-job pass. Returns counts: selected, ok, failed (still failing), gave_up,
    busy (shipment or conversation lock held), skipped (no key/client), errors, reconciled.

    Per op, in order: D9 window for organiser keys -> retry cap -> client -> resume() with
    the shipment lock at timeout 0 -> on `ok`, the conversation outcome (C3.6) under
    conversation_lock(timeout=0). Then a reconcile pass for `ok` ops whose conversation was
    busy earlier. One op's error never stops the pass. `op_ids` restricts the pass (tests)."""
    cfg = get_settings()
    now = now or _now()
    stats = {"selected": 0, "ok": 0, "failed": 0, "gave_up": 0, "busy": 0, "skipped": 0, "errors": 0, "reconciled": 0}
    ops = due_ops(session, now, limit or cfg.retry_batch, op_ids)
    stats["selected"] = len(ops)
    handled: set[int] = set()  # the hook already had its turn for these in this pass
    for op in ops:
        op_id = op.id
        handled.add(op_id)
        try:
            stats[_retry_one(session, op, now, client_for, cfg)] += 1
        except Exception as e:  # noqa: BLE001
            stats["errors"] += 1
            try:
                session.rollback()
            except Exception:  # noqa: BLE001
                pass
            log.error("retry error op=%s error_id=%s %s", op_id, new_error_id(), describe(e))
    try:
        stats["reconciled"] = reconcile_conversations(session, now, op_ids=op_ids, exclude=handled)
    except Exception as e:  # noqa: BLE001
        stats["errors"] += 1
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass
        log.error("retry reconcile error error_id=%s %s", new_error_id(), describe(e))
    return stats


def _retry_one(session: Session, op: WritebackOp, now: datetime, client_for, cfg) -> str:
    if is_unsent(op):
        # R-04 N1: never auto-retry a write that never reached the TMS (due_ops excludes it too).
        log.info("retry skip op=%s action=%s reason=not_sent", op.id, op.action)
        return "skipped"
    shipment = session.get(Shipment, op.shipment_id)
    if shipment is None:
        log.warning("retry skip op=%s reason=no_shipment", op.id)
        return "skipped"
    conv = session.get(Conversation, op.conversation_id) if op.conversation_id else None
    if conv is not None and conv.channel == "eval":
        created = op.created_at
        if created < now - timedelta(minutes=cfg.eval_key_retry_window_min):
            give_up(session, op, "eval_key_window")
            return "gave_up"
    if _strikes(session, op) >= 1 + cfg.writeback_retry_max:
        give_up(session, op, "max_retries")
        return "gave_up"
    client = client_for(op, shipment) if client_for is not None else _default_client(op, conv)
    if client is None:
        log.warning("retry skip op=%s action=%s reason=no_client", op.id, op.action)
        return "skipped"
    res = resume(session, client, op, now=now, lock_timeout=0)
    if res.error == LOCK_BUSY:
        return "busy"
    if res.ok:
        if op.conversation_id and update_conversation(session, op.conversation_id, op.id, now) == "busy":
            return "busy"  # resumed ok; the reconcile pass sets the outcome later
        return "ok"
    if res.status == "failed" and (res.error or "").startswith("gave up"):
        return "gave_up"
    return "failed"


def _retry_success_hook() -> Callable | None:
    """`app.agent.orchestrator.apply_retry_success` if it exists (R-04 N3), else None.
    Lazy import: the outbox stays importable without the agent package."""
    try:
        from app.agent import orchestrator
    except ModuleNotFoundError as e:
        if e.name not in ("app.agent", "app.agent.orchestrator"):
            raise
        return None
    fn = getattr(orchestrator, "apply_retry_success", None)
    return fn if callable(fn) else None


def update_conversation(session: Session, conversation_id: str, op_id: int, now: datetime) -> str:
    """C3.6: after an `ok` resume, set the conversation's outcome if it is null, `handoff` or
    `no_reply`. Taken only after resume() returned (shipment lock released), under
    conversation_lock(timeout=0). Returns "updated", "unchanged" or "busy"; sends nothing.

    R-04 N3: then, still under the lock, `app.agent.orchestrator.apply_retry_success(session,
    conv, op)` is called when it exists, so the conversation knows the write was booked. It
    must send nothing; it flushes and this function commits. If it raises, its changes are
    rolled back (the outcome set above is already committed) and the error is logged.
    "updated" means the outcome was set here or the hook returned True."""
    try:
        with conversation_lock(conversation_id, timeout=0):
            conv = session.exec(select(Conversation).where(Conversation.id == conversation_id).execution_options(populate_existing=True)).first()
            op = _fresh_op_by_id(session, op_id)
            if conv is None or op is None or op.status not in DONE:
                return "unchanged"
            changed = False
            if conv.outcome in RECONCILABLE_OUTCOMES:
                payload = json.loads(op.payload_json or "{}")
                conv.outcome = ACTION_OUTCOME.get(op.action, conv.outcome)
                conv.outcome_json = json.dumps({"op_id": op.id} if op.action == "opt_out" else {"action": op.action, "op_id": op.id, "payload": payload}, ensure_ascii=False)
                if conv.resolved_at is None:
                    conv.resolved_at = now
                session.add(conv)
                session.commit()
                changed = True
                log.info("retry resolved conversation=%s op=%s action=%s", conversation_id, op.id, op.action)
            if _apply_hook(session, conversation_id, op_id):
                changed = True
            return "updated" if changed else "unchanged"
    except LockBusy:
        return "busy"


def _apply_hook(session: Session, conversation_id: str, op_id: int) -> bool:
    """Call apply_retry_success (if present) on fresh rows and commit. Never raises.

    Runs under the caller's conversation lock. Before calling the hook it re-checks, on fresh
    rows, that no `retry_applied` marker exists for the op (another pass or the orchestrator may
    have written one since selection) and that the hook has not already failed
    RETRY_HOOK_MAX_FAILURES times for it (R-06 F8). A raising hook is rolled back, then a
    `retry_hook_failed` event {op_id, error_id} is committed on its own."""
    try:
        hook = _retry_success_hook()
        if hook is None:
            return False
        conv = session.exec(select(Conversation).where(Conversation.id == conversation_id).execution_options(populate_existing=True)).first()
        op = _fresh_op_by_id(session, op_id)
        if conv is None or op is None:
            return False
        if _retry_applied(session, conversation_id, op_id):
            return False
        if _hook_failures(session, conversation_id, op_id) >= RETRY_HOOK_MAX_FAILURES:
            return False
        shipment_id = op.shipment_id
    except Exception as e:  # noqa: BLE001
        log.error("retry hook lookup error conversation=%s op=%s error_id=%s %s", conversation_id, op_id, new_error_id(), describe(e))
        return False
    try:
        applied = bool(hook(session, conv, op))
        session.flush()
        if not _retry_applied(session, conversation_id, op_id):
            # The idempotent marker reconcile relies on; the real hook writes it itself.
            add_event(session, op.shipment_id, RETRY_APPLIED,
                      {"action": op.action, "op_id": op_id, "recorded": applied, "source": "outbox"}, conversation_id)
        session.commit()
        return applied
    except Exception as e:  # noqa: BLE001  the booking stands; only the conversation update failed
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass
        eid = new_error_id()
        log.error("retry hook error conversation=%s op=%s error_id=%s %s", conversation_id, op_id, eid, describe(e))
        _record_hook_failure(session, shipment_id, conversation_id, op_id, eid)
        return False


def _record_hook_failure(session: Session, shipment_id: int, conversation_id: str, op_id: int, error_id: str) -> None:
    """Commit a `retry_hook_failed` event in a new transaction. Never raises."""
    try:
        add_event(session, shipment_id, RETRY_HOOK_FAILED, {"op_id": op_id, "error_id": error_id}, conversation_id)
        session.commit()
        if _hook_failures(session, conversation_id, op_id) >= RETRY_HOOK_MAX_FAILURES:
            log.error("retry hook gave up conversation=%s op=%s failures=%d", conversation_id, op_id, RETRY_HOOK_MAX_FAILURES)
    except Exception as e:  # noqa: BLE001
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass
        log.error("retry hook failure not recorded error_id=%s %s", error_id, describe(e))


def _hook_failures(session: Session, conversation_id: str, op_id: int) -> int:
    """Number of `retry_hook_failed` events for this op in the conversation."""
    rows = session.exec(select(TimelineEvent.detail_json).where(
        TimelineEvent.conversation_id == conversation_id, TimelineEvent.type == RETRY_HOOK_FAILED)).all()
    n = 0
    for raw in rows:
        try:
            if json.loads(raw or "{}").get("op_id") == op_id:
                n += 1
        except (TypeError, ValueError, AttributeError):
            continue
    return n


def _retry_applied(session: Session, conversation_id: str, op_id: int) -> bool:
    """True when a `retry_applied` event for this op exists in the conversation."""
    rows = session.exec(select(TimelineEvent.detail_json).where(
        TimelineEvent.conversation_id == conversation_id, TimelineEvent.type == RETRY_APPLIED)).all()
    for raw in rows:
        try:
            if json.loads(raw or "{}").get("op_id") == op_id:
                return True
        except (TypeError, ValueError, AttributeError):
            continue
    return False


def _unapplied_retry_ops(session: Session, since: datetime, op_ids: list[int] | None, limit: int,
                         skip: set[int]) -> list[tuple[int, str]]:
    """`ok` ops the retry job resolved (their ok event has `via: retry`) since `since`, with a
    conversation, for which `apply_retry_success` never ran (no `retry_applied` event for the op),
    whatever the conversation's outcome now is."""
    events = session.exec(select(TimelineEvent.conversation_id, TimelineEvent.detail_json).where(
        TimelineEvent.type.in_(["writeback_succeeded", "writeback_verified"]),  # type: ignore[attr-defined]
        TimelineEvent.created_at >= since,
        TimelineEvent.conversation_id.is_not(None),  # type: ignore[union-attr]
        TimelineEvent.detail_json.contains(VIA_RETRY),  # type: ignore[attr-defined]
    ).order_by(TimelineEvent.id)).all()
    out: list[tuple[int, str]] = []
    for cid, raw in events:
        try:
            detail = json.loads(raw or "{}")
        except (TypeError, ValueError):
            continue
        if detail.get("via") != "retry" or not detail.get("idempotency_key"):
            continue
        op = session.exec(select(WritebackOp).where(WritebackOp.idempotency_key == detail["idempotency_key"])).first()
        if op is None or op.id in skip or op.status not in DONE or op.conversation_id != cid:
            continue
        if op_ids is not None and op.id not in op_ids:
            continue
        if _retry_applied(session, cid, op.id):
            continue
        if _hook_failures(session, cid, op.id) >= RETRY_HOOK_MAX_FAILURES:
            continue  # R-06 F8: the console shows it as "conversation not updated"
        skip.add(op.id)
        out.append((op.id, cid))
        if len(out) >= limit:
            break
    return out


def reconcile_conversations(session: Session, now: datetime, *, op_ids: list[int] | None = None, window_h: float = 24.0,
                            exclude: set[int] | None = None) -> int:
    """C1.2 retry-job rule, for conversations the retry job could not update at success time.

    1. `ok` ops (updated within `window_h`) whose conversation outcome is still null, `handoff` or
       `no_reply`: set the outcome, then run the hook (both in `update_conversation`).
    2. When `apply_retry_success` exists (R-04 N3 follow-up): ops the retry job resolved (`via:
       retry` on their ok event) whose conversation has no `retry_applied` event for the op, i.e.
       the hook never ran (busy and the outcome became firm meanwhile, or the hook raised). Only
       the hook runs (the outcome is not soft, so `update_conversation` leaves it). The marker
       makes this idempotent: once the hook has run for an op it is never selected again.
    `exclude`: op ids the retry job handled earlier in this pass (branch 2 waits a pass for them,
    so a raising hook is not retried twice in a row). Busy conversations wait for the next pass. Returns the count `update_conversation` reported
    as "updated"."""
    since = now - timedelta(hours=window_h)
    limit = get_settings().retry_batch
    q = (select(WritebackOp.id, WritebackOp.conversation_id)
         .join(Conversation, Conversation.id == WritebackOp.conversation_id)  # type: ignore[arg-type]
         .where(WritebackOp.status.in_(list(DONE)), WritebackOp.updated_at >= since,  # type: ignore[attr-defined]
                or_(Conversation.outcome.is_(None), Conversation.outcome.in_(["handoff", "no_reply"]))))  # type: ignore[union-attr]
    if op_ids is not None:
        q = q.where(WritebackOp.id.in_(op_ids))  # type: ignore[union-attr]
    todo = list(session.exec(q.limit(limit)).all())
    if _retry_success_hook() is not None:
        todo += _unapplied_retry_ops(session, since, op_ids, limit, {op_id for op_id, _ in todo} | set(exclude or ()))
    done = 0
    for op_id, cid in todo:
        if update_conversation(session, cid, op_id, now) == "updated":
            done += 1
    return done
