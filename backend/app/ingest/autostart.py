"""Auto-start a conversation for a freshly ingested NDR (B-16, F6; CONTRACTS C2.7).

One entry point for every ingest source: `AutoStarter.on_new(session, shipment)` is the
poller's `on_new` callback, and the webhook (B-15) can call it after `upsert_ndr` the same
way. `AutoStarter.sweep(session)` re-tries NDRs a first try deferred (rate budget, TMS read
failed, shipment lock busy) and picks up NDRs ingested without a callback; it runs as its
own scheduled job.

Rules (lead decisions):
- Behind `AUTOSTART_ENABLED` (default off), for our own tenant only (`TMS_API_KEY`).
- Only NDRs attempted at or after service start (minus a small clock-skew allowance), and no
  older than `AUTOSTART_MAX_AGE_MIN`. Demo-created shipments (C8 marker) are never auto-started:
  the demo route starts its own conversation.
- Opted out -> no message. The local `OptOut` row is checked before any TMS call. The TMS
  shipment is then read (optional headroom, non-blocking, C2.3) and passed to the C1 start, so
  a TMS-side opt-out gives a CLOSED conversation with no message (C1.3 rule 12). If that read
  is skipped or fails, the start is deferred, never made blind (tms_state_unknown is never
  used for an outbound first contact).
- At most one start per (tenant, AWB, ndr_id). The decision is made under
  `shipment_lock(tenant, awb)` on freshly read rows; the marker is an `auto_start` timeline
  event carrying the `ndr_id`, committed in the same transaction as the conversation. A
  conversation created for the current NDR by anyone else (demo, eval on the same tenant)
  also counts as started.
- Never raises: one NDR's failure must not stop a poll cycle.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from sqlmodel import Session, select

from app.errlog import describe, new_error_id
from app.locks import LockBusy, shipment_lock
from app.models import Conversation, OptOut, Shipment, TimelineEvent, ensure_utc, utcnow
from app.timeline import add_event
from app.tms.client import Deadline, TmsClient, TmsError

log = logging.getLogger("autostart")

EVENT = "auto_start"
CLOCK_SKEW_S = 120.0  # TMS attempted_at vs our clock

# Results. Final ones are recorded with an `auto_start` marker; the others are retried by the sweep.
STARTED = "started"            # conversation created and greeted (marker)
OPTED_OUT_TMS = "opted_out_tms"  # the TMS shows opted_out: CLOSED conversation, no message (marker)
OPTED_OUT = "opted_out"        # local OptOut row: no conversation (marker)
NOT_OPEN = "not_open"          # the TMS shipment is no longer in NDR status (marker)
EXPIRED = "expired"            # too old to contact proactively (marker)
ERROR = "error"                # the start raised; never retried automatically (marker)
EXISTS = "exists"              # already started (marker or conversation for this NDR)
STALE = "stale"                # attempted before service start; ignored, no marker
DEMO = "demo"                  # demo-created shipment; ignored, no marker
SUPERSEDED = "superseded"      # a newer NDR replaced this one meanwhile; its own start handles it
DEFERRED = "deferred"          # TMS shipment read skipped (budget) or failed; retried
BUSY = "busy"                  # shipment lock busy; retried
FINAL = {STARTED, OPTED_OUT_TMS, OPTED_OUT, NOT_OPEN, EXPIRED, ERROR}


def _orchestrator():
    """Seam: the C1 orchestrator. Tests monkeypatch this."""
    from app.api.eval import load_orchestrator

    return load_orchestrator()


def _details(session: Session, shipment_id: int, type_: str) -> list[tuple[TimelineEvent, dict]]:
    rows = session.exec(
        select(TimelineEvent).where(TimelineEvent.shipment_id == shipment_id, TimelineEvent.type == type_)
        .order_by(TimelineEvent.id).execution_options(populate_existing=True)
    ).all()
    out = []
    for ev in rows:
        try:
            d = json.loads(ev.detail_json or "{}")
        except ValueError:
            d = {}
        out.append((ev, d if isinstance(d, dict) else {}))
    return out


def is_demo_shipment(session: Session, shipment: Shipment) -> bool:
    """C8 marker: the shipment's earliest `ndr_received` has `source: "demo"`."""
    received = _details(session, shipment.id, "ndr_received")
    return bool(received) and received[0][1].get("source") == "demo"


def marker(session: Session, shipment: Shipment, ndr_id: str | None = None) -> dict | None:
    """The `auto_start` marker detail for this NDR (default: the shipment's current one), or None."""
    ndr_id = ndr_id or shipment.ndr_id
    for _, d in _details(session, shipment.id, EVENT):
        if d.get("ndr_id") == ndr_id:
            return d
    return None


def has_conversation_for_ndr(session: Session, shipment: Shipment) -> bool:
    """A conversation created at or after this NDR's `ndr_received` event (any channel)."""
    received = [ev for ev, d in _details(session, shipment.id, "ndr_received") if d.get("ndr_id") == shipment.ndr_id]
    q = select(Conversation.id).where(Conversation.shipment_id == shipment.id)
    if received:
        q = q.where(Conversation.created_at >= received[-1].created_at)
    return session.exec(q.limit(1)).first() is not None


def already_started(session: Session, shipment: Shipment) -> bool:
    """True when the current NDR has a final marker or a conversation (C2.7 idempotency rule)."""
    m = marker(session, shipment)
    return (m is not None and m.get("result") in FINAL) or has_conversation_for_ndr(session, shipment)


def _opted_out(session: Session, shipment: Shipment) -> bool:
    return session.get(OptOut, (shipment.tenant, shipment.awb)) is not None


@dataclass
class AutoStarter:
    """Auto-start for one tenant (our TMS_API_KEY). `since`: service start (aware UTC)."""

    client: TmsClient
    since: datetime
    max_age_min: float = 720.0
    optional_headroom: int = 16
    read_deadline_s: float = 8.0
    lock_timeout_s: float = 30.0
    batch: int = 5
    clock: Callable[[], datetime] = field(default=utcnow)

    @property
    def tenant(self) -> str:
        return self.client.tenant

    def _window_start(self) -> datetime:
        return ensure_utc(self.since) - timedelta(seconds=CLOCK_SKEW_S)

    # ------------------------------------------------------------------ entry points

    def on_new(self, session: Session, shipment: Shipment) -> str:
        """Poller/webhook callback for a shipment whose NDR `upsert_ndr` just reported as new.
        Commits the session. Never raises; returns the result code."""
        try:
            return self._try(session, shipment)
        except Exception as e:  # noqa: BLE001  one NDR must not stop the cycle
            try:
                session.rollback()
            except Exception:  # noqa: BLE001
                pass
            log.error("autostart failed error_id=%s tenant=%s %s", new_error_id(), self.tenant, describe(e))
            return ERROR

    def sweep(self, session: Session) -> dict:
        """Retry deferred NDRs and pick up ones ingested without a callback (webhook). At most
        `batch` start attempts per call; candidates are this tenant's shipments in NDR status
        attempted inside the window. Never raises."""
        stats: dict = {"candidates": 0, "attempted": 0}
        try:
            lo = self._window_start()
            rows = session.exec(
                select(Shipment).where(Shipment.tenant == self.tenant, Shipment.tms_status == "NDR",
                                       Shipment.attempted_at >= lo)
                .order_by(Shipment.attempted_at, Shipment.id)
            ).all()
            for shipment in rows:
                if stats["attempted"] >= self.batch:
                    break
                if already_started(session, shipment) or is_demo_shipment(session, shipment):
                    continue
                stats["candidates"] += 1
                stats["attempted"] += 1
                result = self.on_new(session, shipment)
                stats[result] = stats.get(result, 0) + 1
        except Exception as e:  # noqa: BLE001
            try:
                session.rollback()
            except Exception:  # noqa: BLE001
                pass
            log.error("autostart sweep failed error_id=%s tenant=%s %s", new_error_id(), self.tenant, describe(e))
            stats["errors"] = stats.get("errors", 0) + 1
        return stats

    # ------------------------------------------------------------------ one NDR

    def _try(self, session: Session, shipment: Shipment) -> str:
        if shipment.tenant != self.tenant:
            return STALE  # not our tenant: never auto-started (eval tenants start through the hooks)
        ndr_id = shipment.ndr_id
        session.commit()  # nothing uncommitted while waiting on the TMS or the lock (C1.3 rule 8)
        attempted = ensure_utc(shipment.attempted_at) if shipment.attempted_at else None
        if attempted is None or attempted < self._window_start():
            return STALE
        if is_demo_shipment(session, shipment):
            return DEMO
        if already_started(session, shipment):
            return EXISTS
        now = self.clock()
        if attempted < now - timedelta(minutes=self.max_age_min):
            return self._mark_locked(session, shipment, ndr_id, EXPIRED)
        if _opted_out(session, shipment):
            return self._mark_locked(session, shipment, ndr_id, OPTED_OUT)

        # Optional read (C2.3): non-blocking, leaves TMS_OPTIONAL_HEADROOM free. Made outside the
        # shipment lock so a write to this shipment is never held up by our read.
        try:
            tms_shipment = self.client.get_shipment(shipment.awb, deadline=Deadline(self.read_deadline_s),
                                                    headroom=self.optional_headroom, wait=False)
        except TmsError as e:
            log.info("autostart deferred tenant=%s reason=%s status=%s", self.tenant,
                     "rate_budget" if e.budget_skipped else "tms_read_failed", e.status)
            return DEFERRED

        try:
            with shipment_lock(shipment.tenant, shipment.awb, timeout=self.lock_timeout_s):
                return self._start_locked(session, shipment.id, ndr_id, tms_shipment)
        except LockBusy:
            return BUSY

    def _start_locked(self, session: Session, shipment_id: int, ndr_id: str, tms_shipment: dict) -> str:
        # Fresh rows: another thread (sweep, webhook, a concurrent upsert) may have committed.
        shipment = session.exec(
            select(Shipment).where(Shipment.id == shipment_id).execution_options(populate_existing=True)
        ).one()
        if shipment.ndr_id != ndr_id:
            return SUPERSEDED
        if already_started(session, shipment):
            return EXISTS
        if _opted_out(session, shipment):
            return self._mark(session, shipment, ndr_id, OPTED_OUT)
        status = tms_shipment.get("status")
        if status != "NDR" and tms_shipment.get("opted_out") is not True:
            return self._mark(session, shipment, ndr_id, NOT_OPEN, tms_status=status if isinstance(status, str) else None)
        try:
            conversation_id, texts = _orchestrator().start_conversation(
                session, shipment, channel="web", tms_shipment=tms_shipment, now=self.clock())
            result = OPTED_OUT_TMS if not texts and tms_shipment.get("opted_out") is True else STARTED
            add_event(session, shipment.id, EVENT, {"ndr_id": ndr_id, "result": result, "conversation_id": conversation_id,
                                                     "messages": len(texts)}, conversation_id=conversation_id)
            session.commit()
            return result
        except Exception as e:  # noqa: BLE001
            session.rollback()
            eid = new_error_id()
            log.error("autostart start failed error_id=%s tenant=%s %s", eid, self.tenant, describe(e))
            return self._mark(session, shipment, ndr_id, ERROR, error_id=eid)

    def _mark_locked(self, session: Session, shipment: Shipment, ndr_id: str, result: str) -> str:
        """`_mark` under the shipment lock, so racing callers record one marker per NDR."""
        try:
            with shipment_lock(shipment.tenant, shipment.awb, timeout=self.lock_timeout_s):
                if already_started(session, shipment):
                    return EXISTS
                return self._mark(session, shipment, ndr_id, result)
        except LockBusy:
            return BUSY

    def _mark(self, session: Session, shipment: Shipment, ndr_id: str, result: str, **extra) -> str:
        """Record a final outcome once per NDR (no-op if a marker already exists)."""
        if marker(session, shipment, ndr_id) is None:
            add_event(session, shipment.id, EVENT, {"ndr_id": ndr_id, "result": result, "conversation_id": None, **extra})
            session.commit()
        return result
