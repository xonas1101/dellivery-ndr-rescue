"""Lets the hosted database sleep when nothing is happening.

Neon's free plan allows 100 compute hours a month and suspends the database only after 5 minutes
without a query. The retry job (every 30 s) and the reminder job (every 60 s) would keep it awake
around the clock and use the month's hours up in about 17 days.

`IdleGate` lets those jobs run normally for `active_s` after the last activity: a restart, an
accepted POST under /api/ (every customer, desk, demo and webhook event is one), or a job pass that
changed something. After that each job runs once per `idle_s`, so a late retry or reminder waits
for at most that long.
"""
from __future__ import annotations

import time
from typing import Callable


class IdleGate:
    def __init__(self, active_s: float, idle_s: float, clock: Callable[[], float] = time.monotonic):
        self.active_s = active_s
        self.idle_s = idle_s
        self.clock = clock
        self._last_activity = clock()  # a restart counts: work may be waiting from before it
        self._last_run: dict[str, float] = {}

    def touch(self) -> None:
        self._last_activity = self.clock()

    def due(self, job: str) -> bool:
        """True when `job` may run now. A True answer counts as a run."""
        now = self.clock()
        last = self._last_run.get(job)
        if now - self._last_activity >= self.active_s and last is not None and now - last < self.idle_s:
            return False
        self._last_run[job] = now
        return True


class ActivityMiddleware:
    """Pure ASGI: an API write that passed console auth marks the service active. Reads don't, so
    health pings and page loads never keep the database awake."""

    def __init__(self, app, gate: IdleGate):
        self.app = app
        self.gate = gate

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"].startswith("/api/"):
            self.gate.touch()
        await self.app(scope, receive, send)
