"""B-05 + B-fix4: rate-budget headroom, polling (status=open, cursor, headroom), the pincode
cache, the start route's conditional shipment read and the start/message route fixes
(R-04 F2, F7; silent-failure M2, M5; L3)."""
import json
import logging
import threading
import time
import types
from copy import deepcopy

import httpx
import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from app.api import eval as eval_api
from app.db import session_scope
from app.ingest.poller import PollState, poll_once
from app.locks import conversation_lock
from app.models import Shipment, TimelineEvent
from app.tms.client import Deadline, RateLimiter, TmsClient, TmsError
from tests.conftest import ECHO_ORCHESTRATOR, make_hooks, new_sandbox_awb, scale_settings


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _ship(awb):
    return {"awb": awb, "status": "NDR", "next_attempt": None, "opted_out": False, "timeline": []}


# ------------------------------------------------------------------ limiter headroom

def test_limiter_headroom_keeps_slots_for_writes():
    clock = FakeClock()
    lim = RateLimiter(10, clock=clock, sleep=lambda s: None)
    for _ in range(7):
        lim.acquire(timeout=0, headroom=3)
    with pytest.raises(TmsError) as e:
        lim.acquire(timeout=0, headroom=3)  # a read would eat into the 3 kept slots
    assert e.value.deadline_exceeded and e.value.attempts == 0
    assert lim.try_acquire(headroom=3) is False and lim.free() == 3
    for _ in range(3):
        lim.acquire(timeout=0)  # writes (headroom 0) use the kept slots
    assert lim.free() == 0
    clock.t += 61
    assert lim.try_acquire(headroom=3) and lim.free() == 9


def test_headroom_never_blocks_a_tiny_limiter():
    lim = RateLimiter(1, clock=FakeClock(), sleep=lambda s: None)
    assert lim.try_acquire(headroom=8)  # capped at max_calls - 1: one slot stays usable


def test_reads_default_to_write_headroom_and_writes_use_the_rest(monkeypatch):
    scale_settings(monkeypatch, tms_write_headroom=4)
    seen = []

    def handler(req):
        seen.append(req.method)
        if req.method == "POST":
            return httpx.Response(200, json={"awb": "H1", "status": "RTO_CONFIRMED", "next_attempt": None, "address": {},
                                             "payment_mode": "COD", "payment_link": None, "opted_out": False})
        return httpx.Response(200, json=_ship("H1"))

    lim = RateLimiter(10, clock=FakeClock(), sleep=lambda s: None)
    client = TmsClient("sk_test_headroom", http=httpx.Client(base_url="http://t", transport=httpx.MockTransport(handler)), limiter=lim)
    for _ in range(6):
        client.get_shipment("H1", deadline=Deadline(1))
    with pytest.raises(TmsError) as e:
        client.get_shipment("H1", deadline=Deadline(1))
    assert e.value.deadline_exceeded and e.value.attempts == 0
    assert client.write("rto", "H1", {"reason": "r"}, "ndr-k1", deadline=Deadline(30)).status == 200
    client.get_shipment("H1", deadline=Deadline(1), headroom=0)  # the write path's own reads may use them too
    assert seen.count("GET") == 7 and seen.count("POST") == 1


def test_wait_false_skips_without_a_request():
    lim = RateLimiter(10, clock=FakeClock(), sleep=lambda s: None)
    for _ in range(5):
        lim.acquire()
    client = TmsClient("sk_test_skip", limiter=lim,
                       http=httpx.Client(base_url="http://t", transport=httpx.MockTransport(lambda r: pytest.fail("no request expected"))))
    with pytest.raises(TmsError) as e:
        client.get_shipment("X", headroom=6, wait=False)
    assert e.value.budget_skipped and e.value.attempts == 0 and client.stats["requests"] == 0


# ------------------------------------------------------------------ polling (AC1, AC2)

class FakeFeed:
    """A TMS NDR feed of `n` items, 50 per page, recording every request."""

    def __init__(self, seed_items, per_page=50):
        self.items = list(seed_items)
        self.per_page = per_page
        self.requests = []

    def handler(self, req):
        self.requests.append(dict(req.url.params))
        if req.url.path != "/v1/ndr":
            return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "x"}})
        page = int(req.url.params.get("page", 1))
        start = (page - 1) * self.per_page
        chunk = self.items[start:start + self.per_page]
        nxt = page + 1 if start + self.per_page < len(self.items) else None
        return httpx.Response(200, json={"data": deepcopy(chunk), "page": page, "per_page": self.per_page,
                                         "total": len(self.items), "next_page": nxt})


def _feed_items(prefix, n):
    import mock_tms.server as srv

    out = []
    for i in range(n):
        it = deepcopy(srv.SEED[i % len(srv.SEED)])
        it["awb"], it["ndr_id"] = f"{prefix}{i:05d}", f"{prefix}N{i:05d}"
        out.append(it)
    return out


def _feed_client(feed, key, limiter=None):
    return TmsClient(key, http=httpx.Client(base_url="http://t", transport=httpx.MockTransport(feed.handler)),
                     limiter=limiter or RateLimiter(10**6), sleep=lambda s: None)


def test_poll_headroom_skips_cycle_and_agent_traffic_proceeds():
    """AC1: fewer than `headroom` slots free -> the poll cycle makes 0 requests."""
    feed = FakeFeed(_feed_items("PHR", 60))
    lim = RateLimiter(28, clock=FakeClock(), sleep=lambda s: None)
    for _ in range(13):
        lim.acquire()  # 15 free < 16 + 1
    client = _feed_client(feed, "sk_test_poll_headroom", lim)
    state = PollState()
    with session_scope() as s:
        stats = poll_once(s, client, state=state, max_pages=5, headroom=16)
    assert stats["pages"] == 0 and stats["skipped_budget"] is True and feed.requests == []
    assert state.page == 1 and not state.caught_up
    client.get_ndr_page(1)  # an agent read still gets a slot (read headroom 8)
    assert len(feed.requests) == 1


def test_poll_open_only_cursor_and_appended_ndrs():
    """AC2: status=open on every request; catch-up capped per cycle; then reads from the cursor
    page onward, ingests an NDR appended to the last page, and loses nothing when a closed
    NDR leaves an earlier page."""
    key = "sk_test_poll_cursor"
    feed = FakeFeed(_feed_items("PCU", 260))  # 6 pages
    client = _feed_client(feed, key)
    state = PollState()
    cap = 4
    with session_scope() as s:
        first = poll_once(s, client, state=state, max_pages=cap)
        assert first["pages"] == cap and not state.caught_up and state.page == 5
        second = poll_once(s, client, state=state, max_pages=cap)
        assert second["pages"] == 2 and state.caught_up and state.page == 6
        assert len(feed.requests) == 6 and all(r.get("status") == "open" for r in feed.requests)

        # Fresh NDRs are appended to the last page.
        feed.items += _feed_items("PCUNEW", 1)
        n_before = len(feed.requests)
        third = poll_once(s, client, state=state, max_pages=cap)
        pages_read = [int(r["page"]) for r in feed.requests[n_before:]]
        assert pages_read == [5, 6] and third["new"] == 1  # cursor - 1 onward, not from page 1

        # A closed NDR leaves page 1: offsets shift by one, the step back still sees everything.
        del feed.items[0]
        feed.items += _feed_items("PCUNEW2", 1)
        n_before = len(feed.requests)
        fourth = poll_once(s, client, state=state, max_pages=cap)
        assert fourth["new"] == 1 and len(feed.requests) - n_before <= cap
        assert all(r.get("status") == "open" for r in feed.requests)
        from app.tms.client import key_fingerprint

        awbs = set(s.exec(select(Shipment.awb).where(Shipment.tenant == key_fingerprint(key))).all())
    assert {"PCUNEW00000", "PCUNEW200000"} <= awbs and len(awbs) == 262


def test_poll_cursor_moves_back_when_the_feed_shrinks():
    feed = FakeFeed(_feed_items("PSH", 160))  # 4 pages
    client = _feed_client(feed, "sk_test_poll_shrink")
    state = PollState()
    with session_scope() as s:
        poll_once(s, client, state=state, max_pages=10)
        assert state.caught_up and state.page == 4
        del feed.items[:110]  # 50 left: 1 page
        poll_once(s, client, state=state, max_pages=10)
    assert state.page == 1


def test_poll_job_runs_less_often_once_caught_up(monkeypatch):
    from app.config import Settings
    from app.main import _make_poll_job
    import app.ingest.poller as poller

    calls = []

    def fake_poll_once(session, client, *, state, max_pages, headroom):
        calls.append((max_pages, headroom))
        state.caught_up = True
        return {}

    monkeypatch.setattr(poller, "poll_once", fake_poll_once)
    clock = FakeClock()
    job = _make_poll_job(Settings(_env_file=None, tms_api_key="sk_test_poll_job", poll_enabled=True, poll_idle_interval_s=300), clock=clock)
    job()
    job()  # caught up: skipped
    clock.t += 301
    job()
    assert calls == [(5, 16), (5, 16)]


# ------------------------------------------------------------------ pincode cache (AC5)

def test_second_serviceability_check_within_ttl_makes_no_request(monkeypatch):
    scale_settings(monkeypatch, pincode_cache_ttl_s=100)
    seen = []

    def handler(req):
        seen.append(req.url.path)
        if req.url.path.endswith("/999999"):
            return httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "x"}})
        return httpx.Response(200, json={"pincode": req.url.path.rsplit("/", 1)[-1], "valid": True, "serviceable": True})

    clock = FakeClock()
    client = TmsClient("sk_test_pincache", http=httpx.Client(base_url="http://t", transport=httpx.MockTransport(handler)),
                       limiter=RateLimiter(10**6), sleep=lambda s: None, max_retries=0, clock=clock)
    assert client.pincode_serviceable("560038") is True
    assert client.pincode_serviceable("560038") is True
    assert client.get_pincode("560038")["serviceable"] is True
    assert len(seen) == 1 and client.stats["pincode_cache_hits"] == 2
    clock.t += 101  # TTL over
    client.pincode_serviceable("560038")
    assert len(seen) == 2
    for _ in range(2):  # failures are never cached
        with pytest.raises(TmsError):
            client.get_pincode("999999")
    assert len(seen) == 4


# ------------------------------------------------------------------ start route (F2 b, M2, M5, F7)

def _capture_orchestrator(captured):
    def start(session, shipment, *, channel, tms_api_key=None, tms_shipment=None, now=None, tms_state_unknown=False):
        captured.append({"tms_shipment": tms_shipment, "tms_state_unknown": tms_state_unknown})
        return ECHO_ORCHESTRATOR.start_conversation(session, shipment, channel=channel, tms_api_key=tms_api_key)

    return types.SimpleNamespace(start_conversation=start, handle_customer_message=ECHO_ORCHESTRATOR.handle_customer_message,
                                 tick=ECHO_ORCHESTRATOR.tick)


def test_start_skips_shipment_read_when_budget_is_low_and_says_state_unknown(mock_tms, monkeypatch):
    srv, http = mock_tms
    key = http.post("/v1/sandbox/tenants", json={"name": "budget"}).json()["api_key"]
    awb = new_sandbox_awb(http, key)
    lim = RateLimiter(28)
    for _ in range(12):
        lim.acquire()  # 16 free: get_ndr (read headroom 8) fits, the optional read (headroom 16) does not
    captured = []
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=http, limiter=lim, sleep=lambda s: None), _capture_orchestrator(captured))
    r = api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
    assert r.status_code == 200 and set(r.json()) == {"conversation_id", "messages"}
    assert captured == [{"tms_shipment": None, "tms_state_unknown": True}]
    assert lim.free() == 15  # exactly one request: the NDR read
    with session_scope() as s:
        sid = s.exec(select(Shipment.id).where(Shipment.awb == awb)).one()
        ev = [json.loads(e.detail_json) for e in s.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == sid, TimelineEvent.type == "tms_read_failed")).all()]
    assert ev and ev[-1]["call"] == "get_shipment" and ev[-1]["skipped"] == "rate_budget"


def test_start_with_budget_reads_the_shipment_and_state_is_known(mock_tms, monkeypatch):
    srv, http = mock_tms
    key = http.post("/v1/sandbox/tenants", json={"name": "budget-ok"}).json()["api_key"]
    awb = new_sandbox_awb(http, key)
    captured = []
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=http, limiter=RateLimiter(28), sleep=lambda s: None), _capture_orchestrator(captured))
    assert api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key}).status_code == 200
    assert captured[0]["tms_state_unknown"] is False and captured[0]["tms_shipment"]["awb"] == awb


def test_start_hint_only_for_orchestrators_that_accept_it(mock_tms, monkeypatch):
    """An orchestrator without the `tms_state_unknown` keyword is not passed it (no TypeError)."""
    srv, http = mock_tms

    def start(session, shipment, *, channel, tms_api_key=None, tms_shipment=None, now=None):
        return ECHO_ORCHESTRATOR.start_conversation(session, shipment, channel=channel, tms_api_key=tms_api_key)

    orch = types.SimpleNamespace(start_conversation=start, handle_customer_message=ECHO_ORCHESTRATOR.handle_customer_message, tick=ECHO_ORCHESTRATOR.tick)

    def builder(k):
        c = TmsClient(k, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None, max_retries=0)
        c.get_shipment = lambda *a, **kw: (_ for _ in ()).throw(TmsError("TMS 500", status=500, retryable=True))
        return c

    api = make_hooks(monkeypatch, builder, orch)
    key = http.post("/v1/sandbox/tenants", json={"name": "nokw"}).json()["api_key"]
    assert api.post("/api/eval/conversations", json={"awb": new_sandbox_awb(http, key), "tms_api_key": key}).status_code == 200


def test_start_unparseable_ndr_is_502_logged_at_error(mock_tms, monkeypatch, caplog):
    """M5: a 2xx with an unreadable body is a TMS error (502), not 'unavailable' (503)."""
    srv, http = mock_tms
    garbage = httpx.Client(base_url="http://t", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"unexpected": True})))
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=garbage, limiter=RateLimiter(10**6), sleep=lambda s: None))
    caplog.set_level(logging.ERROR, logger="app.eval")
    r = api.post("/api/eval/conversations", json={"awb": "SHAPE1", "tms_api_key": "sk_test_shape"})
    assert (r.status_code, r.json()) == (502, {"detail": "tms_error"})
    assert any(rec.levelno == logging.ERROR and "unparseable" in rec.getMessage() for rec in caplog.records)
    assert "sk_test_shape" not in caplog.text


def test_simultaneous_starts_on_a_new_awb_both_succeed(mock_tms, monkeypatch):
    """R-04 F7: the second insert of the same (tenant, AWB) hits the unique constraint; the start
    re-runs and finds the row instead of answering 500."""
    srv, http = mock_tms
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None))
    key = http.post("/v1/sandbox/tenants", json={"name": "race"}).json()["api_key"]
    awb = new_sandbox_awb(http, key)
    real = eval_api.upsert_ndr
    calls = []

    def racing_upsert(session, tenant, ndr, source="poll"):
        calls.append(1)
        if len(calls) == 1:
            with session_scope() as other:  # the competing start commits the row first
                real(other, tenant, ndr, source=source)
            raise IntegrityError("INSERT shipment", {}, Exception("UNIQUE constraint failed"))
        return real(session, tenant, ndr, source=source)

    monkeypatch.setattr(eval_api, "upsert_ndr", racing_upsert)
    r1 = api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
    r2 = api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
    assert r1.status_code == r2.status_code == 200
    with session_scope() as s:
        assert len(s.exec(select(Shipment).where(Shipment.awb == awb)).all()) == 1


def test_threaded_simultaneous_starts_both_200(mock_tms, monkeypatch):
    srv, http = mock_tms
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None))
    key = http.post("/v1/sandbox/tenants", json={"name": "race2"}).json()["api_key"]
    for _ in range(3):
        awb = new_sandbox_awb(http, key)
        barrier, out = threading.Barrier(2), []

        def go():
            barrier.wait(5)
            out.append(api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key}).status_code)

        ts = [threading.Thread(target=go) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert out == [200, 200]


# ------------------------------------------------------------------ message route (L3, M1)

def test_conversation_busy_past_the_bounded_wait_is_503(mock_tms, monkeypatch):
    srv, http = mock_tms
    scale_settings(monkeypatch, conversation_lock_wait_s=0.2)
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None))
    key = http.post("/v1/sandbox/tenants", json={"name": "busy"}).json()["api_key"]
    cid = api.post("/api/eval/conversations", json={"awb": new_sandbox_awb(http, key), "tms_api_key": key}).json()["conversation_id"]
    with conversation_lock(cid):
        t0 = time.monotonic()
        r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hi"})
        took = time.monotonic() - t0
    assert (r.status_code, r.json(), r.headers.get("retry-after")) == (503, {"detail": "conversation_busy"}, "5")
    assert took < 2.0
    assert api.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hi"}).status_code == 200


def test_500_log_has_error_id_and_frames_but_no_message(mock_tms, monkeypatch, caplog):
    srv, http = mock_tms

    def raiser(*a, **k):
        raise RuntimeError("secret-detail-xyz")

    orch = types.SimpleNamespace(start_conversation=ECHO_ORCHESTRATOR.start_conversation, handle_customer_message=raiser, tick=ECHO_ORCHESTRATOR.tick)
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None), orch)
    key = http.post("/v1/sandbox/tenants", json={"name": "m1"}).json()["api_key"]
    cid = api.post("/api/eval/conversations", json={"awb": new_sandbox_awb(http, key), "tms_api_key": key}).json()["conversation_id"]
    caplog.set_level(logging.INFO)
    r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hi"})
    assert (r.status_code, r.json()) == (500, {"detail": "internal_error"})
    line = next(rec.getMessage() for rec in caplog.records if rec.levelno == logging.ERROR and rec.name == "app.eval")
    assert "error_id=" in line and "type=RuntimeError" in line and "eval.py:" in line and "_handle" in line
    assert "secret-detail-xyz" not in caplog.text
