"""Polls the TMS NDR feed. Polling is the source of truth (the webhook drops events)."""
from __future__ import annotations

import logging
from typing import Callable

from sqlmodel import Session

from app.ingest.service import upsert_ndr
from app.models import Shipment
from app.tms.client import TmsClient, TmsError

log = logging.getLogger("poller")


def poll_once(session: Session, client: TmsClient, on_new: Callable[[Session, Shipment], None] | None = None, max_pages: int | None = None) -> dict:
    stats = {"seen": 0, "new": 0, "pages_failed": 0}
    try:
        for raw in client.iter_ndr_events(max_pages=max_pages):
            stats["seen"] += 1
            shipment, is_new = upsert_ndr(session, client.tenant, raw, source="poll")
            if is_new:
                stats["new"] += 1
                session.commit()
                if on_new:
                    on_new(session, shipment)
        session.commit()
    except TmsError as e:
        # Keep what we ingested; the next poll picks up from the start again (upsert is idempotent).
        stats["pages_failed"] += 1
        session.commit()
        log.warning("poll stopped early: %s", e)
    return stats
