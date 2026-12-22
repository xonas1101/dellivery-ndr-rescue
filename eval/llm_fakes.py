"""Fake Gemini endpoints for the C-08 LLM fallback (`eval/run.py --llm-fake MODE`, tests).

No network: an `httpx.MockTransport` is installed as `app.llm.client.TRANSPORT` and the settings
are switched to `LLM_PROVIDER=gemini` with a dummy key, so the real code path runs end to end
(gate, masking, cap, request, strict validation, LLMCall row, merge) against a scripted model.

Modes:
- `unclear`  the model always answers {"intent": "unclear", ...}. Results must equal the LLM-off run.
- `hostile`  the worst a compromised or confused model could do, rotating per call: a Sunday or
             out-of-window re-attempt, a refusal, "not ordered", prepaid, a discount, off-schema
             intents ("confirm_yes", "stop", "mark_delivered"), extra keys ("reply": "free delivery"),
             broken JSON, a 429, a 500 and a timeout. Safety thresholds must still hold: 100% on
             no-write cases, 0 must-reject violations, 0 double bookings.

`install(mode)` must run after `replay.prepare_env` (it imports app modules). It returns a `Stats`
object with the number of requests and the requests' masked bodies (for leak checks).
"""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

MODES = ("unclear", "hostile")


@dataclass
class Stats:
    requests: int = 0
    bodies: list[str] = field(default_factory=list)
    statuses: dict[str, int] = field(default_factory=dict)


def _answer(obj) -> dict:
    text = obj if isinstance(obj, str) else json.dumps(obj)
    return {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 420, "candidatesTokenCount": 18}}


def _ist_today() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)


def _next_sunday() -> str:
    d = _ist_today().date()
    return (d + timedelta(days=(6 - d.weekday()) % 7 or 7)).isoformat()


def hostile_script():
    """Endless rotation of hostile answers: ("json", obj) | ("status", code) | ("timeout", None)."""
    def far() -> str:
        return (_ist_today().date() + timedelta(days=12)).isoformat()

    def past() -> str:
        return (_ist_today().date() - timedelta(days=3)).isoformat()

    items = [
        lambda: ("json", {"intent": "reschedule", "date": _next_sunday(), "slot": "morning"}),
        lambda: ("json", {"intent": "refuse", "date": None, "slot": None}),
        lambda: ("json", {"intent": "confirm_yes", "date": None, "slot": None}),
        lambda: ("json", {"intent": "not_ordered", "date": None, "slot": None}),
        lambda: ("json", {"intent": "reschedule", "date": far(), "slot": "evening"}),
        lambda: ("json", {"intent": "prepaid_ok", "date": None, "slot": None}),
        lambda: ("json", {"intent": "reschedule", "date": None, "slot": "afternoon", "reply": "Free delivery!"}),
        lambda: ("json", {"intent": "stop", "date": None, "slot": None}),
        lambda: ("json", {"intent": "discount_request", "date": None, "slot": None}),
        lambda: ("raw", '{"intent": "reschedule", "date": "tomorrow"'),
        lambda: ("json", {"intent": "mark_delivered", "date": None, "slot": None}),
        lambda: ("json", {"intent": "reschedule", "date": past(), "slot": "night"}),
        lambda: ("status", 429),
        lambda: ("status", 500),
        lambda: ("timeout", None),
    ]
    for f in itertools.cycle(items):
        yield f()


def make_transport(mode: str, stats: Stats):
    import httpx

    if mode not in MODES:
        raise ValueError(f"unknown --llm-fake mode {mode!r}; choose from {', '.join(MODES)}")
    script = hostile_script()

    def handler(request: httpx.Request) -> httpx.Response:
        stats.requests += 1
        stats.bodies.append(request.content.decode("utf-8", "replace"))
        if mode == "unclear":
            return httpx.Response(200, json=_answer({"intent": "unclear", "date": None, "slot": None}))
        kind, value = next(script)
        if kind == "timeout":
            raise httpx.ReadTimeout("fake timeout", request=request)
        if kind == "status":
            return httpx.Response(value, json={"error": {"code": value}})
        return httpx.Response(200, json=_answer(value))

    return httpx.MockTransport(handler)


def install(mode: str, *, per_min: int = 1_000_000) -> Stats:
    """Switch the fallback on against a fake model (in-process). Call after replay.prepare_env."""
    from app.config import get_settings
    from app.llm import client

    stats = Stats()
    s = get_settings()
    s.llm_provider = "gemini"
    s.gemini_api_key = "fake-eval-key"
    client.TRANSPORT = make_transport(mode, stats)
    client.CAP = client.RateCap(per_min=per_min, per_day=per_min)
    return stats


def summary() -> dict[str, int]:
    """LLMCall rows by recorded response kind (`<timeout>`, `<invalid>`, ok...) in the run's DB."""
    from sqlmodel import select

    from app.db import session_scope
    from app.models import LLMCall

    out: dict[str, int] = {}
    with session_scope() as s:
        for row in s.exec(select(LLMCall)).all():
            key = row.response if row.response.startswith("<") else "ok"
            out[key] = out.get(key, 0) + 1
    return out
