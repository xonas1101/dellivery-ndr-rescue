"""B-10 bug fix: hooks + chaos gold seed 31, CONV284 got a 503.

The 503 came from the start route: six chaos 500s in a row on `GET /v1/ndr` used up the client's
retries (the harness client does not sleep between attempts) with most of the 20 s start deadline
left. The start now makes one more round of the NDR read in that case. Also hardened: only the
conversation-lock acquisition of the message route is `conversation_busy`; a shipment-lock wait
inside a turn ends in an honest `unconfirmed` reply with 200.
"""
import threading
import time
import types

from sqlmodel import select

from app.api import eval as eval_api
from app.db import session_scope
from app.locks import LockBusy, shipment_lock
from app.models import Conversation, Shipment, TimelineEvent
from app.tms.client import RateLimiter, TmsClient, TmsError
from tests.conftest import ECHO_ORCHESTRATOR, make_hooks, new_sandbox_awb, next_valid_day, scale_settings, write_orchestrator


def _builder(http, fail_ndr_rounds: list[int] | None = None):
    """Clients on the in-process mock; `fail_ndr_rounds[0]` get_ndr rounds fail with an all-500 TmsError."""
    def build(key):
        c = TmsClient(key, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None)
        if fail_ndr_rounds is not None:
            real = c.get_ndr

            def get_ndr(awb, deadline=None, **kw):
                if fail_ndr_rounds[0] > 0:
                    fail_ndr_rounds[0] -= 1
                    raise TmsError("INTERNAL", status=500, retryable=True, attempts=6, uncertain=True)
                return real(awb, deadline=deadline, **kw)

            c.get_ndr = get_ndr
        return c
    return build


def _day_month(iso: str) -> str:
    from datetime import date

    return date.fromisoformat(iso).strftime("%d %B")  # e.g. "24 December": the NLU reads it


def _key(http):
    return http.post("/v1/sandbox/tenants", json={"name": "busy"}).json()["api_key"]


def test_start_survives_one_all_500_round(mock_tms, monkeypatch):
    srv, http = mock_tms
    rounds = [1]
    api = make_hooks(monkeypatch, _builder(http, rounds))
    key = _key(http)
    r = api.post("/api/eval/conversations", json={"awb": new_sandbox_awb(http, key), "tms_api_key": key})
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"conversation_id", "messages"} and rounds == [0]


def test_start_is_still_503_after_two_all_500_rounds(mock_tms, monkeypatch):
    srv, http = mock_tms
    rounds = [2]
    api = make_hooks(monkeypatch, _builder(http, rounds))
    key = _key(http)
    r = api.post("/api/eval/conversations", json={"awb": new_sandbox_awb(http, key), "tms_api_key": key})
    assert r.status_code == 503 and r.json() == {"detail": "tms_unavailable"} and r.headers["retry-after"] == "5"
    assert rounds == [0]  # bounded: exactly two rounds


def test_start_does_not_retry_4xx_or_429(mock_tms, monkeypatch):
    calls = []

    class C:
        tenant = "t"

        def get_ndr(self, awb, deadline=None, **kw):
            calls.append(1)
            raise TmsError("RATE", status=429, retryable=True, attempts=6)

    deadline = eval_api.Deadline(20.0)
    try:
        eval_api._read_ndr(C(), "AWB1", deadline)
    except TmsError as e:
        assert e.status == 429
    assert calls == [1]
    calls.clear()

    class D(C):
        def get_ndr(self, awb, deadline=None, **kw):
            calls.append(1)
            raise TmsError("NOT_FOUND", status=404, retryable=False, attempts=1)

    try:
        eval_api._read_ndr(D(), "AWB1", deadline)
    except TmsError as e:
        assert e.status == 404
    assert calls == [1]


def test_start_does_not_retry_without_time_left(monkeypatch):
    calls = []

    class C:
        def get_ndr(self, awb, deadline=None, **kw):
            calls.append(1)
            raise TmsError("INTERNAL", status=500, retryable=True, attempts=6)

    try:
        eval_api._read_ndr(C(), "AWB1", eval_api.Deadline(0.5))
    except TmsError:
        pass
    assert calls == [1]


def test_lockbusy_inside_a_turn_is_500_not_503(mock_tms, monkeypatch):
    srv, http = mock_tms

    def handle(session, client, conversation, text, *, now=None):
        raise LockBusy()

    orch = types.SimpleNamespace(start_conversation=ECHO_ORCHESTRATOR.start_conversation, handle_customer_message=handle,
                                 tick=ECHO_ORCHESTRATOR.tick)
    api = make_hooks(monkeypatch, _builder(http), orch)
    key = _key(http)
    cid = api.post("/api/eval/conversations", json={"awb": new_sandbox_awb(http, key), "tms_api_key": key}).json()["conversation_id"]
    r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": "yes"})
    assert r.status_code == 500 and r.json() == {"detail": "internal_error"}


def _hold_shipment_lock(cid, seconds):
    with session_scope() as s:
        sh = s.get(Shipment, s.get(Conversation, cid).shipment_id)
        tenant, awb = sh.tenant, sh.awb
    held = threading.Event()

    def run():
        with shipment_lock(tenant, awb):
            held.set()
            time.sleep(seconds)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    assert held.wait(5)
    return t


def test_confirming_turn_with_the_shipment_lock_held_elsewhere_is_200_and_honest(mock_tms, monkeypatch):
    """Another thread (the retry job, reconcile or auto-start) holds the shipment lock while the
    customer confirms: the turn waits up to the write deadline, then answers 200 `unconfirmed`."""
    srv, http = mock_tms
    scale_settings(monkeypatch, write_deadline_s=1.0)
    api = make_hooks(monkeypatch, _builder(http), write_orchestrator())
    key = _key(http)
    cid = api.post("/api/eval/conversations", json={"awb": new_sandbox_awb(http, key), "tms_api_key": key}).json()["conversation_id"]
    t = _hold_shipment_lock(cid, 2.5)
    r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": f"book {next_valid_day(1)} morning"})
    t.join()
    assert r.status_code == 200, r.text
    assert r.json() == {"messages": [{"text": "result=unconfirmed op=None"}]}
    with session_scope() as s:
        ev = s.exec(select(TimelineEvent).where(TimelineEvent.conversation_id == cid,
                                                TimelineEvent.type == "writeback_unconfirmed")).all()
    assert len(ev) == 1 and '"shipment_lock_timeout"' in ev[0].detail_json


def test_real_orchestrator_confirm_with_the_shipment_lock_held_is_an_honest_200(mock_tms, monkeypatch):
    from app.agent import orchestrator

    srv, http = mock_tms
    scale_settings(monkeypatch, write_deadline_s=1.0)
    api = make_hooks(monkeypatch, _builder(http), orchestrator)
    key = _key(http)
    cid = api.post("/api/eval/conversations", json={"awb": new_sandbox_awb(http, key), "tms_api_key": key}).json()["conversation_id"]
    r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": f"Please deliver on {_day_month(next_valid_day(2))} in the morning"})
    assert r.status_code == 200
    with session_scope() as s:
        state = s.get(Conversation, cid).state
    assert state == "AWAITING_CONFIRMATION", r.json()
    t = _hold_shipment_lock(cid, 2.5)
    r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Yes, correct"})
    t.join()
    assert r.status_code == 200, r.text
    texts = [m["text"] for m in r.json()["messages"]]
    assert texts
    with session_scope() as s:
        conv = s.get(Conversation, cid)
        evs = s.exec(select(TimelineEvent).where(TimelineEvent.conversation_id == cid)).all()
    types_ = [e.type for e in evs]
    assert conv.outcome != "reattempt"  # never claimed as booked
    unconfirmed = [e for e in evs if e.type == "writeback_unconfirmed"]
    assert len(unconfirmed) == 1 and '"shipment_lock_timeout"' in unconfirmed[0].detail_json
    assert "write_not_sent" in types_  # landed "no": nothing reached the TMS (C1.3 rules 6, 14)
