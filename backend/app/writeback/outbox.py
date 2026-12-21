"""Idempotent write-back to the TMS.

1. The intent is stored in the outbox (writebackop) with a deterministic
   Idempotency-Key *before* the TMS is called.
2. The client retries 5xx/timeouts with the same key, so a write whose
   response was lost is deduplicated by the TMS.
3. If every retry fails, we read the shipment back. If the write is there,
   the op is `verified`; otherwise `failed` and it goes to the ops queue.
4. Calling execute() again for the same intent never calls the TMS twice once
   it has succeeded.
5. A *different* re-attempt for an NDR that already has one booked by us is
   refused locally (couriers get penalised for double booking). A later NDR on
   the same AWB (a second failed attempt) may book its own re-attempt.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlmodel import Session, select

from app.models import Shipment, WritebackOp
from app.timeline import add_event
from app.tms import adapter
from app.tms.client import TmsClient, TmsError

DONE = {"succeeded", "verified"}


@dataclass
class WritebackResult:
    status: str  # succeeded | verified | rejected | failed | duplicate_blocked
    op_id: int | None
    response: dict | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status in DONE


def normalize_payload(action: str, payload: dict) -> dict:
    p = {k: v for k, v in payload.items() if v not in (None, "")}
    if action == "address":
        p["pincode"] = str(p.get("pincode", "")).strip()
        p["line1"] = " ".join(str(p.get("line1", "")).split())
        if "landmark" in p:
            p["landmark"] = " ".join(str(p["landmark"]).split())
    if action == "reattempt":
        p["slot"] = str(p["slot"]).lower()
    return p


def idempotency_key(tenant: str, awb: str, ndr_id: str, action: str, payload: dict) -> str:
    canonical = json.dumps(normalize_payload(action, payload), sort_keys=True, ensure_ascii=False)
    raw = f"{tenant}|{awb}|{ndr_id}|{action}|{canonical}"
    return "ndr-" + hashlib.sha256(raw.encode()).hexdigest()[:40]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def execute(session: Session, client: TmsClient, shipment: Shipment, action: str, payload: dict, conversation_id: str | None = None) -> WritebackResult:
    payload = normalize_payload(action, payload)
    key = idempotency_key(shipment.tenant, shipment.awb, shipment.ndr_id, action, payload)

    op = session.exec(select(WritebackOp).where(WritebackOp.idempotency_key == key)).first()
    if op and op.status in DONE:
        return WritebackResult(op.status, op.id, json.loads(op.response_json or "{}"))

    if action == "reattempt":
        other = session.exec(
            select(WritebackOp).where(
                WritebackOp.shipment_id == shipment.id,
                WritebackOp.ndr_id == shipment.ndr_id,
                WritebackOp.action == "reattempt",
                WritebackOp.idempotency_key != key,
                WritebackOp.status.in_(list(DONE)),  # type: ignore[attr-defined]
            )
        ).first()
        if other:
            add_event(session, shipment.id, "writeback_blocked", {"action": action, "payload": payload, "reason": "reattempt_already_booked", "existing_op": other.id}, conversation_id)
            session.commit()
            return WritebackResult("duplicate_blocked", other.id, error="A different re-attempt is already booked for this shipment")

    if not op:
        op = WritebackOp(shipment_id=shipment.id, ndr_id=shipment.ndr_id, conversation_id=conversation_id, action=action, payload_json=json.dumps(payload, ensure_ascii=False), idempotency_key=key)
        session.add(op)
        session.flush()
        add_event(session, shipment.id, "writeback_requested", {"action": action, "payload": payload, "idempotency_key": key}, conversation_id)
    session.commit()  # intent is durable before we touch the TMS

    requests_before = client.stats["requests"]
    try:
        resp = client.write(action, shipment.awb, payload, key)
        op.status = "succeeded"
        op.response_json = json.dumps(resp, ensure_ascii=False)
        result = WritebackResult("succeeded", op.id, resp)
    except TmsError as e:
        op.last_error = f"{e} {json.dumps(e.body)[:300]}"
        if not e.retryable:
            op.status = "rejected"
            result = WritebackResult("rejected", op.id, e.body, str(e))
        else:
            result = _verify(client, shipment, action, payload, op)
    finally:
        op.attempts += client.stats["requests"] - requests_before
        op.updated_at = _now()

    add_event(
        session,
        shipment.id,
        f"writeback_{result.status}",
        {"action": action, "payload": payload, "idempotency_key": key, "attempts": op.attempts, "error": result.error},
        conversation_id,
    )
    if result.ok:
        shipment.tms_status = {
            "reattempt": "REATTEMPT_SCHEDULED",
            "address": "ADDRESS_UPDATED",
            "prepaid": "PAYMENT_LINK_SENT",
            "rto": "RTO_CONFIRMED",
        }.get(action, shipment.tms_status)
        session.add(shipment)
    session.add(op)
    session.commit()
    return result


def _verify(client: TmsClient, shipment: Shipment, action: str, payload: dict, op: WritebackOp) -> WritebackResult:
    try:
        current = client.get_shipment(shipment.awb)
    except TmsError as e:
        op.status = "failed"
        return WritebackResult("failed", op.id, error=f"write and read-back both failed: {e}")
    if adapter.write_landed(action, payload, current):
        op.status = "verified"
        op.response_json = json.dumps({"verified_from": "read_back"})
        return WritebackResult("verified", op.id, {"verified_from": "read_back"})
    op.status = "failed"
    return WritebackResult("failed", op.id, error="write not visible after retries")


def retry_failed(session: Session, client_for, limit: int = 20) -> int:
    """Background job: retry ops that failed on transient errors (same key, so safe)."""
    ops = session.exec(select(WritebackOp).where(WritebackOp.status.in_(["failed", "pending"])).limit(limit)).all()  # type: ignore[attr-defined]
    done = 0
    for op in ops:
        shipment = session.get(Shipment, op.shipment_id)
        client = client_for(shipment)
        if client is None:
            continue
        res = execute(session, client, shipment, op.action, json.loads(op.payload_json), op.conversation_id)
        done += int(res.ok)
    return done
