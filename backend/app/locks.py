"""Process-local locks (CONTRACTS C1.2). One uvicorn worker, one instance (D2).

- `conversation_lock(id)`: held by the caller of `handle_customer_message` for the whole
  turn (load, handle, commit), so messages to one conversation run one at a time.
- `shipment_lock(tenant, awb)`: taken only inside `outbox.execute` / `outbox.resume` / `outbox.cancel_unsent` and the ingest auto-starter, so
  writes to one shipment are serialised whichever conversation sends them.
- Lock order: conversation lock, then shipment lock. Nothing takes a conversation lock
  while holding a shipment lock.

Both raise `LockBusy` when not acquired within `timeout` (None = wait). The locks are
plain `threading.Lock`s, so they are not re-entrant.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Hashable, Iterator


class LockBusy(Exception):
    """The lock was not acquired within the timeout."""


class _LockTable:
    def __init__(self) -> None:
        self._locks: dict[Hashable, threading.Lock] = {}
        self._guard = threading.Lock()

    def get(self, key: Hashable) -> threading.Lock:
        with self._guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = self._locks[key] = threading.Lock()
            return lock

    @contextmanager
    def hold(self, key: Hashable, timeout: float | None) -> Iterator[None]:
        lock = self.get(key)
        if not lock.acquire(timeout=-1 if timeout is None else max(0.0, timeout)):
            raise LockBusy()
        try:
            yield
        finally:
            lock.release()


_CONVERSATIONS = _LockTable()
_SHIPMENTS = _LockTable()


def conversation_lock(conversation_id: str, timeout: float | None = None):
    """Context manager; raises LockBusy if not acquired within `timeout` (None = wait)."""
    return _CONVERSATIONS.hold(conversation_id, timeout)


def shipment_lock(tenant: str, awb: str, timeout: float | None = None):
    """Context manager; raises LockBusy if not acquired within `timeout` (None = wait).
    Used only inside outbox.execute / outbox.resume / outbox.cancel_unsent, ingest.autostart and
    the demo create (C8.2)."""
    return _SHIPMENTS.hold((tenant, awb), timeout)
