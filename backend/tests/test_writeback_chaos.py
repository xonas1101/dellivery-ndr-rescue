"""Write-back against the mock TMS with failures switched on.

The organisers' TMS "sometimes loses the response to a write that succeeded".
These tests prove that never turns into a double booking.
"""
import random

from sqlmodel import select

from app.db import session_scope
from app.ingest.poller import poll_once
from app.models import Shipment, WritebackOp
from app.tms.client import RateLimiter, TmsClient
from app.writeback import outbox
from tests.conftest import next_valid_day


def _setup(mock_tms, max_retries=6):
    srv, http = mock_tms
    key = http.post("/v1/sandbox/tenants", json={"name": "chaos"}).json()["api_key"]
    client = TmsClient(key, http=http, limiter=RateLimiter(100000), max_retries=max_retries, sleep=lambda s: None)
    return srv, http, key, client


def test_poll_ingests_all_pages_and_is_idempotent(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        first = poll_once(s, client)
        second = poll_once(s, client)
        n = len(s.exec(select(Shipment).where(Shipment.tenant == client.tenant)).all())
    assert first["seen"] == 2000 and first["new"] == 2000
    assert second["new"] == 0
    assert n == 2000


def test_poll_survives_random_500s(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.3)
    random.seed(7)
    with session_scope() as s:
        stats = poll_once(s, client)
    assert stats["seen"] == 2000 and stats["pages_failed"] == 0
    assert client.stats["retries"] > 0


def test_no_double_booking_under_chaos(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        poll_once(s, client, max_pages=1)
    monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.3)
    monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 0.5)
    random.seed(42)
    day = next_valid_day(1)

    with session_scope() as s:
        ships = s.exec(select(Shipment).where(Shipment.tenant == client.tenant)).all()[:30]
        results = [outbox.execute(s, client, sh, "reattempt", {"date": day, "slot": "evening"}) for sh in ships]
        # Same intent again (e.g. a duplicate customer "yes"): must not reach the TMS.
        before = client.stats["requests"]
        again = [outbox.execute(s, client, sh, "reattempt", {"date": day, "slot": "evening"}) for sh in ships]
        assert client.stats["requests"] == before

    assert all(r.ok for r in results), [r.status for r in results]
    assert all(r.ok for r in again)
    stats = http.get("/v1/_debug/stats", params={"api_key": key}).json()
    assert stats["double_booked_awbs"] == []
    assert stats["writes"]["reattempt"] == 30


def test_lost_response_is_verified_by_read_back(mock_tms, monkeypatch):
    srv, http, key, _ = _setup(mock_tms)
    client = TmsClient(key, http=http, limiter=RateLimiter(100000), max_retries=0, sleep=lambda s: None)
    with session_scope() as s:
        poll_once(s, client, max_pages=1)
        monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 1.0)
        sh = s.exec(select(Shipment).where(Shipment.tenant == client.tenant)).first()
        res = outbox.execute(s, client, sh, "rto", {"reason": "customer_not_ordered"})
    assert res.status == "verified"
    assert http.get(f"/v1/_debug/shipments/{sh.awb}", params={"api_key": key}).json()["status"] == "RTO_CONFIRMED"


def test_different_reattempt_is_blocked_locally(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        poll_once(s, client, max_pages=1)
        sh = s.exec(select(Shipment).where(Shipment.tenant == client.tenant)).first()
        first = outbox.execute(s, client, sh, "reattempt", {"date": next_valid_day(1), "slot": "morning"})
        second = outbox.execute(s, client, sh, "reattempt", {"date": next_valid_day(2), "slot": "evening"})
    assert first.ok
    assert second.status == "duplicate_blocked"
    assert http.get("/v1/_debug/stats", params={"api_key": key}).json()["double_booked_awbs"] == []


def test_new_ndr_on_same_awb_may_book_its_own_reattempt(mock_tms):
    """The duplicate guard is per NDR: a second failed delivery is a new problem to solve."""
    from app.ingest.service import upsert_ndr

    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        first_page = next(client.iter_ndr_pages(max_pages=1))
        raw = first_page[0]
        sh, _ = upsert_ndr(s, client.tenant, raw)
        s.commit()
        assert outbox.execute(s, client, sh, "reattempt", {"date": next_valid_day(1), "slot": "morning"}).ok

        # The courier tries again and fails: the TMS records a new DELIVERY_FAILED and a new NDR.
        assert http.post(f"/v1/_debug/shipments/{raw['awb']}/delivery_failed", params={"api_key": key}).status_code == 200
        later = client.get_ndr(raw["awb"])
        assert later["ndr_id"] != raw["ndr_id"] and later["attempt_no"] == raw["attempt_no"] + 1
        sh, is_new = upsert_ndr(s, client.tenant, later)
        assert is_new and sh.ndr_id == later["ndr_id"]
        res = outbox.execute(s, client, sh, "reattempt", {"date": next_valid_day(2), "slot": "evening"})
        assert res.status == "succeeded", res

        # A late, older event must not roll the shipment back.
        sh, is_new = upsert_ndr(s, client.tenant, raw)
        assert not is_new and sh.ndr_id == later["ndr_id"]
    assert http.get("/v1/_debug/stats", params={"api_key": key}).json()["double_booked_awbs"] == []


def test_unserviceable_pincode_is_rejected_not_retried(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        poll_once(s, client, max_pages=1)
        sh = s.exec(select(Shipment).where(Shipment.tenant == client.tenant)).first()
        res = outbox.execute(s, client, sh, "address", {"line1": "Flat 302, Shanti Apartments", "landmark": "SBI ATM", "pincode": "41102"})
        op = s.exec(select(WritebackOp).where(WritebackOp.id == res.op_id)).one()
    assert res.status == "rejected"
    assert op.attempts == 1


def test_naive_client_without_key_does_double_book(mock_tms, monkeypatch):
    """Control: shows the mock really punishes retries without an Idempotency-Key."""
    srv, http, key, client = _setup(mock_tms)
    monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 1.0)
    body = {"date": next_valid_day(1), "slot": "morning"}
    for _ in range(2):
        http.post("/v1/shipments/DLVSAMPLE100001/reattempt", json=body, headers={"Authorization": f"Bearer {key}"})
    assert "DLVSAMPLE100001" in http.get("/v1/_debug/stats", params={"api_key": key}).json()["double_booked_awbs"]


def test_no_double_booking_when_replays_409_and_customers_change_slot(mock_tms, monkeypatch):
    """F1 under chaos: lost responses, 409 on every replay, random 500s, then a different slot for each."""
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        poll_once(s, client, max_pages=1)
    monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.3)
    monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 0.5)
    monkeypatch.setattr(srv, "FORCE_REPLAY_409", True)
    random.seed(1234)
    first_slot = {"date": next_valid_day(1), "slot": "morning"}
    second_slot = {"date": next_valid_day(2), "slot": "afternoon"}

    with session_scope() as s:
        ships = s.exec(select(Shipment).where(Shipment.tenant == client.tenant)).all()[:20]
        first = [outbox.execute(s, client, sh, "reattempt", first_slot) for sh in ships]
        second = [outbox.execute(s, client, sh, "reattempt", second_slot) for sh in ships]

    assert {r.status for r in first} <= {"succeeded", "verified", "failed"}, [r.status for r in first]
    assert all(r.status == "duplicate_blocked" for r in second), [r.status for r in second]
    stats = http.get("/v1/_debug/stats", params={"api_key": key}).json()
    assert stats["double_booked_awbs"] == []
    assert stats["writes"]["reattempt"] <= 20
