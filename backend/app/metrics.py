"""Console metrics (CONTRACTS C6.8, definitions from docs/discovery.md section 4).

Every duration is computed in Python from aware datetimes (C3.1): reloaded values are aware UTC
through `UTCDateTime`, and nothing here does datetime arithmetic in SQL.
"""
from __future__ import annotations

import json
import statistics
from collections import Counter
from datetime import datetime, timedelta

from sqlmodel import Session, func, select

from app.config import Settings
from app.models import Conversation, LLMCall, Message, Shipment, TimelineEvent, WritebackOp, ensure_utc

OUTCOME_COLLECTED = ("reattempt", "address_update", "prepaid", "rto")
RESCUED = ("reattempt", "address_update", "prepaid")
OUTCOMES = ("reattempt", "address_update", "prepaid", "rto", "opt_out", "closed", "handoff", "no_reply")
OP_STATUSES = ("pending", "succeeded", "verified", "rejected", "failed")
OK_OP = ("succeeded", "verified")
REATTEMPT_SUCCESS_NOTE = "needs delivery results from the TMS; not available in the sandbox"


def _ratio(num: int, den: int) -> float | None:
    return round(num / den, 3) if den else None


def _within(conv_first: datetime | None, start: datetime, now: datetime, limit: timedelta) -> tuple[int, int]:
    """(numerator, denominator) contribution of one conversation to a first-contact share."""
    due = start + limit
    if conv_first is not None:
        return (1 if conv_first - start <= limit else 0), 1
    return 0, (1 if now > due else 0)


def compute(session: Session, cfg: Settings, *, since: datetime | None, until: datetime, channel: str | None,
            tenant: str | None, now: datetime) -> dict:
    q = select(Conversation, Shipment).join(Shipment, Shipment.id == Conversation.shipment_id)
    q = q.where(Conversation.created_at <= until)
    if since is not None:
        q = q.where(Conversation.created_at >= since)
    if channel:
        q = q.where(Conversation.channel == channel)
    if tenant:
        q = q.where(Shipment.tenant == tenant)
    rows = session.exec(q).all()
    convs = [c for c, _ in rows]
    ids = [c.id for c in convs]

    sq = select(func.count()).select_from(Shipment).where(Shipment.created_at <= until)
    if since is not None:
        sq = sq.where(Shipment.created_at >= since)
    if tenant:
        sq = sq.where(Shipment.tenant == tenant)
    ndrs_ingested = int(session.exec(sq).one())

    contacted = sum(1 for c in convs if c.first_contact_at is not None)
    replied = sum(1 for c in convs if c.last_customer_at is not None)
    collected = [c for c in convs if c.outcome in OUTCOME_COLLECTED]
    rescued = sum(1 for c in convs if c.outcome in RESCUED)
    outcomes = {k: 0 for k in OUTCOMES}
    outcomes["none"] = 0
    for c in convs:
        key = c.outcome or "none"
        outcomes[key] = outcomes.get(key, 0) + 1

    durations = [(ensure_utc(c.resolved_at) - ensure_utc(c.first_contact_at)).total_seconds()
                 for c in collected if c.resolved_at is not None and c.first_contact_at is not None]
    median = round(float(statistics.median(durations)), 1) if durations else None

    limit = timedelta(minutes=cfg.sla_first_contact_min)
    fc_num = fc_den = ing_num = ing_den = 0
    for c, sh in rows:
        n, d = _within(c.first_contact_at, ensure_utc(sh.attempted_at), now, limit)
        fc_num, fc_den = fc_num + n, fc_den + d
        n, d = _within(c.first_contact_at, ensure_utc(sh.created_at), now, limit)
        ing_num, ing_den = ing_num + n, ing_den + d

    events: list[TimelineEvent] = []
    ops: list[WritebackOp] = []
    llm_inr = 0.0
    agent_messages = 0
    for chunk in _chunks(ids):
        events += session.exec(select(TimelineEvent).where(
            TimelineEvent.conversation_id.in_(chunk),  # type: ignore[union-attr]
            TimelineEvent.type.in_(("handoff", "writeback_blocked", "writeback_succeeded", "writeback_verified")),  # type: ignore[attr-defined]
        )).all()
        ops += session.exec(select(WritebackOp).where(WritebackOp.conversation_id.in_(chunk))).all()  # type: ignore[union-attr]
        llm_inr += float(session.exec(select(func.coalesce(func.sum(LLMCall.cost_inr), 0.0)).where(
            LLMCall.conversation_id.in_(chunk))).one())  # type: ignore[union-attr]
        agent_messages += int(session.exec(select(func.count()).select_from(Message).where(
            Message.conversation_id.in_(chunk), Message.role == "agent")).one())  # type: ignore[attr-defined]

    handoff_reasons: Counter = Counter()
    blocked = resumed_ok = 0
    for ev in events:
        detail = _detail(ev)
        if ev.type == "handoff":
            handoff_reasons[str(detail.get("reason") or "other")] += 1
        elif ev.type == "writeback_blocked":
            blocked += 1
        elif detail.get("via") == "retry":
            resumed_ok += 1

    op_counts = {k: 0 for k in OP_STATUSES}
    for op in ops:
        op_counts[op.status] = op_counts.get(op.status, 0) + 1

    # Local double-booking check: every NDR the window's ops touch, counted over all its ops.
    ndrs = {(op.shipment_id, op.ndr_id) for op in ops if op.action == "reattempt"}
    duplicate_ndrs = 0
    for shipment_id, ndr_id in ndrs:
        n = session.exec(select(func.count()).select_from(WritebackOp).where(
            WritebackOp.shipment_id == shipment_id, WritebackOp.ndr_id == ndr_id, WritebackOp.action == "reattempt",
            WritebackOp.status.in_(OK_OP))).one()  # type: ignore[attr-defined]
        if int(n) > 1:
            duplicate_ndrs += 1

    messaging_inr = agent_messages * cfg.message_cost_inr
    per_rescue = round((llm_inr + messaging_inr) / rescued, 3) if rescued else None

    return {
        "window": {"since": _iso(since), "until": _iso(until), "channel": channel, "tenant": tenant},
        "funnel": {"ndrs_ingested": ndrs_ingested, "conversations": len(convs), "contacted": contacted,
                   "replied": replied, "outcome_collected": len(collected), "rescued": rescued},
        "outcomes": outcomes,
        "rto_requested_rate": _ratio(outcomes.get("rto", 0), len(convs)),
        "reattempt_success": None,
        "reattempt_success_note": REATTEMPT_SUCCESS_NOTE,
        "median_time_to_resolve_s": median,
        "first_contact_within_30m": _ratio(fc_num, fc_den),
        "first_contact_from_ingest_within_30m": _ratio(ing_num, ing_den),
        "reply_rate": _ratio(replied, contacted),
        "handoffs": sum(1 for c in convs if c.state == "HANDOFF"),
        "handoff_reasons": dict(handoff_reasons),
        "cost": {"llm_inr": round(llm_inr, 2), "messaging_inr": round(messaging_inr, 2), "inr_per_rescue": per_rescue},
        "writeback": {"ops": op_counts, "blocked_duplicates": blocked, "duplicate_reattempt_ndrs": duplicate_ndrs,
                      "resumed_ok": resumed_ok},
        "targets": {"reattempt_success": 0.70, "median_time_to_resolve_s": 7200, "first_contact_within_30m": 0.95,
                    "first_contact_from_ingest_within_30m": 0.95, "inr_per_rescue": 10, "duplicate_reattempt_ndrs": 0},
        "assumptions": {"rto_cost_inr": cfg.rto_cost_inr, "message_cost_inr": cfg.message_cost_inr,
                        "rescued": "reattempt, address_update or prepaid written to the TMS",
                        "rto_requested_rate": "customers who chose RTO / conversations started; not the actual RTO rate"},
    }


def _chunks(ids: list[str], n: int = 500):
    for i in range(0, len(ids), n):
        yield ids[i:i + n]


def _detail(ev: TimelineEvent) -> dict:
    try:
        d = json.loads(ev.detail_json or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _iso(dt: datetime | None) -> str | None:
    return ensure_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ") if dt is not None else None
