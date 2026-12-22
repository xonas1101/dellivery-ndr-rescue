"""B-05 retry job and outbox.resume (CONTRACTS C2.4, C3.4, C1.2), plus the B-fix4 outbox fixes:
interim read-back before a re-send (R-04 F3), dispatch undo and lock-timeout `landed` (M6),
the opt-out lock-timeout intent (H3), and the explicit ensure_op error (L2).

The test DB is shared by the whole suite, so every retry pass is restricted with `op_ids`.
"""
import json
import threading
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlmodel import select

from app import locks
from app.config import Settings
from app.db import session_scope
from app.ingest.service import upsert_ndr
from app.main import create_app
from app.models import Conversation, Shipment, TimelineEvent, WritebackOp
from app.tms import client as client_mod
from app.tms.client import Deadline, RateLimiter, TmsClient
from app.writeback import outbox
from tests.conftest import next_valid_day, scale_settings

D1 = {"date": next_valid_day(1), "slot": "morning"}
D2 = {"date": next_valid_day(2), "slot": "evening"}


def _now():
    return datetime.now(timezone.utc)


def _setup(mock_tms, max_retries=0):
    srv, http = mock_tms
    key = http.post("/v1/sandbox/tenants", json={"name": "retry"}).json()["api_key"]
    client = TmsClient(key, http=http, limiter=RateLimiter(10**6), max_retries=max_retries, sleep=lambda s: None)
    return srv, http, key, client


def _shipment(s, client, reason="CUSTOMER_NOT_REACHABLE") -> Shipment:
    made = client.create_sandbox_ndr(reason, "en", "Retry Test")
    sh, _ = upsert_ndr(s, client.tenant, client.get_ndr(made["awb"]))
    s.commit()
    return sh


def _bookings(http, key, awb) -> int:
    return http.get(f"/v1/_debug/shipments/{awb}", params={"api_key": key}).json()["reattempts_since_failure"]


def _writes(http, key) -> dict:
    return http.get("/v1/_debug/stats", params={"api_key": key}).json()["writes"]


def _due(s, op_id, **fields):
    op = s.get(WritebackOp, op_id)
    op.next_retry_at = _now() - timedelta(seconds=1)
    for k, v in fields.items():
        setattr(op, k, v)
    s.add(op)
    s.commit()
    return op


def _events(s, shipment_id, type_):
    rows = s.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == shipment_id, TimelineEvent.type == type_)).all()
    return [json.loads(e.detail_json) for e in rows]


def _op(s, op_id):
    return s.exec(select(WritebackOp).where(WritebackOp.id == op_id).execution_options(populate_existing=True)).one()


def _conversation(s, sh, channel="eval", key=None, outcome="handoff") -> str:
    cid = str(uuid.uuid4())
    s.add(Conversation(id=cid, shipment_id=sh.id, awb=sh.awb, brand=sh.brand, reason_code=sh.reason_code, channel=channel,
                       tms_api_key=key, state="HANDOFF", outcome=outcome))
    s.commit()
    return cid


# ------------------------------------------------------------------ AC3: cap, backoff, give-up

def test_always_failing_op_is_retried_at_most_the_cap_then_gives_up(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    scale_settings(monkeypatch, writeback_retry_max=3)
    with session_scope() as s:
        sh = _shipment(s, client, "COD_NOT_READY")
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 1.0)
        first = outbox.execute(s, client, sh, "prepaid", {})
        assert first.status == "failed"
        op_id = first.op_id
        backoffs, resumed = [], 0
        for _ in range(10):
            before = _op(s, op_id)
            if before.status != "failed" or before.next_retry_at is None:
                break
            backoffs.append((before.next_retry_at - before.updated_at).total_seconds())
            _due(s, op_id)
            stats = outbox.retry_failed(s, client_for=lambda op, x: client, op_ids=[op_id])
            resumed += stats["failed"]
            if stats["gave_up"]:
                break
        op = _op(s, op_id)
        gave_up = _events(s, sh.id, "writeback_gave_up")
    assert resumed == 3  # retry-job executions, then the give-up
    assert (op.status, op.next_retry_at) == ("failed", None) and op.executions == 4
    assert gave_up[-1]["reason"] == "max_retries" and gave_up[-1]["op_id"] == op_id and gave_up[-1]["executions"] == 4
    assert backoffs == sorted(backoffs) and backoffs[-1] > backoffs[0]  # backoff grows (30, 60, 120, ...)


def test_in_flight_ops_are_skipped_and_stale_pending_is_resumed(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client, "CUSTOMER_REFUSED")
        k = outbox.idempotency_key(sh.tenant, sh.awb, sh.ndr_id, "rto", {"reason": "CUSTOMER_REFUSED"})
        op = WritebackOp(shipment_id=sh.id, ndr_id=sh.ndr_id, action="rto", payload_json=json.dumps({"reason": "CUSTOMER_REFUSED"}),
                         idempotency_key=k, status="pending", attempts=1, executions=1, updated_at=_now())
        s.add(op)
        s.commit()
        assert outbox.retry_failed(s, client_for=lambda o, x: client, op_ids=[op.id])["selected"] == 0  # in flight
        op.updated_at = _now() - timedelta(seconds=120)  # older than 2 x WRITE_DEADLINE_S: its process died
        s.add(op)
        s.commit()
        stats = outbox.retry_failed(s, client_for=lambda o, x: client, op_ids=[op.id])
        assert stats["ok"] == 1 and _op(s, op.id).status == "succeeded"
    assert _writes(http, key) == {"rto": 1}


def test_d10_pending_op_is_resumed_with_the_same_key_and_books_once(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms, max_retries=3)  # a Retry-After wait then hits the deadline
    scale_settings(monkeypatch, write_deadline_s=1.0, readback_reserve_s=0.3, tms_write_attempt_timeout_s=0.3)
    with session_scope() as s:
        sh = _shipment(s, client)
        monkeypatch.setattr(srv, "FORCE_429_RETRY_AFTER", 60)
        first = outbox.execute(s, client, sh, "reattempt", D1)
        assert first.status == "unconfirmed" and _op(s, first.op_id).status == "pending"
        key_before = _op(s, first.op_id).idempotency_key
        monkeypatch.setattr(srv, "FORCE_429_RETRY_AFTER", 0)
        # While it is pending, a different slot is still blocked.
        assert outbox.execute(s, client, sh, "reattempt", D2).status == "duplicate_blocked"
        _due(s, first.op_id)
        stats = outbox.retry_failed(s, client_for=lambda o, x: client, op_ids=[first.op_id])
        op = _op(s, first.op_id)
        keys = {o.idempotency_key for o in s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sh.id)).all()}
    assert stats["ok"] == 1 and op.status == "succeeded" and keys == {key_before}
    assert _bookings(http, key, sh.awb) == 1


def test_landed_but_unconfirmed_write_is_replayed_not_booked_twice(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client)
        monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 1.0)  # commits, response lost
        monkeypatch.setattr(srv, "FAIL_READBACK", True)  # and no read can confirm it
        first = outbox.execute(s, client, sh, "reattempt", D1)
        assert first.status == "failed" and first.landed == "unknown"
        monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 0.0)
        monkeypatch.setattr(srv, "FAIL_READBACK", False)
        _due(s, first.op_id)
        assert outbox.retry_failed(s, client_for=lambda o, x: client, op_ids=[first.op_id])["ok"] == 1
        op = _op(s, first.op_id)
    assert op.status in ("succeeded", "verified")
    assert _bookings(http, key, sh.awb) == 1


def test_eval_op_past_the_d9_window_is_not_retried(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client, "COD_NOT_READY")
        cid = _conversation(s, sh, key=key)
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 1.0)
        first = outbox.execute(s, client, sh, "prepaid", {}, conversation_id=cid)
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
        _due(s, first.op_id, created_at=_now() - timedelta(minutes=61))
        before = client.stats["requests"]
        stats = outbox.retry_failed(s, client_for=lambda o, x: client, op_ids=[first.op_id])
        op = _op(s, first.op_id)
        ev = _events(s, sh.id, "writeback_gave_up")
    assert stats["gave_up"] == 1 and client.stats["requests"] == before  # no TMS call
    assert (op.status, op.next_retry_at) == ("failed", None) and ev[-1]["reason"] == "eval_key_window"
    assert "prepaid" not in _writes(http, key)


def test_expired_slot_is_read_back_only_and_given_up(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    past = (datetime.now(timezone.utc) - timedelta(days=2)).date().isoformat()
    with session_scope() as s:
        sh = _shipment(s, client)
        payload = {"date": past, "slot": "morning"}
        k = outbox.idempotency_key(sh.tenant, sh.awb, sh.ndr_id, "reattempt", payload)
        op = WritebackOp(shipment_id=sh.id, ndr_id=sh.ndr_id, action="reattempt", payload_json=json.dumps(payload),
                         idempotency_key=k, status="failed", attempts=1, executions=1, next_retry_at=_now() - timedelta(seconds=1))
        s.add(op)
        s.commit()
        stats = outbox.retry_failed(s, client_for=lambda o, x: client, op_ids=[op.id])
        op = _op(s, op.id)
        ev = _events(s, sh.id, "writeback_gave_up")
    assert stats["gave_up"] == 1 and op.status == "failed" and op.next_retry_at is None
    assert ev[-1]["reason"] == "slot_expired" and ev[-1]["landed"] == "no"
    assert "reattempt" not in _writes(http, key)


def test_expired_slot_that_landed_is_verified(mock_tms, monkeypatch):
    """The slot passed, but the booking did land: read-back only -> verified, never re-written."""
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client)
        http.post(f"/v1/shipments/{sh.awb}/reattempt", json=D1, headers={"Authorization": f"Bearer {key}"})
        k = outbox.idempotency_key(sh.tenant, sh.awb, sh.ndr_id, "reattempt", D1)
        op = WritebackOp(shipment_id=sh.id, ndr_id=sh.ndr_id, action="reattempt", payload_json=json.dumps(D1),
                         idempotency_key=k, status="pending", attempts=1, executions=1, next_retry_at=_now() - timedelta(seconds=1))
        s.add(op)
        s.commit()
        later = datetime.fromisoformat(D1["date"]).replace(tzinfo=timezone.utc) + timedelta(days=5)
        res = outbox.resume(s, client, op, now=later)
    assert res.status == "verified" and _writes(http, key) == {"reattempt": 1}


def test_busy_shipment_is_skipped_without_change(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client, "COD_NOT_READY")
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 1.0)
        first = outbox.execute(s, client, sh, "prepaid", {})
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
        op = _due(s, first.op_id)
        before = (op.status, op.executions, op.attempts)
        with locks.shipment_lock(sh.tenant, sh.awb):
            stats = outbox.retry_failed(s, client_for=lambda o, x: client, op_ids=[op.id])
        op = _op(s, op.id)
    assert stats["busy"] == 1 and (op.status, op.executions, op.attempts) == before


def test_ok_resume_sets_the_conversation_outcome_and_reconciles_when_busy(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client)
        cid = _conversation(s, sh, key=key, outcome="handoff")
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 1.0)
        first = outbox.execute(s, client, sh, "reattempt", D1, conversation_id=cid)
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
        assert first.status == "failed"
        _due(s, first.op_id)
        with locks.conversation_lock(cid):  # an organiser message is being handled right now
            stats = outbox.retry_failed(s, client_for=lambda o, x: client, op_ids=[first.op_id])
        assert stats["busy"] == 1 and _op(s, first.op_id).status == "succeeded"
        conv = s.exec(select(Conversation).where(Conversation.id == cid).execution_options(populate_existing=True)).one()
        assert conv.outcome == "handoff"  # not touched while busy
        again = outbox.retry_failed(s, client_for=lambda o, x: client, op_ids=[first.op_id])  # next pass reconciles
        conv = s.exec(select(Conversation).where(Conversation.id == cid).execution_options(populate_existing=True)).one()
    assert again["reconciled"] == 1
    assert conv.outcome == "reattempt" and conv.resolved_at is not None
    assert json.loads(conv.outcome_json) == {"action": "reattempt", "op_id": first.op_id, "payload": D1}
    assert conv.state == "HANDOFF"  # state is the orchestrator's; no message is sent


def test_kept_action_outcome_is_not_overwritten(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client, "COD_NOT_READY")
        cid = _conversation(s, sh, key=key, outcome="opt_out")
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 1.0)
        first = outbox.execute(s, client, sh, "prepaid", {}, conversation_id=cid)
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
        _due(s, first.op_id)
        outbox.retry_failed(s, client_for=lambda o, x: client, op_ids=[first.op_id])
        conv = s.get(Conversation, cid)
    assert conv.outcome == "opt_out"


def test_default_client_uses_the_conversation_key(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    monkeypatch.setattr(client_mod, "_builder", client_mod._builder)
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    client_mod.set_client_builder(lambda k: TmsClient(k, http=http, limiter=RateLimiter(10**6), max_retries=0, sleep=lambda s: None))
    with session_scope() as s:
        sh = _shipment(s, client, "COD_NOT_READY")
        cid = _conversation(s, sh, key=key)
        no_key = _conversation(s, sh, key=None)
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 1.0)
        a = outbox.execute(s, client, sh, "prepaid", {}, conversation_id=cid)
        b = outbox.execute(s, client, sh, "rto", {"reason": "CUSTOMER_REFUSED"}, conversation_id=no_key)
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
        _due(s, a.op_id)
        _due(s, b.op_id)
        stats = outbox.retry_failed(s, op_ids=[a.op_id, b.op_id])  # no client_for: the op's own key
    assert stats["ok"] == 1 and stats["skipped"] == 1  # the op whose conversation has no key is left alone
    assert _writes(http, key) == {"prepaid": 1}


def test_one_bad_op_does_not_stop_the_pass(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        a, b = _shipment(s, client, "COD_NOT_READY"), _shipment(s, client, "COD_NOT_READY")
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 1.0)
        ra, rb = outbox.execute(s, client, a, "prepaid", {}), outbox.execute(s, client, b, "prepaid", {})
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
        _due(s, ra.op_id)
        _due(s, rb.op_id)

        def client_for(op, sh):
            if sh.id == a.id:
                raise RuntimeError("boom")
            return client

        stats = outbox.retry_failed(s, client_for=client_for, op_ids=[ra.op_id, rb.op_id])
    assert stats["errors"] == 1 and stats["ok"] == 1


# ------------------------------------------------------------------ AC4: the job is registered

@pytest.mark.parametrize("hooks,poll,expected", [(False, False, False), (True, False, True), (False, True, True)])
def test_retry_job_registered_when_hooks_or_polling_are_on(hooks, poll, expected):
    from fastapi.testclient import TestClient

    cfg = Settings(_env_file=None, enable_eval_hooks=hooks, poll_enabled=poll, tms_api_key="sk_test_job" if poll else "",
                   poll_interval_s=3600, retry_interval_s=3600)
    app = create_app(cfg)
    with TestClient(app):
        job = app.state.scheduler.get_job("retry")
        assert (job is not None) is expected
        if job is not None:
            assert app.state.scheduler.running
    assert not app.state.scheduler.running


def test_retry_job_errors_are_logged_by_type_and_frames(monkeypatch, caplog):
    import logging

    from app.main import _make_retry_job

    def raiser(*a, **k):
        raise RuntimeError("secret 9876543210")

    monkeypatch.setattr(outbox, "retry_failed", raiser)
    with caplog.at_level(logging.INFO):
        _make_retry_job(Settings(_env_file=None))()
    out = "\n".join(r.getMessage() for r in caplog.records)
    assert "type=RuntimeError" in out and "frames=" in out and "secret" not in out


# ------------------------------------------------------------------ R-04 F3: read back before a re-send

def _scripted(post_responses, get_body, key="sk_test_f3", max_retries=5):
    seen = []

    def handler(req):
        seen.append(req.method)
        if req.method == "POST":
            r = post_responses.pop(0) if len(post_responses) > 1 else post_responses[0]
            if isinstance(r, Exception):
                raise r
            return r
        return httpx.Response(200, json=get_body)

    http = httpx.Client(base_url="http://t", transport=httpx.MockTransport(handler))
    return TmsClient(key, http=http, limiter=RateLimiter(10**6), max_retries=max_retries, sleep=lambda s: None), seen


def _local_shipment(s, tenant, awb):
    sh = Shipment(tenant=tenant, awb=awb, ndr_id="NDR-" + awb, brand="b", reason_code="CUSTOMER_REFUSED", attempted_at=_now())
    s.add(sh)
    s.commit()
    return sh


@pytest.mark.parametrize("first", ["timeout", "500"])
def test_uncertain_attempt_is_read_back_before_resending(first):
    awb = f"F3-{first}"
    landed = {"awb": awb, "status": "RTO_CONFIRMED", "next_attempt": None, "opted_out": False, "timeline": []}
    err = httpx.ReadTimeout("timed out") if first == "timeout" else httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "x"}})
    client, seen = _scripted([err], landed, key=f"sk_test_f3_{first}")
    with session_scope() as s:
        sh = _local_shipment(s, client.tenant, awb)
        res = outbox.execute(s, client, sh, "rto", {"reason": "r"})
        op = s.get(WritebackOp, res.op_id)
    assert res.status == "verified" and res.response == {"verified_from": "interim_read"}
    assert seen == ["POST", "GET"]  # no re-send once the read shows the write
    assert op.attempts == 1 and op.executions == 1


def test_hung_write_is_verified_after_one_attempt_timeout(live_mock, monkeypatch):
    """R-04 F3 with a real hang (uvicorn mock): verified after about one attempt timeout."""
    import time

    srv, url = live_mock
    scale_settings(monkeypatch, write_deadline_s=5.0, tms_write_attempt_timeout_s=0.5, readback_reserve_s=1.0, tms_timeout_s=0.5)
    http = httpx.Client(base_url=url)
    key = http.post("/v1/sandbox/tenants", json={"name": "f3"}).json()["api_key"]
    client = TmsClient(key, http=httpx.Client(base_url=url), limiter=RateLimiter(10**6), max_retries=20, base_backoff_s=0.05, max_backoff_s=0.2)
    with session_scope() as s:
        sh = _shipment(s, client, "COD_NOT_READY")
        monkeypatch.setattr(srv, "HANG_WRITE_RATE", 1.0)
        monkeypatch.setattr(srv, "HANG_S", 10.0)
        t0 = time.monotonic()
        res = outbox.execute(s, client, sh, "prepaid", {})
        took = time.monotonic() - t0
    assert res.status == "verified" and took < 1.5, (res, took)  # was: re-sends until the read-back reserve
    assert http.get("/v1/_debug/stats", params={"api_key": key}).json()["writes"]["prepaid"] == 1


# ------------------------------------------------------------------ M6

def test_no_slot_for_the_write_undoes_the_dispatch_mark(mock_tms):
    srv, http, key, _ = _setup(mock_tms)
    lim = RateLimiter(3)
    client = TmsClient(key, http=http, limiter=lim, max_retries=0, sleep=lambda s: None)
    with session_scope() as s:
        sh = _shipment(s, TmsClient(key, http=http, limiter=RateLimiter(10**6)), "COD_NOT_READY")
        for _ in range(3):
            lim.acquire()  # the window is full for the next minute
        res = outbox.execute(s, client, sh, "prepaid", {}, deadline=Deadline(1.0))
        op = s.get(WritebackOp, res.op_id)
    assert res.status == "unconfirmed" and res.landed == "no"
    assert (op.status, op.attempts, op.executions) == ("pending", 0, 0) and op.next_retry_at is not None
    assert "prepaid" not in _writes(http, key)


def test_lock_timeout_reports_landed_unknown_when_the_op_was_sent(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client, "CUSTOMER_REFUSED")
        payload = {"reason": "CUSTOMER_REFUSED"}
        k = outbox.idempotency_key(sh.tenant, sh.awb, sh.ndr_id, "rto", payload)
        s.add(WritebackOp(shipment_id=sh.id, ndr_id=sh.ndr_id, action="rto", payload_json=json.dumps(payload), idempotency_key=k,
                          status="pending", attempts=2, executions=1))
        s.commit()
        with locks.shipment_lock(sh.tenant, sh.awb):
            res = outbox.execute(s, client, sh, "rto", payload, deadline=Deadline(0.05))
        ev = _events(s, sh.id, "writeback_unconfirmed")[-1]
    assert res.status == "unconfirmed" and res.landed == "unknown" and ev["landed"] == "unknown"


# ------------------------------------------------------------------ H3: opt-out on a lock timeout

def test_opt_out_lock_timeout_stores_a_pending_intent_the_retry_job_sends(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client)
        with locks.shipment_lock(sh.tenant, sh.awb):  # a slow re-attempt write holds the shipment
            res = outbox.execute(s, client, sh, "opt_out", {}, deadline=Deadline(0.05))
        assert res.status == "unconfirmed" and res.op_id is not None and res.landed == "no"
        op = _op(s, res.op_id)
        assert (op.status, op.attempts, op.executions) == ("pending", 0, 0) and op.next_retry_at is not None
        ev = _events(s, sh.id, "writeback_unconfirmed")[-1]
        assert ev["reason"] == "shipment_lock_timeout" and ev["op_created"] is True and ev["op_id"] == op.id
        assert "opt_out" not in _writes(http, key)
        _due(s, op.id)
        stats = outbox.retry_failed(s, client_for=lambda o, x: client, op_ids=[op.id])
    assert stats["ok"] == 1 and _writes(http, key) == {"opt_out": 1}


def test_reattempt_lock_timeout_still_stores_nothing(mock_tms):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client)
        with locks.shipment_lock(sh.tenant, sh.awb):
            res = outbox.execute(s, client, sh, "reattempt", D1, deadline=Deadline(0.05))
        assert res.op_id is None
        assert not s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sh.id)).all()


# ------------------------------------------------------------------ L2

def test_insert_conflict_without_a_row_is_an_error_not_an_assert(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client, "CUSTOMER_REFUSED")
        payload = {"reason": "r"}
        k = outbox.idempotency_key(sh.tenant, sh.awb, sh.ndr_id, "rto", payload)
        s.add(WritebackOp(shipment_id=sh.id, ndr_id=sh.ndr_id, action="rto", payload_json=json.dumps(payload), idempotency_key=k))
        s.commit()
        monkeypatch.setattr(outbox, "_fresh_op", lambda session, key: None)  # never finds the conflicting row
        res = outbox.execute(s, client, sh, "rto", payload)
    assert res.status == "unconfirmed" and res.landed == "unknown"
    assert "rto" not in _writes(http, key)


# ------------------------------------------------------------------ resume never escapes

def test_resume_never_raises(mock_tms, monkeypatch):
    srv, http, key, client = _setup(mock_tms)
    with session_scope() as s:
        sh = _shipment(s, client, "COD_NOT_READY")
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 1.0)
        first = outbox.execute(s, client, sh, "prepaid", {})
        monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
        op = s.get(WritebackOp, first.op_id)

        def raiser(*a, **k):
            raise KeyError("x")

        monkeypatch.setattr(outbox, "_dispatch", raiser)
        res = outbox.resume(s, client, op)
    assert res.status == "unconfirmed" and res.landed == "unknown"
