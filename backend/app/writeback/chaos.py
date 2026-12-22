"""Demo chaos: lost write responses, injected at the outbox call site (CONTRACTS C8.5).

The response of a write that *succeeded* at the TMS is discarded with probability
`lost_response_rate()`, so the outbox has to recover exactly as for a real lost response (interim
read-back, then a re-send under the same Idempotency-Key). It never creates a second booking.

- Scope: only writes of **demo conversations** (`app.ingest.service.is_demo_conversation`). Never
  inside the shared `TmsClient`: that client serves every user of the key, eval conversations
  included when the organisers use our key.
- In process memory: resets to 0 on restart, never persisted.
"""
from __future__ import annotations

import math
import random
import threading

from sqlmodel import Session

_lock = threading.Lock()
_rate = 0.0
_rng = random.Random()


def lost_response_rate() -> float:
    return _rate


def set_lost_response_rate(rate: float) -> float:
    """Sets the rate (0.0-1.0). ValueError for anything else (NaN, bool, out of range)."""
    global _rate
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or math.isnan(rate) or not 0.0 <= rate <= 1.0:
        raise ValueError("lost_response_rate must be a number in 0.0-1.0")
    with _lock:
        _rate = float(rate)
    return _rate


def applies(session: Session, conversation_id: str | None) -> bool:
    """Chaos is on and the op belongs to a demo conversation. Reads the DB only when the rate is above 0."""
    if _rate <= 0.0 or not conversation_id:
        return False
    from app.ingest.service import is_demo_conversation
    from app.models import Conversation

    return is_demo_conversation(session, session.get(Conversation, conversation_id))


def drop() -> bool:
    """One draw: True = discard this 2xx."""
    rate = _rate
    if rate >= 1.0:
        return True
    with _lock:
        return _rng.random() < rate
