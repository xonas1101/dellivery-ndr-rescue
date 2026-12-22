"""R-00 F1: no double booking, even when the TMS answers a replay oddly or the read-back fails.

The real TMS ACCEPTS a second, different re-attempt (FINDINGS #6), and so does the mock,
so these tests exercise our guard, not the TMS. A booking is counted the way the real TMS
shows it: REATTEMPT_SCHEDULED events after the latest DELIVERY_FAILED.
"""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlmodel import select

from app.db import session_scope
from app.ingest.service import upsert_ndr
from app.models import Shipment, TimelineEvent, WritebackOp
from app import locks
from app.tms.client import Deadline, RateLimiter, TmsClient
from app.writeback import outbox
from tests.conftest import next_valid_day

D1 = {"date": next_valid_day(1), "slot": "morning"}
D2 = {"date": next_valid_day(2), "slot": "evening"}


def _out_of_window_day() -> str:
    return (datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=10)).isoformat()


def _setup(mock_tms, max_retries=3):
    srv, http = mock_tms
    key = http.post("/v1/sandbox/tenants", json={"name": "guard"}).json()["api_key"]
    client = TmsClient(key, http=http, limiter=RateLimiter(100000), max_retries=max_retries, sleep=lambda s: None)
    return srv, http, key, client


def _new_shipment(s, client, reason="CUSTOMER_NOT_REACHABLE") -> Shipment:
    made = client.create_sandbox_ndr(reason, "en", "Guard Test")
    sh, is_new = upsert_ndr(s, client.tenant, client.get_ndr(made["awb"]))
    assert is_new
    s.commit()
    return sh


def _bookings(http, key, awb) -> int:
    return http.get(f"/v1/_debug/shipments/{awb}", params={"api_key": key}).json()["reattempts_since_failure"]


def _make_due(s, op_id):
    op = s.get(WritebackOp, op_id)
    op.next_retry_at = datetime.now(ZoneInfo("UTC")) - timedelta(seconds=1)
    s.add(op)
    s.commit()


def _events(s, sh, type_):
    return s.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == sh.id, TimelineEvent.type == type_)).all()


# ------------------------------------------------------------------ F1(a): replay after a lost response

def test_lost_response_then_replay_200_is_succeeded(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 1.0)  # first execution commits, response lost
        monkeypatch.setattr(srv, "FAIL_READBACK", True)  # the interim read-back can't confirm: the replay answers
        res = outbox.execute(s, client, sh, "reattempt", D1)
        op = s.get(WritebackOp, res.op_id)
        ev = _events(s, sh, "writeback_succeeded")
    assert res.status == "succeeded" and res.replayed is True
    assert op.attempts == 2
    assert '"replayed": true' in ev[-1].detail_json
    assert _bookings(http, key, sh.awb) == 1


def test_lost_response_then_409_on_replay_is_verified(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 1.0)
        monkeypatch.setattr(srv, "FORCE_REPLAY_409", True)
        res = outbox.execute(s, client, sh, "reattempt", D1)
    assert res.status == "verified", res
    assert _bookings(http, key, sh.awb) == 1


def test_lost_response_then_409_on_replay_never_rejected_for_other_actions(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 1.0)
        monkeypatch.setattr(srv, "FORCE_REPLAY_409", True)
        results = [outbox.execute(s, client, sh, a, p) for a, p in (("prepaid", {}), ("opt_out", {}), ("rto", {"reason": "r"}))]
    assert [r.status for r in results] == ["verified"] * 3


def _scripted_client(handler):
    http = httpx.Client(base_url="http://tms.test", transport=httpx.MockTransport(handler))
    return TmsClient("sk_test_scripted_409", http=http, limiter=RateLimiter(10000), max_retries=2, sleep=lambda s: None)


def _local_shipment(s, tenant, awb) -> Shipment:
    sh = Shipment(tenant=tenant, awb=awb, ndr_id="NDR-" + awb, brand="b", reason_code="CUSTOMER_REFUSED", attempted_at=datetime.now(ZoneInfo("UTC")))
    s.add(sh)
    s.commit()
    return sh


@pytest.mark.parametrize("landed,expected", [(True, "verified"), (False, "failed")])
def test_409_on_first_attempt_triggers_read_back(landed, expected):
    seen = []

    def handler(req: httpx.Request):
        seen.append((req.method, req.url.path))
        if req.method == "POST":
            return httpx.Response(409, json={"error": {"code": "CONFLICT", "message": "conflict"}})
        return httpx.Response(200, json={"awb": f"AWB409{landed}", "status": "RTO_CONFIRMED" if landed else "NDR", "next_attempt": None, "timeline": []})

    client = _scripted_client(handler)
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, f"AWB409{landed}")
        res = outbox.execute(s, client, sh, "rto", {"reason": "r"})
        op = s.get(WritebackOp, res.op_id)
    assert res.status == expected
    assert [m for m, _ in seen] == ["POST", "GET"]
    assert op.attempts == 1  # write attempts only; the read-back is not counted


def test_plain_422_on_first_attempt_stays_rejected_without_read_back(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client, "ADDRESS_ISSUE")
        before = client.stats["requests"]
        res = outbox.execute(s, client, sh, "address", {"line1": "Flat 2", "landmark": "ATM", "pincode": "744101"})
        op = s.get(WritebackOp, res.op_id)
    assert res.status == "rejected" and op.attempts == 1
    assert client.stats["requests"] - before == 1  # no read-back


# ------------------------------------------------------------------ F1(b): the widened guard

def _assert_blocked(s, client, sh, http, key, expected_bookings):
    res = outbox.execute(s, client, sh, "reattempt", D2)
    assert res.status == "duplicate_blocked", res
    assert _bookings(http, key, sh.awb) == expected_bookings
    ops = s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sh.id)).all()
    assert all(json.loads(op.payload_json) != D2 for op in ops)  # no intent stored for the blocked slot
    assert _events(s, sh, "writeback_blocked")


def test_guard_blocks_after_pending(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        # An intent recorded but never confirmed (crash, or a D10 deadline): status stays pending.
        s.add(WritebackOp(shipment_id=sh.id, ndr_id=sh.ndr_id, action="reattempt", payload_json="{}", idempotency_key="ndr-pending-" + sh.awb, status="pending", attempts=1))
        s.commit()
        _assert_blocked(s, client, sh, http, key, expected_bookings=0)


def test_guard_blocks_after_failed_409_replay_and_failed_read_back(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 1.0)
        monkeypatch.setattr(srv, "FORCE_REPLAY_409", True)
        monkeypatch.setattr(srv, "FAIL_READBACK", True)
        first = outbox.execute(s, client, sh, "reattempt", D1)
        assert first.status == "failed", first  # landed, but we could not prove it
        monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 0.0)
        monkeypatch.setattr(srv, "FAIL_READBACK", False)
        _assert_blocked(s, client, sh, http, key, expected_bookings=1)


def test_guard_blocks_after_succeeded(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        assert outbox.execute(s, client, sh, "reattempt", D1).status == "succeeded"
        _assert_blocked(s, client, sh, http, key, expected_bookings=1)


def test_guard_blocks_after_verified(mock_tms, monkeypatch):
    srv, http, key, _ = _setup(mock_tms)
    client = TmsClient(key, http=http, limiter=RateLimiter(100000), max_retries=0, sleep=lambda s: None)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 1.0)
        assert outbox.execute(s, client, sh, "reattempt", D1).status == "verified"
        monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 0.0)
        _assert_blocked(s, client, sh, http, key, expected_bookings=1)


def test_guard_blocks_after_rejected_on_second_attempt(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        monkeypatch.setattr(srv, "FAIL_NEXT_WRITES", 1)  # attempt 1: 500 before anything happens
        first = outbox.execute(s, client, sh, "reattempt", {"date": _out_of_window_day(), "slot": "morning"})
        op = s.get(WritebackOp, first.op_id)
        assert first.status == "rejected" and op.attempts == 2  # attempt 2: 422
        _assert_blocked(s, client, sh, http, key, expected_bookings=0)


def test_rejected_on_first_attempt_does_not_block_a_corrected_slot(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        first = outbox.execute(s, client, sh, "reattempt", {"date": _out_of_window_day(), "slot": "morning"})
        assert first.status == "rejected" and s.get(WritebackOp, first.op_id).attempts == 1
        second = outbox.execute(s, client, sh, "reattempt", D2)
    assert second.status == "succeeded"
    assert _bookings(http, key, sh.awb) == 1


# ------------------------------------------------------------------ F1(c): the TMS's own booking

def test_booking_made_outside_our_db_blocks_a_different_reattempt(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        # e.g. the ops desk booked it in the TMS directly: our outbox is empty.
        r = http.post(f"/v1/shipments/{sh.awb}/reattempt", json=D1, headers={"Authorization": f"Bearer {key}"})
        assert r.status_code == 200
        assert not s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sh.id)).all()
        _assert_blocked(s, client, sh, http, key, expected_bookings=1)


def test_same_booking_already_in_tms_is_verified_without_writing(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        http.post(f"/v1/shipments/{sh.awb}/reattempt", json=D1, headers={"Authorization": f"Bearer {key}"})
        res = outbox.execute(s, client, sh, "reattempt", D1)
        op = s.get(WritebackOp, res.op_id)
    assert res.status == "verified" and op.attempts == 0
    assert _bookings(http, key, sh.awb) == 1


def test_new_ndr_on_same_awb_may_book_its_own_reattempt(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        assert outbox.execute(s, client, sh, "reattempt", D1).ok
        # The re-attempt happens and fails again: the TMS records a new DELIVERY_FAILED / new NDR.
        r = http.post(f"/v1/_debug/shipments/{sh.awb}/delivery_failed", params={"api_key": key})
        assert r.status_code == 200
        sh, is_new = upsert_ndr(s, client.tenant, client.get_ndr(sh.awb))
        s.commit()
        assert is_new
        res = outbox.execute(s, client, sh, "reattempt", D2)
    assert res.status == "succeeded", res
    assert _bookings(http, key, sh.awb) == 1
    assert http.get("/v1/_debug/stats", params={"api_key": key}).json()["double_booked_awbs"] == []


def test_mock_accepts_second_different_booking_from_keyless_client(mock_tms):
    """Like the real TMS (FINDINGS #6): only our guard prevents a double booking."""
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
    h = {"Authorization": f"Bearer {key}"}
    assert http.post(f"/v1/shipments/{sh.awb}/reattempt", json=D1, headers=h).status_code == 200
    assert http.post(f"/v1/shipments/{sh.awb}/reattempt", json=D2, headers=h).status_code == 200
    assert _bookings(http, key, sh.awb) == 2
    assert sh.awb in http.get("/v1/_debug/stats", params={"api_key": key}).json()["double_booked_awbs"]


def test_precheck_read_failure_records_failed_intent_and_blocks(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms, max_retries=1)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 1.0)
        res = outbox.execute(s, client, sh, "reattempt", D1)
        op = s.get(WritebackOp, res.op_id)
        assert res.status == "failed" and op.attempts == 0
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
        _assert_blocked(s, client, sh, http, key, expected_bookings=0)
        # The same intent resumes later under the same key and books exactly once.
        again = outbox.execute(s, client, sh, "reattempt", D1)
    assert again.status == "succeeded" and again.op_id == res.op_id
    assert _bookings(http, key, sh.awb) == 1


def test_reattempt_key_is_tied_to_date_and_slot_only():
    a = outbox.idempotency_key("t", "A", "N", "reattempt", {"date": "2026-12-22", "slot": "Morning", "note": "x"})
    b = outbox.idempotency_key("t", "A", "N", "reattempt", {"date": "2026-12-22", "slot": "morning"})
    c = outbox.idempotency_key("t", "A", "N", "reattempt", {"date": "2026-12-22", "slot": "evening"})
    assert a == b != c


def test_local_status_mirrors_the_tms(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client, "COD_NOT_READY")
        assert outbox.execute(s, client, sh, "address", {"line1": "Flat 2", "landmark": "ATM", "pincode": "400013"}).ok
        assert outbox.execute(s, client, sh, "prepaid", {}).ok
        assert outbox.execute(s, client, sh, "opt_out", {}).ok
        assert (sh.tms_status, sh.payment_mode) == ("NDR", "PREPAID_PENDING")
        tms = http.get(f"/v1/_debug/shipments/{sh.awb}", params={"api_key": key}).json()
        assert (tms["status"], tms["payment_mode"]) == ("NDR", "PREPAID_PENDING")
        assert outbox.execute(s, client, sh, "rto", {"reason": "r"}).ok
        assert sh.tms_status == "RTO_CONFIRMED"
        sh2 = _new_shipment(s, client)
        assert outbox.execute(s, client, sh2, "reattempt", D1).ok
        assert sh2.tms_status == "REATTEMPT_SCHEDULED"


def test_tms_block_event_names_the_reason(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        http.post(f"/v1/shipments/{sh.awb}/reattempt", json=D1, headers={"Authorization": f"Bearer {key}"})
        assert outbox.execute(s, client, sh, "reattempt", D2).status == "duplicate_blocked"
        detail = json.loads(_events(s, sh, "writeback_blocked")[-1].detail_json)
    assert detail["reason"] == "tms_has_reattempt" and detail["existing_op"] is None
    assert detail["tms_booking"]["date"] == D1["date"] and detail["tms_booking"]["slot"] == D1["slot"]


def test_address_write_fills_city_from_shipment(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client, "ADDRESS_ISSUE")
        res = outbox.execute(s, client, sh, "address", {"line1": "Flat 2", "landmark": "ATM", "pincode": "400013"})
    assert res.status == "succeeded"
    ship = http.get(f"/v1/_debug/shipments/{sh.awb}", params={"api_key": key}).json()
    assert ship["address"]["city"] == sh.address_city and ship["address"]["line1"] == "Flat 2"


# ------------------------------------------------------------------ R-02 fixes

def _run_concurrently(http, key, sid, payloads):
    import threading

    out: list[str] = []
    start = threading.Barrier(len(payloads))

    def worker(p):
        cl = TmsClient(key, http=http, limiter=RateLimiter(10**9), max_retries=2, sleep=lambda s: None)
        with session_scope() as s:
            sh = s.get(Shipment, sid)
            start.wait(5)
            try:
                out.append(outbox.execute(s, cl, sh, "reattempt", p).status)
            except Exception as e:  # the old code raised IntegrityError here
                out.append(f"EXC {type(e).__name__}")

    threads = [threading.Thread(target=worker, args=(p,)) for p in payloads]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sorted(out)


def test_concurrent_different_slots_book_exactly_once(mock_tms, monkeypatch):
    """R2-01: two conversations confirm different slots at the same moment."""
    srv, http, key, client = _setup(mock_tms)
    monkeypatch.setattr(srv, "LATENCY_MS", 40)
    for _ in range(3):
        with session_scope() as s:
            sid, awb = (lambda sh: (sh.id, sh.awb))(_new_shipment(s, client))
        assert _run_concurrently(http, key, sid, [D1, D2]) == ["duplicate_blocked", "succeeded"]
        assert _bookings(http, key, awb) == 1


def test_concurrent_same_slot_is_one_booking_without_exception(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    monkeypatch.setattr(srv, "LATENCY_MS", 40)
    with session_scope() as s:
        sid, awb = (lambda sh: (sh.id, sh.awb))(_new_shipment(s, client))
    assert _run_concurrently(http, key, sid, [D1, dict(D1)]) == ["succeeded", "succeeded"]
    assert _bookings(http, key, awb) == 1
    with session_scope() as s:
        assert len(s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sid)).all()) == 1


def test_lock_timeout_is_unconfirmed_with_no_call_and_no_row(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        with locks.shipment_lock(sh.tenant, sh.awb):  # held elsewhere; the locks are not re-entrant
            before = client.stats["requests"]
            res = outbox.execute(s, client, sh, "reattempt", D1, deadline=Deadline(0.05))
        assert res.status == "unconfirmed" and res.op_id is None and not res.ok
        assert client.stats["requests"] == before
        assert not s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sh.id)).all()


def test_intent_insert_race_continues_with_existing_row(mock_tms, monkeypatch):
    """R2-01: an IntegrityError on the intent insert (another process won) is not a 500."""
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _new_shipment(s, client, "CUSTOMER_REFUSED")
        k = outbox.idempotency_key(sh.tenant, sh.awb, sh.ndr_id, "rto", {"reason": "r"})
        sid, ndr_id = sh.id, sh.ndr_id
    with session_scope() as other:
        other.add(WritebackOp(shipment_id=sid, ndr_id=ndr_id, action="rto", payload_json='{"reason": "r"}', idempotency_key=k))
    real, calls = outbox._fresh_op, []

    def stale_first(session, key):
        calls.append(key)
        return None if len(calls) == 1 else real(session, key)

    monkeypatch.setattr(outbox, "_fresh_op", stale_first)
    with session_scope() as s:
        sh = s.get(Shipment, sid)
        res = outbox.execute(s, client, sh, "rto", {"reason": "r"})
        assert res.status == "succeeded"
        assert len(s.exec(select(WritebackOp).where(WritebackOp.idempotency_key == k)).all()) == 1


# Scripted TMS: queues of (status, body) per method; the last entry repeats.
SEQ_KEY = "sk_test_seq_r02"


def _seq_client(posts, gets, max_retries=2):
    seen = []

    def handler(req: httpx.Request):
        seen.append(req.method)
        q = posts if req.method == "POST" else gets
        status, body = q.pop(0) if len(q) > 1 else q[0]
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body)

    http = httpx.Client(base_url="http://tms.test", transport=httpx.MockTransport(handler))
    return TmsClient(SEQ_KEY, http=http, limiter=RateLimiter(10**6), max_retries=max_retries, sleep=lambda s: None), seen


def _ship_body(awb, **kw):
    return {"awb": awb, "status": "NDR", "next_attempt": None, "opted_out": False, "timeline": [], **kw}


E500 = (500, {"error": {"code": "INTERNAL", "message": "Upstream timeout"}})


def test_garbage_precheck_fails_closed_without_writing():
    """R2-04 / silent #2: an HTML 200 on the pre-check is not "no booking"."""
    client, seen = _seq_client(posts=[(200, {})], gets=[(200, "<html>maintenance</html>")])
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, "SEQ-GARBAGE-PRE")
        res = outbox.execute(s, client, sh, "reattempt", D1)
        blocked = outbox.execute(s, client, sh, "reattempt", D2)
    assert res.status == "failed" and res.landed == "no" and "POST" not in seen
    assert blocked.status == "duplicate_blocked"


def test_garbage_read_back_is_failed_not_rejected():
    client, seen = _seq_client(posts=[E500], gets=[(200, {"awb": "someone-else"})])
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, "SEQ-GARBAGE-RB")
        res = outbox.execute(s, client, sh, "rto", {"reason": "r"})
        op = s.get(WritebackOp, res.op_id)
        ev = json.loads(_events(s, sh, "writeback_failed")[-1].detail_json)
    assert res.status == "failed" and res.landed == "unknown"
    assert op.last_error.startswith("write: ") and "read-back: unparseable shipment" in op.last_error
    assert ev["landed"] == "unknown"


def test_unexpected_exception_after_dispatch_is_unconfirmed_and_resumable(monkeypatch, caplog):
    """R2-05 + H2/M1: nothing escapes execute(); the op shows it was dispatched, stays resumable,
    and the log has an error id, the type and frames, never the message."""
    import logging

    caplog.set_level(logging.ERROR, logger="writeback")
    client, _ = _seq_client(posts=[(200, {})], gets=[(200, {})])

    def raiser(*a, **k):
        raise RuntimeError("kaboom-secret")

    monkeypatch.setattr(client, "write", raiser)
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, "SEQ-BOOM")
        res = outbox.execute(s, client, sh, "rto", {"reason": "r"})
        op = s.get(WritebackOp, res.op_id)
        ev = json.loads(_events(s, sh, "writeback_unconfirmed")[-1].detail_json)
    assert res.status == "unconfirmed" and res.landed == "unknown" and res.op_id is not None
    assert op.status == "pending" and op.attempts >= 1 and op.next_retry_at is not None
    assert op.last_error.startswith("internal error") and "kaboom" not in op.last_error
    assert ev["reason"] == "internal_error" and ev["landed"] == "unknown" and ev["error_id"]
    line = next(r.getMessage() for r in caplog.records if "unexpected error" in r.getMessage())
    assert "error_id=" in line and "type=RuntimeError" in line and "frames=" in line and "outbox.py:" in line
    assert "kaboom" not in caplog.text


@pytest.mark.parametrize("where", ["verify", "finish"])
def test_exception_in_read_back_or_finish_never_escapes(monkeypatch, where):
    """H2: a non-TmsError raised by the read-back (_verify) or by recording the result (_finish)."""
    client, _ = _seq_client(posts=[E500], gets=[E500], max_retries=0)

    def raiser(*a, **k):
        raise ValueError("unexpected")

    if where == "verify":
        monkeypatch.setattr(outbox.adapter, "write_landed", raiser)
        monkeypatch.setattr(client, "get_shipment", lambda *a, **k: _ship_body("SEQ-H2-verify"))
    else:
        monkeypatch.setattr(outbox, "_finish", raiser)
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, f"SEQ-H2-{where}")
        res = outbox.execute(s, client, sh, "rto", {"reason": "r"})
        op = s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sh.id).execution_options(populate_existing=True)).one()
    assert res.status == "unconfirmed" and res.landed == "unknown" and res.op_id == op.id
    assert op.status == "pending" and op.attempts == 1  # dispatched, resumable under the same key


def test_redirect_on_write_is_failed():
    """R2-09."""
    client, _ = _seq_client(posts=[(302, {})], gets=[(200, _ship_body("SEQ-302"))])
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, "SEQ-302")
        res = outbox.execute(s, client, sh, "rto", {"reason": "r"})
    assert res.status == "failed"


@pytest.mark.parametrize("status,body", [
    (401, {"error": {"code": "UNAUTHORIZED", "message": "Missing or invalid API key"}}),
    (403, {"error": {"code": "FORBIDDEN", "message": "no"}}),
    (404, {"error": {"code": "NOT_FOUND", "message": "No such shipment"}}),
    (422, {"detail": "not a TMS error body"}),
])
def test_config_and_auth_errors_are_failed_never_rejected(status, body, caplog):
    """R2-11."""
    import logging

    caplog.set_level(logging.ERROR, logger="writeback")
    client, seen = _seq_client(posts=[(status, body)], gets=[(200, {})])
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, f"SEQ-CFG-{status}")
        res = outbox.execute(s, client, sh, "rto", {"reason": "r"})
        op = s.get(WritebackOp, res.op_id)
    # Refused before acting (landed="no"): never auto-retried (R-04 N1), marked NOT_SENT.
    assert res.status == "failed" and res.landed == "no" and op.last_error.startswith(outbox.NOT_SENT + "config/auth:")
    assert op.next_retry_at is None
    assert any("config/auth" in r.getMessage() for r in caplog.records)


def test_stale_next_attempt_is_never_verified():
    """R2-13: next_attempt left over from an earlier NDR equals our payload; the read-back must not verify it."""
    awb = "SEQ-STALE"
    later_fail = (datetime.fromisoformat(D1["date"]) + timedelta(days=1)).date().isoformat() + "T10:00:00Z"
    body = _ship_body(awb, next_attempt=dict(D1), timeline=[
        {"at": "2026-12-01T10:00:00Z", "event": "DELIVERY_FAILED", "detail": "X"},
        {"at": "2026-12-01T11:00:00Z", "event": "REATTEMPT_SCHEDULED", "detail": f"{D1['date']} {D1['slot']}"},
        {"at": later_fail, "event": "DELIVERY_FAILED", "detail": "X"},
    ])
    client, seen = _seq_client(posts=[E500], gets=[(200, body)])
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, awb)
        res = outbox.execute(s, client, sh, "reattempt", D1)
    assert res.status == "failed"


def _summary(awb):
    return {"awb": awb, "status": "NDR", "next_attempt": None, "address": {}, "payment_mode": "COD", "payment_link": None, "opted_out": False}


def test_summary_mismatch_not_on_read_back_is_unconfirmed():
    """H1 (R2-10): a 2xx whose summary does not show the write is read back; not visible ->
    `unconfirmed`, landed unknown, the op stays pending and resumable."""
    awb = "SEQ-SUMMARY"
    client, seen = _seq_client(posts=[(200, _summary(awb))], gets=[(200, _ship_body(awb))])
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, awb)
        res = outbox.execute(s, client, sh, "rto", {"reason": "r"})
        op = s.get(WritebackOp, res.op_id)
        ev = json.loads(_events(s, sh, "writeback_unconfirmed")[-1].detail_json)
    assert res.status == "unconfirmed" and res.landed == "unknown" and not res.ok
    assert op.status == "pending" and op.next_retry_at is not None
    assert ev["summary_mismatch"] is True and ev["reason"] == "summary_mismatch"
    assert seen == ["POST", "GET"]


def test_summary_mismatch_visible_on_read_back_is_verified():
    awb = "SEQ-SUMMARY-OK"
    client, _ = _seq_client(posts=[(200, _summary(awb))], gets=[(200, _ship_body(awb, status="RTO_CONFIRMED"))])
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, awb)
        res = outbox.execute(s, client, sh, "rto", {"reason": "r"})
        ev = json.loads(_events(s, sh, "writeback_verified")[-1].detail_json)
    assert res.status == "verified" and ev["summary_mismatch"] is True


def test_summary_mismatch_read_back_failure_is_unconfirmed():
    awb = "SEQ-SUMMARY-RBF"
    client, _ = _seq_client(posts=[(200, _summary(awb))], gets=[E500])
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, awb)
        res = outbox.execute(s, client, sh, "rto", {"reason": "r"})
    assert res.status == "unconfirmed" and res.landed == "unknown"


def test_uncertain_before_holds_across_calls():
    """R2-08: run 1 all lost + failing read-back (failed); run 2 gets a 422 on the replay -> read back -> verified."""
    awb = "SEQ-CROSS"
    posts = [E500, E500, E500, (422, {"error": {"code": "INVALID_REQUEST", "message": "replay"}})]
    # run 1: the interim read-back (1 GET; a failure switches probing off) + the final
    # read-back (1 + READBACK_MAX_RETRIES GETs) all fail
    gets = [E500] * 4 + [(200, _ship_body(awb, status="RTO_CONFIRMED"))]
    client, seen = _seq_client(posts=posts, gets=gets)
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, awb)
        first = outbox.execute(s, client, sh, "rto", {"reason": "r"})
        assert first.status == "failed" and first.landed == "unknown"
        second = outbox.execute(s, client, sh, "rto", {"reason": "r"})
    assert second.status == "verified"


def test_failed_outcomes_are_logged_without_identifiers(caplog):
    """R2-12: one log line per non-ok outcome: op id, action, status, attempts, code. No AWB or payload."""
    import logging

    caplog.set_level(logging.WARNING, logger="writeback")
    client, _ = _seq_client(posts=[E500], gets=[E500])
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, "SEQ-LOGLINE")
        res = outbox.execute(s, client, sh, "rto", {"reason": "secret reason"})
    lines = [r.getMessage() for r in caplog.records if r.name == "writeback"]
    assert any(f"op={res.op_id}" in l and "status=failed" in l and "code=INTERNAL" in l for l in lines), lines
    assert not any("SEQ-LOGLINE" in l or "secret reason" in l for l in lines)


def test_retry_job_never_retargets_a_superseded_ndr(mock_tms, monkeypatch):
    """R2-03: NDR1's failed intent must not be booked for NDR2."""
    srv, http, key, client = _setup(mock_tms, max_retries=0)
    with session_scope() as s:
        sh = _new_shipment(s, client)
        monkeypatch.setattr(srv, "FAIL_NEXT_WRITES", 1)  # the write itself 500s: may have landed (retryable)
        first = outbox.execute(s, client, sh, "reattempt", D1)
        assert first.status == "failed" and first.landed == "unknown"
        http.post(f"/v1/_debug/shipments/{sh.awb}/delivery_failed", params={"api_key": key})
        sh, is_new = upsert_ndr(s, client.tenant, client.get_ndr(sh.awb))
        s.commit()
        assert is_new
        _make_due(s, first.op_id)
        stats = outbox.retry_failed(s, client_for=lambda op, x: client, op_ids=[first.op_id])
        assert stats["gave_up"] == 1 and stats["ok"] == 0
        op = s.get(WritebackOp, first.op_id)
        # C3.4 give-up: read back only (never re-written), then failed with no schedule.
        assert (op.status, op.next_retry_at) == ("failed", None) and op.last_error.startswith("gave up: superseded_ndr")
        ev = json.loads(_events(s, sh, "writeback_gave_up")[-1].detail_json)
        assert ev["reason"] == "superseded_ndr" and ev["op_id"] == op.id
    assert _bookings(http, key, sh.awb) == 0


def test_retry_job_isolates_each_op(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms, max_retries=0)
    with session_scope() as s:
        a = _new_shipment(s, client)
        b = _new_shipment(s, client)
        monkeypatch.setattr(srv, "FAIL_NEXT_WRITES", 2)  # both writes 500 after a clean pre-check
        ra = outbox.execute(s, client, a, "reattempt", D1)
        rb = outbox.execute(s, client, b, "reattempt", D1)
        assert ra.status == rb.status == "failed" and ra.landed == rb.landed == "unknown"
        _make_due(s, ra.op_id)
        _make_due(s, rb.op_id)

        def client_for(op, sh):
            if sh.id == a.id:
                raise RuntimeError("no key for this tenant")
            return client

        stats = outbox.retry_failed(s, client_for=client_for, op_ids=[ra.op_id, rb.op_id])
        assert stats["ok"] == 1 and stats["errors"] == 1
    assert _bookings(http, key, a.awb) == 0 and _bookings(http, key, b.awb) == 1
