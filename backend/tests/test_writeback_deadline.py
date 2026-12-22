"""B-04: the D10 write deadline (CONTRACTS C2.3, C1.2, C3.4), R-01 N1/N2, the limiter timeout.

Hang tests run against `live_mock` (uvicorn on a local port) because the in-process
TestClient transport ignores httpx timeouts. Settings are scaled down per test.
"""
import json
import time

import httpx
import pytest
from sqlmodel import select

from app import locks
from app.db import session_scope
from app.ingest.service import upsert_ndr
from app.models import Shipment, TimelineEvent, WritebackOp
from app.tms.client import Deadline, RateLimiter, TmsClient, TmsError
from app.writeback import outbox
from tests.conftest import make_hooks, new_sandbox_awb, next_valid_day, scale_settings, write_orchestrator

D1 = {"date": next_valid_day(1), "slot": "morning"}

# AC10 scaling: client attempt timeout 0.5 s, WRITE_DEADLINE_S 3, read-back reserve 1 s.
WRITE_DEADLINE = 3.0
SCALED = dict(write_deadline_s=WRITE_DEADLINE, tms_write_attempt_timeout_s=0.5, readback_reserve_s=1.0,
              tms_timeout_s=0.5, tms_read_deadline_s=1.0, start_deadline_s=3.0)


def _live_client(url, key, **kw):
    kw.setdefault("max_retries", 50)  # the deadline, not the retry count, ends the loop
    return TmsClient(key, http=httpx.Client(base_url=url), limiter=RateLimiter(10**6), base_backoff_s=0.05, max_backoff_s=0.2, **kw)


def _events(s, sid, type_):
    return [json.loads(e.detail_json) for e in s.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == sid, TimelineEvent.type == type_)).all()]


def _bookings(http, key, awb):
    return http.get(f"/v1/_debug/shipments/{awb}", params={"api_key": key}).json()["reattempts_since_failure"]


@pytest.fixture
def live(live_mock, monkeypatch):
    srv, url = live_mock
    scale_settings(monkeypatch, **SCALED)
    http = httpx.Client(base_url=url)
    key = http.post("/v1/sandbox/tenants", json={"name": "deadline"}).json()["api_key"]
    return srv, url, http, key


def _shipment(s, client, http, key, reason="CUSTOMER_NOT_REACHABLE") -> Shipment:
    awb = new_sandbox_awb(http, key, reason)
    sh, _ = upsert_ndr(s, client.tenant, client.get_ndr(awb))
    s.commit()
    return sh


# ------------------------------------------------------------------ primitives

def test_deadline_counts_down_and_expires():
    d = Deadline(0.05)
    assert 0 < d.remaining() <= 0.05 and not d.expired
    time.sleep(0.07)
    assert d.remaining() == 0.0 and d.expired


def test_limiter_without_slot_in_time_raises_and_sends_nothing(mock_tms):
    """AC14."""
    srv, http = mock_tms
    key = http.post("/v1/sandbox/tenants").json()["api_key"]
    lim = RateLimiter(1)
    lim.acquire()
    t0 = time.monotonic()
    with pytest.raises(TmsError) as e:
        lim.acquire(timeout=0.2)
    assert e.value.deadline_exceeded and e.value.attempts == 0 and not e.value.uncertain
    client = TmsClient(key, http=http, limiter=lim)
    with pytest.raises(TmsError) as e2:
        client.get_shipment("ANY1", deadline=Deadline(0.2))
    assert e2.value.deadline_exceeded and e2.value.attempts == 0
    assert time.monotonic() - t0 < 0.5  # no slot frees within the deadline: no wait at all
    assert client.stats["requests"] == 0 and len(srv.TENANTS[key].calls) == 0  # the mock saw nothing


def test_attempt_timeout_is_split_and_capped_by_time_left():
    seen = []

    def handler(req):
        seen.append(req.extensions["timeout"])
        return httpx.Response(200, json={"awb": "A1", "status": "NDR", "next_attempt": None, "timeline": []})

    client = TmsClient("sk_test_split", http=httpx.Client(base_url="http://t", transport=httpx.MockTransport(handler)), limiter=RateLimiter(100))
    client.get_shipment("A1", deadline=Deadline(1.5))
    t = seen[0]
    assert t["connect"] <= 1.5 and t["read"] <= 1.5 and t["read"] > 1.0 and t["pool"] == t["read"]
    client.get_shipment("A1", deadline=Deadline(9.0))
    assert seen[1]["connect"] == 2.0 and seen[1]["read"] <= 9.0


def test_backoff_never_sleeps_past_the_deadline():
    sleeps = []
    client = TmsClient("sk_test_backoff", limiter=RateLimiter(100), sleep=sleeps.append, base_backoff_s=10, max_backoff_s=10,
                       http=httpx.Client(base_url="http://t", transport=httpx.MockTransport(lambda r: httpx.Response(500, json={}))))
    with pytest.raises(TmsError) as e:
        client.get_shipment("A1", deadline=Deadline(0.5))
    assert e.value.deadline_exceeded and e.value.uncertain
    assert all(s < 0.5 for s in sleeps)


# ------------------------------------------------------------------ AC10: hangs, through the hooks

def test_only_the_write_hangs_message_returns_in_time_and_is_verified(live, monkeypatch):
    srv, url, http, key = live
    api = make_hooks(monkeypatch, lambda k: _live_client(url, k), write_orchestrator())
    awb = new_sandbox_awb(http, key)
    cid = api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key}).json()["conversation_id"]
    monkeypatch.setattr(srv, "HANG_WRITE_RATE", 1.0)
    monkeypatch.setattr(srv, "HANG_S", 5.0)
    t0 = time.monotonic()
    r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": f"book {D1['date']} {D1['slot']}"})
    elapsed = time.monotonic() - t0
    print(f"\nAC10 write-hang: {elapsed:.2f}s (deadline {WRITE_DEADLINE}s) -> {r.json()}")
    assert r.status_code == 200 and elapsed <= WRITE_DEADLINE + 1.0
    assert r.json()["messages"][0]["text"].startswith("result=verified")
    with session_scope() as s:
        op = s.exec(select(WritebackOp).where(WritebackOp.conversation_id == cid)).one()
        assert op.status == "verified" and op.attempts >= 1 and op.executions == 1
    assert _bookings(http, key, awb) == 1


def test_write_and_read_back_fail_unconfirmed_then_same_key_books_once(live, monkeypatch):
    srv, url, http, key = live
    api = make_hooks(monkeypatch, lambda k: _live_client(url, k), write_orchestrator())
    awb = new_sandbox_awb(http, key)
    cid = api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key}).json()["conversation_id"]
    monkeypatch.setattr(srv, "HANG_WRITE_RATE", 1.0)
    monkeypatch.setattr(srv, "HANG_S", 5.0)
    monkeypatch.setattr(srv, "FAIL_READBACK", True)
    t0 = time.monotonic()
    r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": f"book {D1['date']} {D1['slot']}"})
    elapsed = time.monotonic() - t0
    print(f"\nAC10 write+read-back fail: {elapsed:.2f}s -> {r.json()}")
    assert r.status_code == 200 and elapsed <= WRITE_DEADLINE + 1.0
    assert r.json()["messages"][0]["text"].startswith("result=unconfirmed")
    with session_scope() as s:
        op = s.exec(select(WritebackOp).where(WritebackOp.conversation_id == cid)).one()
        assert op.status == "pending" and op.next_retry_at is not None
        ev = _events(s, op.shipment_id, "writeback_unconfirmed")[-1]
        assert ev["reason"] == "deadline" and ev["op_id"] == op.id and ev["deadline_s"] == WRITE_DEADLINE
        assert ev["idempotency_key"] == op.idempotency_key
        sid, key_before, op_id = op.shipment_id, op.idempotency_key, op.id
    # The TMS recovers; a later execute (the retry job's path) resumes under the same key.
    monkeypatch.setattr(srv, "HANG_WRITE_RATE", 0.0)
    monkeypatch.setattr(srv, "FAIL_READBACK", False)
    with session_scope() as s:
        sh = s.get(Shipment, sid)
        res = outbox.execute(s, _live_client(url, key), sh, "reattempt", D1, conversation_id=cid)
        ops = s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sid)).all()
    assert res.ok and res.op_id == op_id
    assert [o.idempotency_key for o in ops] == [key_before]
    assert _bookings(http, key, awb) == 1


def test_resent_write_after_unconfirmed_uses_the_same_idempotency_key(live, monkeypatch):
    """Same as above for a write without a pre-check: the retry is a replay of the same key."""
    srv, url, http, key = live
    client = _live_client(url, key)
    monkeypatch.setattr(srv, "HANG_WRITE_RATE", 1.0)
    monkeypatch.setattr(srv, "HANG_S", 5.0)
    monkeypatch.setattr(srv, "FAIL_READBACK", True)
    with session_scope() as s:
        sh = _shipment(s, client, http, key, "COD_NOT_READY")
        first = outbox.execute(s, client, sh, "prepaid", {})
        assert first.status == "unconfirmed"
        monkeypatch.setattr(srv, "HANG_WRITE_RATE", 0.0)
        monkeypatch.setattr(srv, "FAIL_READBACK", False)
        second = outbox.execute(s, client, sh, "prepaid", {})
        op = s.get(WritebackOp, second.op_id)
    assert second.status == "succeeded" and second.replayed and second.op_id == first.op_id
    assert op.executions == 2
    assert http.get("/v1/_debug/stats", params={"api_key": key}).json()["writes"]["prepaid"] == 1


def test_429_retry_after_60_reads_and_writes_stay_inside_their_caps(mock_tms, monkeypatch):
    srv, http = mock_tms
    scale_settings(monkeypatch, **SCALED)
    key = http.post("/v1/sandbox/tenants").json()["api_key"]
    client = TmsClient(key, http=http, limiter=RateLimiter(10**6))  # real sleep
    with session_scope() as s:
        sh = _shipment(s, client, http, key)
        monkeypatch.setattr(srv, "FORCE_429_RETRY_AFTER", 60)
        t0 = time.monotonic()
        with pytest.raises(TmsError) as e:
            client.get_shipment(sh.awb)  # default read deadline (scaled to 1 s)
        read_s = time.monotonic() - t0
        assert e.value.deadline_exceeded and e.value.status == 429
        timings = {}
        for action, payload in (("reattempt", D1), ("opt_out", {})):
            t0 = time.monotonic()
            res = outbox.execute(s, client, sh, action, payload)
            timings[action] = time.monotonic() - t0
            assert res.status == "unconfirmed", (action, res)
            assert s.get(WritebackOp, res.op_id).status == "pending"
    print(f"\nAC10 429: read {read_s:.2f}s (cap 1.0s), writes {timings} (deadline {WRITE_DEADLINE}s)")
    assert read_s <= 1.0 + 1.0
    assert all(t <= WRITE_DEADLINE + 1.0 for t in timings.values())
    assert http.get("/v1/_debug/stats", params={"api_key": key}).json()["writes"] == {}


# ------------------------------------------------------------------ AC13: R-01 N1 and N2

def test_n1_existing_pending_op_is_resent_under_same_key_as_one_execution(monkeypatch):
    """R-01 N1 (lead decision): re-send under the same key, inside the deadline; one execution
    however many HTTP attempts it takes."""
    scale_settings(monkeypatch, write_deadline_s=0.6, readback_reserve_s=0.2, tms_write_attempt_timeout_s=0.2)
    awb = "N1-AWB"
    e500 = httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "Upstream timeout"}})
    summary = {"awb": awb, "status": "RTO_CONFIRMED", "next_attempt": None, "address": {}, "payment_mode": "COD",
               "payment_link": None, "opted_out": False}
    phase = {"ok": False, "posts_after": 0}
    keys = []

    def handler(req):
        if req.method == "POST":
            keys.append(req.headers["idempotency-key"])
            if phase["ok"]:
                phase["posts_after"] += 1
                return e500 if phase["posts_after"] == 1 else httpx.Response(200, json=summary)
            return e500
        # GETs fail until the second write attempt, so the interim read-back (R-04 F3) cannot
        # short-circuit the re-send this test is about.
        if not phase["ok"] or phase["posts_after"] < 2:
            return e500
        return httpx.Response(200, json={**summary, "timeline": []})

    client = TmsClient("sk_test_n1", http=httpx.Client(base_url="http://t", transport=httpx.MockTransport(handler)),
                       limiter=RateLimiter(10**6), max_retries=100, base_backoff_s=0.02, max_backoff_s=0.05)
    with session_scope() as s:
        sh = Shipment(tenant=client.tenant, awb=awb, ndr_id="NDR-N1", brand="b", reason_code="CUSTOMER_REFUSED",
                      attempted_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc))
        s.add(sh)
        s.commit()
        first = outbox.execute(s, client, sh, "rto", {"reason": "CUSTOMER_REFUSED"})
        assert first.status == "unconfirmed"
        op = s.get(WritebackOp, first.op_id)
        assert (op.status, op.executions) == ("pending", 1)
        phase["ok"] = True
        second = outbox.execute(s, client, sh, "rto", {"reason": "CUSTOMER_REFUSED"})
        op = s.get(WritebackOp, second.op_id)
    assert second.status == "succeeded" and second.op_id == first.op_id
    assert op.executions == 2 and phase["posts_after"] == 2  # two HTTP attempts, one execution
    assert len(set(keys)) == 1 and keys[0] == op.idempotency_key


def test_n2_lock_timeout_changes_no_op_and_leaves_next_retry_at_null(mock_tms):
    srv, http = mock_tms
    key = http.post("/v1/sandbox/tenants").json()["api_key"]
    client = TmsClient(key, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None)
    with session_scope() as s:
        sh = _shipment(s, client, http, key)
        k = outbox.idempotency_key(sh.tenant, sh.awb, sh.ndr_id, "reattempt", D1)
        existing = WritebackOp(shipment_id=sh.id, ndr_id=sh.ndr_id, action="reattempt", payload_json=json.dumps(D1),
                               idempotency_key=k, status="pending", attempts=1, executions=1)
        s.add(existing)
        s.commit()
        before = (existing.status, existing.attempts, existing.executions, existing.updated_at, existing.next_retry_at)
        with locks.shipment_lock(sh.tenant, sh.awb):
            n_before = client.stats["requests"]
            res = outbox.execute(s, client, sh, "reattempt", D1, deadline=Deadline(0.1))
        assert res.status == "unconfirmed" and res.op_id == existing.id
        assert client.stats["requests"] == n_before
        op = s.exec(select(WritebackOp).where(WritebackOp.id == existing.id).execution_options(populate_existing=True)).one()
        assert (op.status, op.attempts, op.executions, op.updated_at, op.next_retry_at) == before
        assert op.next_retry_at is None
        assert len(s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sh.id)).all()) == 1
        ev = _events(s, sh.id, "writeback_unconfirmed")[-1]
        assert ev["reason"] == "shipment_lock_timeout" and ev["op_id"] == existing.id and ev["deadline_s"] == 0.1


def test_conversation_lock_times_out_with_lock_busy():
    with locks.conversation_lock("c-1"):
        with pytest.raises(locks.LockBusy):
            with locks.conversation_lock("c-1", timeout=0):
                pass
    with locks.conversation_lock("c-1", timeout=0):
        pass
