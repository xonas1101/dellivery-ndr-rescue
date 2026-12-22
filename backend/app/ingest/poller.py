"""Polls the TMS NDR feed. Polling is the source of truth (the webhook drops events).

B-05 (CONTRACTS C2.3, FINDINGS #9):
- Every request reads `status=open`.
- Fresh NDRs are appended to the **last** page, so a cursor (`PollState`) is kept across
  cycles: the first cycles catch up from page 1 (at most `max_pages` per cycle); once the
  end of the feed has been reached, each cycle starts one page before the last page it saw
  (closed NDRs may leave the open feed and shift offsets; upserts dedupe by `ndr_id`).
- Polling is the lowest-priority traffic on the key: each page request is non-blocking and
  is made only if `headroom` limiter slots stay free afterwards. Otherwise the cycle stops
  where it is (the cursor keeps its place) and the next cycle continues.
- `on_new(session, shipment)` is called for each NDR this cycle ingested as new, after its
  page is committed (B-16: `app.ingest.autostart.AutoStarter.on_new`). It may commit and must
  not raise; a string it returns is tallied in `stats["on_new"]`.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Callable

from sqlmodel import Session

from app.ingest.service import upsert_ndr
from app.models import Shipment
from app.tms import adapter
from app.tms.client import TmsClient, TmsError

log = logging.getLogger("poller")


@dataclass
class PollState:
    page: int = 1  # next page to read while catching up; the last page seen once caught up
    caught_up: bool = False
    last_run: float = field(default=float("-inf"))  # monotonic time of the last cycle (the job's idle interval)


def poll_once(session: Session, client: TmsClient, on_new: Callable[[Session, Shipment], object] | None = None,
              max_pages: int | None = None, state: PollState | None = None, headroom: int | None = None) -> dict:
    """One poll cycle. Commits once per page; upserts make re-runs safe.

    Without `state` the cycle reads from page 1 (a one-off full read, capped by `max_pages`).
    `headroom`: limiter slots each page request must leave free (None: the client's read default,
    blocking); with a value the request is non-blocking and the cycle stops when it can't be made."""
    state = state if state is not None else PollState()
    page: int | None = max(1, state.page - 1) if state.caught_up else max(1, state.page)
    stats = {"seen": 0, "new": 0, "pages": 0, "pages_failed": 0, "skipped_budget": False, "start_page": page}
    per_page = adapter.PAGE_SIZE
    try:
        while page is not None:
            if max_pages is not None and stats["pages"] >= max_pages:
                break
            if headroom is None:
                got = client.get_ndr_page(page, per_page, status="open")
            else:
                got = client.get_ndr_page(page, per_page, status="open", headroom=headroom, wait=False)
            items = got["items"]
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
                    result = on_new(session, shipment)
                    if isinstance(result, str):
                        tally = stats.setdefault("on_new", {})
                        tally[result] = tally.get(result, 0) + 1
            nxt = got.get("next_page")
            if nxt is None:
                # End of the feed: remember the last page by the feed's own total, so a feed that
                # shrank (closed NDRs leaving it) moves the cursor back instead of past the end.
                total, size = got.get("total"), got.get("per_page") or per_page
                last = max(1, math.ceil(total / size)) if isinstance(total, int) and isinstance(size, int) and size > 0 else page
                state.page, state.caught_up = min(page, last), True
                page = None
            else:
                page = int(nxt)
                state.page = page if not state.caught_up else max(state.page, page)
    except TmsError as e:
        session.commit()
        if e.budget_skipped:
            stats["skipped_budget"] = True
            log.info("poll paused after %d pages: rate budget kept for agent traffic", stats["pages"])
        else:
            # Pages already ingested are kept; the cursor stays, so the next cycle retries this page.
            stats["pages_failed"] += 1
            log.warning("poll stopped early after %d pages: status=%s code=%s", stats["pages"], e.status, e.code)
    stats["cursor"] = state.page
    stats["caught_up"] = state.caught_up
    return stats
