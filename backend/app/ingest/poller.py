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
    """Ingest every page of the feed. Commits once per page; upserts make re-runs safe."""
    stats = {"seen": 0, "new": 0, "pages": 0, "pages_failed": 0}
    try:
        for items in client.iter_ndr_pages(max_pages=max_pages):
            fresh: list[Shipment] = []
            for raw in items:
                shipment, is_new = upsert_ndr(session, client.tenant, raw, source="poll")
                if is_new:
                    fresh.append(shipment)
            session.commit()
            stats["pages"] += 1
            stats["seen"] += len(items)
            stats["new"] += len(fresh)
            if on_new:
                for shipment in fresh:
                    on_new(session, shipment)
    except TmsError as e:
        # Pages already ingested are kept; the next poll starts again from page 1.
        stats["pages_failed"] += 1
        session.commit()
        log.warning("poll stopped early after %d pages: %s", stats["pages"], e)
    return stats
