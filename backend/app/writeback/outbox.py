"""Idempotent write-back to the TMS.

1. The intent is stored in the outbox (writebackop) with a deterministic
   Idempotency-Key *before* the TMS is called, and marked dispatched (attempts
   bumped) before the request goes out, so a crash mid-request is never
   mistaken for "never sent".
2. The client retries 5xx/timeouts with the same key, so a write whose
   response was lost is deduplicated by the TMS. A 2xx with
   `idempotent-replay: true` is success. Only 2xx is success.
3. If every retry fails, we read the shipment back: `verified` if the write is
   there, otherwise `failed` (ops queue; resumable under the same key).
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
   inside execute() so every caller is covered (R2-01). Order (CONTRACTS C1.2):
   commit -> lock (wait counts against the deadline) -> fresh reads -> done
   short-circuit -> local guard -> TMS pre-check -> intent + commit -> HTTP
   (+ read-back) -> result + commit -> release. Single process only (D2).
8. D10: one execute() runs inside Deadline(WRITE_DEADLINE_S): lock wait, pre-check,
   attempts, backoff and the read-back. The client stops starting write attempts
   READBACK_RESERVE_S before the end, so a read-back always runs. Not visible by
   then -> `unconfirmed`, op left as it was (pending) and resumable under the same
   key; a lock timeout -> `unconfirmed` with nothing stored or sent.
9. An existing non-final op for the same key is re-sent under that key as one
   more execution (R-01 N1). The orchestrator never re-confirms within a
   conversation (C1.3 rule 14), so only the retry job does this in practice.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.config import get_settings
from app.locks import LockBusy, shipment_lock
from app.models import Shipment, WritebackOp
from app.timeline import add_event
from app.tms import adapter
from app.tms.client import Deadline, TmsClient, TmsError

log = logging.getLogger("writeback")

DONE = {"succeeded", "verified"}
# Re-attempt op states that block a *different* re-attempt for the same NDR (F1b).
# `rejected` blocks only when it came after the first attempt (WritebackOp.attempts > 1).
BLOCKING = {"pending", "failed", "succeeded", "verified"}
CONFIG_STATUSES = {401, 403, 404}
# Retry-job backoff after a `failed` or `unconfirmed` execution (C3.4): 30 s doubling, capped.
RETRY_BASE_S = 30
RETRY_MAX_S = 600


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
      is `unconfirmed`: no op row is created or changed, no TMS call is made, and a
      `writeback_unconfirmed` event with reason `shipment_lock_timeout` is added.
    - An existing op for this key that is not final (`pending`, `failed`) is re-sent
      under the same Idempotency-Key, inside this deadline, as one execution (R-01 N1).
    - If the deadline runs out before the outcome is known (after the mandatory
      read-back), the result is `unconfirmed` and the op stays resumable.
    """
    deadline = deadline or Deadline(get_settings().write_deadline_s)
    if action == "address" and not payload.get("city"):
        payload = {**payload, "city": shipment.address_city}  # the TMS address write always carries city
    payload = normalize_payload(action, payload)
    key = idempotency_key(shipment.tenant, shipment.awb, shipment.ndr_id, action, payload)
    session.commit()  # no SQLite write transaction is held while waiting for the lock
    try:
        with shipment_lock(shipment.tenant, shipment.awb, timeout=deadline.remaining()):
            return _execute_locked(session, client, shipment, action, payload, key, conversation_id, deadline)
    except LockBusy:
        return _lock_timeout(session, shipment, action, payload, key, conversation_id, deadline)


def _lock_timeout(session: Session, shipment: Shipment, action: str, payload: dict, key: str,
                  conversation_id: str | None, deadline: Deadline) -> WritebackResult:
    """C1.2 step 3: nothing reached the TMS and no op row is created or changed (R-01 N2:
    `next_retry_at` stays as it was)."""
    op = _fresh_op(session, key)
    op_id = op.id if op else None
    error = "another write for this shipment is still in progress"
    add_event(session, shipment.id, "writeback_unconfirmed", {
        "action": action, "payload": payload, "idempotency_key": key, "attempts": op.attempts if op else 0,
        "error": error, "deadline_s": deadline.seconds, "reason": "shipment_lock_timeout", "op_id": op_id,
    }, conversation_id)
    session.commit()
    log.warning("writeback op=%s action=%s status=unconfirmed reason=shipment_lock_timeout", op_id, action)
    return WritebackResult("unconfirmed", op_id, error=error, landed="no")


def _execute_locked(session: Session, client: TmsClient, shipment: Shipment, action: str, payload: dict, key: str,
                    conversation_id: str | None, deadline: Deadline) -> WritebackResult:
    op = _fresh_op(session, key)
    if op and op.status in DONE:
        return WritebackResult(op.status, op.id, json.loads(op.response_json or "{}"))

    if action == "reattempt":
        # F1b: our own outbox, read fresh (another thread may have just committed).
        others = session.exec(
            select(WritebackOp).where(
                WritebackOp.shipment_id == shipment.id,
                WritebackOp.ndr_id == shipment.ndr_id,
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
        new = WritebackOp(shipment_id=shipment.id, ndr_id=shipment.ndr_id, conversation_id=conversation_id, action=action, payload_json=json.dumps(payload, ensure_ascii=False), idempotency_key=key)
        session.add(new)
        try:
            session.flush()
        except IntegrityError:
            # Same intent inserted concurrently (another process): continue with that row.
            session.rollback()
            op = _fresh_op(session, key)
            assert op is not None
            return op
        add_event(session, shipment.id, "writeback_requested", {"action": action, "payload": payload, "idempotency_key": key}, conversation_id)
        op = new
        return op

    if action == "reattempt":
        # F1c: the TMS's own view (a read, before the intent row). Our own earlier attempt,
        # if it landed, matches this payload, so it never blocks its own retry.
        try:
            current = client.get_shipment(shipment.awb, deadline=deadline)
        except Exception as e:  # TmsError, or anything unexpected: fail closed, never escape
            if not isinstance(e, TmsError):
                log.error("writeback pre-check unexpected error action=%s type=%s", action, type(e).__name__)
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
    uncertain_before = op.attempts > 0  # an earlier execute() sent this key without a clean answer
    op.attempts += 1  # dispatched: survives a crash mid-request
    op.executions += 1  # one execution, however many HTTP attempts it makes (R-01 N1)
    op.updated_at = _now()
    session.add(op)
    session.commit()  # intent (and dispatch mark) durable before we write to the TMS

    extra: dict = {}
    code: str | None = None
    try:
        resp = client.write(action, shipment.awb, payload, key, deadline=deadline)
        op.attempts += resp.attempts - 1
        op.status = "succeeded"
        op.response_json = json.dumps(resp.body, ensure_ascii=False)
        result = WritebackResult("succeeded", op.id, resp.body, replayed=resp.replayed)
        if adapter.is_write_summary(resp.body) and not adapter.write_landed(action, payload, resp.body):
            # R2-10: the TMS said 200 but its own summary doesn't show our write. Keep the status, flag it.
            extra["summary_mismatch"] = True
            log.warning("writeback summary mismatch op=%s action=%s", op.id, action)
    except TmsError as e:
        op.attempts += max(e.attempts, 1) - 1
        code = e.code
        op.last_error = f"{e} {json.dumps(e.body)[:300]}"
        uncertain = e.uncertain or uncertain_before
        if e.deadline_exceeded or e.retryable or e.status is None or e.status < 400:
            result = _verify(client, shipment, action, payload, op, not_landed="failed", write_err=e, deadline=deadline)
        elif e.status in CONFIG_STATUSES or not e.code:
            op.status = "failed"
            op.last_error = f"config/auth: TMS {e.status} {e.code or 'no error code'}"
            log.error("writeback config/auth failure op=%s action=%s status=%s code=%s", op.id, action, e.status, e.code)
            result = WritebackResult("failed", op.id, e.body, op.last_error, landed="unknown" if uncertain else "no")
        elif e.status == 409:
            result = _verify(client, shipment, action, payload, op, not_landed="failed", write_err=e, deadline=deadline)
        elif uncertain:
            result = _verify(client, shipment, action, payload, op, not_landed="rejected", write_err=e, deadline=deadline)
        else:
            op.status = "rejected"
            result = WritebackResult("rejected", op.id, e.body, str(e))
    except Exception as e:  # anything unexpected after dispatch: outcome unknown, never lost silently
        op.status = "failed"
        op.last_error = type(e).__name__
        log.error("writeback unexpected error op=%s action=%s type=%s", op.id, action, type(e).__name__)
        result = WritebackResult("failed", op.id, error=f"unexpected error: {type(e).__name__}", landed="unknown")
    if result.status == "unconfirmed":
        return _unconfirmed(session, shipment, op, action, payload, key, conversation_id, deadline, result.error or "", result.landed or "unknown", code)
    return _finish(session, shipment, op, action, payload, key, result, conversation_id, code, extra)


def _retry_at(op: WritebackOp) -> datetime:
    return _now() + timedelta(seconds=min(RETRY_MAX_S, RETRY_BASE_S * 2 ** max(0, op.executions - 1)))


def _unconfirmed(session: Session, shipment: Shipment, op: WritebackOp, action: str, payload: dict, key: str,
                 conversation_id: str | None, deadline: Deadline, error: str, landed: str, code: str | None) -> WritebackResult:
    """D10: the deadline ran out before the outcome was known. The op keeps its status
    (`pending` for a new intent) and is resumable under the same key."""
    result = WritebackResult("unconfirmed", op.id, error=error, landed=landed)
    return _finish(session, shipment, op, action, payload, key, result, conversation_id, code,
                   {"deadline_s": deadline.seconds, "reason": "deadline", "op_id": op.id})


def _finish(session: Session, shipment: Shipment, op: WritebackOp, action: str, payload: dict, key: str, result: WritebackResult,
            conversation_id: str | None, code: str | None = None, extra: dict | None = None) -> WritebackResult:
    op.updated_at = _now()
    # The retry job picks up `failed` and `unconfirmed` executions after a backoff (C3.4).
    op.next_retry_at = _retry_at(op) if result.status in ("failed", "unconfirmed") else None
    detail = {"action": action, "payload": payload, "idempotency_key": key, "attempts": op.attempts, "error": result.error, **(extra or {})}
    if result.replayed:
        detail["replayed"] = True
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


def _verify(client: TmsClient, shipment: Shipment, action: str, payload: dict, op: WritebackOp, not_landed: str,
            write_err: TmsError, deadline: Deadline) -> WritebackResult:
    """Read the shipment back, on whatever time the deadline has left (at least the
    read-back reserve when the write loop stopped for the deadline). The read-back GET is
    not counted in op.attempts (write attempts only).

    When the write loop ran out of time, or the read-back itself does, an outcome that is
    not visibly landed is `unconfirmed` (op status unchanged), never `failed`/`rejected`."""
    timed_out = write_err.deadline_exceeded
    try:
        current = client.get_shipment(shipment.awb, deadline=deadline)
    except TmsError as e:
        op.last_error = f"write: {write_err}; read-back: {e}"
        if timed_out or e.deadline_exceeded:
            return WritebackResult("unconfirmed", op.id, error="write outcome unknown at the deadline", landed="unknown")
        op.status = "failed"
        return WritebackResult("failed", op.id, error="write outcome unknown and read-back failed", landed="unknown")
    landed = adapter.write_landed(action, payload, current)
    if action == "reattempt":
        # A stale next_attempt from an earlier NDR is not our booking (R2-13).
        landed = landed and adapter.existing_reattempt(current) is not None
    if landed:
        op.status = "verified"
        op.response_json = json.dumps({"verified_from": "read_back"})
        return WritebackResult("verified", op.id, {"verified_from": "read_back"})
    op.last_error = f"write: {write_err}; read-back: not visible"
    if timed_out:
        return WritebackResult("unconfirmed", op.id, error="write not confirmed before the deadline", landed="unknown" if write_err.attempts else "no")
    op.status = not_landed
    if not_landed == "rejected":
        return WritebackResult("rejected", op.id, write_err.body, f"{write_err} (not visible on read-back)")
    return WritebackResult(not_landed, op.id, write_err.body, f"{write_err} (not visible on read-back)", landed="no" if not (write_err.retryable or write_err.status == 409) else "unknown")


# ---------------------------------------------------------------- retry job (B-05 adds caps and resume())

def retry_failed(session: Session, client_for, limit: int = 20) -> int:
    """Background job: retry ops that failed on transient errors (same key, so safe).

    Never re-targets: an op written for an earlier NDR is given up, not replayed against
    the shipment's current NDR (R2-03)."""
    ops = session.exec(select(WritebackOp).where(WritebackOp.status.in_(["failed", "pending"])).limit(limit)).all()  # type: ignore[attr-defined]
    done = 0
    for op in ops:
        try:
            shipment = session.get(Shipment, op.shipment_id)
            if shipment is None:
                log.warning("retry skip op=%s reason=no_shipment", op.id)
                continue
            if op.ndr_id != shipment.ndr_id:
                op.status = "rejected"
                op.last_error = "superseded_ndr"
                op.updated_at = _now()
                session.add(op)
                add_event(session, shipment.id, "writeback_gave_up", {"action": op.action, "idempotency_key": op.idempotency_key, "op_id": op.id, "attempts": op.attempts, "reason": "superseded_ndr"}, op.conversation_id)
                session.commit()
                log.warning("retry skip op=%s action=%s reason=superseded_ndr", op.id, op.action)
                continue
            client = client_for(shipment)
            if client is None:
                log.warning("retry skip op=%s action=%s reason=no_client", op.id, op.action)
                continue
            res = execute(session, client, shipment, op.action, json.loads(op.payload_json), conversation_id=op.conversation_id)
            done += int(res.ok)
        except Exception as e:
            session.rollback()
            # Type name only: exception text near DB writes can echo row values (R-02b).
            log.error("retry error op=%s type=%s", op.id, type(e).__name__)
    return done
