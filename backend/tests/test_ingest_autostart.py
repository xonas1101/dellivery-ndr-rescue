"""B-16 (F6): auto-start conversations from ingested NDRs (CONTRACTS C2.7).

AC1 flag on: a new mock NDR gets a first agent message within one poll cycle.
AC2 an NDR older than service start, or for an opted-out AWB, gets no message; a second poll
    creates no duplicate conversation (idempotent per tenant + AWB + ndr_id, race-safe).
AC3 flag off: no conversation is started.
"""
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlmodel import select

from app.config import Settings
from app.db import session_scope
from app.ingest import autostart
from app.ingest.autostart import AutoStarter
from app.ingest.poller import PollState, poll_once
from app.ingest.service import upsert_ndr
from app.main import _make_autostart_job, _make_poll_job, autostart_active, create_app, register_jobs, retry_active
from app.models import Conversation, Message, OptOut, Shipment, TimelineEvent
from app.tms.client import RateLimiter, TmsClient, set_client_builder
from tests.conftest import ECHO_ORCHESTRATOR


def _now():
    return datetime.now(timezone.utc)


def _tenant(mock_tms, name="autostart"):
    srv, http = mock_tms
    key = http.post("/v1/sandbox/tenants", json={"name": name}).json()["api_key"]
    client = TmsClient(key, http=http, limiter=RateLimiter(100000), sleep=lambda s: None)
    return srv, http, key, client


def _new_ndr(http, key, reason="CUSTOMER_NOT_REACHABLE", language="en") -> dict:
    r = http.post("/v1/sandbox/ndr", headers={"Authorization": f"Bearer {key}"},
                  json={"reason_code": reason, "language": language, "customer_name": "Auto Start"})
    assert r.status_code == 201, r.text
    return r.json()


def _starter(client, since=None, **kw) -> AutoStarter:
    return AutoStarter(client=client, since=since or (_now() - timedelta(seconds=1)), **kw)


def _caught_up() -> PollState:
    # The mock feed has 2000 seeds (40 pages): start at the end, as a caught-up poller does.
    return PollState(page=41, caught_up=True)


def _convs(s, tenant, awb):
    ship = s.exec(select(Shipment).where(Shipment.tenant == tenant, Shipment.awb == awb)).first()
    if ship is None:
        return []
    return s.exec(select(Conversation).where(Conversation.shipment_id == ship.id)).all()


def _markers(s, tenant, awb):
    ship = s.exec(select(Shipment).where(Shipment.tenant == tenant, Shipment.awb == awb)).one()
    evs = s.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == ship.id, TimelineEvent.type == "auto_start")).all()
    return [json.loads(e.detail_json) for e in evs]


def _agent_messages(s, conversation_id):
    return s.exec(select(Message).where(Message.conversation_id == conversation_id, Message.role == "agent")).all()


class _CountingGets:
    """Wraps client.get_shipment to count TMS shipment reads."""

    def __init__(self, client, monkeypatch):
        self.calls = 0
        real = client.get_shipment

        def wrapped(*a, **k):
            self.calls += 1
            return real(*a, **k)

        monkeypatch.setattr(client, "get_shipment", wrapped)


# ------------------------------------------------------------------ AC1, AC2 with the real orchestrator

def test_ac1_new_ndr_greeted_within_one_poll_cycle_and_seeds_never_started(mock_tms):
    srv, http, key, client = _tenant(mock_tms)
    starter = _starter(client)
    state = PollState()
    with session_scope() as s:
        caught = poll_once(s, client, on_new=starter.on_new, state=state)  # full catch-up: 2000 seeds
        assert caught["new"] == 2000 and state.caught_up
        assert caught["on_new"] == {"stale": 2000}  # attempted before service start (AC2)
        n_convs = len(s.exec(select(Conversation).join(Shipment).where(Shipment.tenant == client.tenant)).all())
    assert n_convs == 0

    ndr = _new_ndr(http, key, language="hi")
    with session_scope() as s:
        stats = poll_once(s, client, on_new=starter.on_new, state=state)
    assert stats["new"] == 1 and stats["on_new"] == {"started": 1}
    with session_scope() as s:
        convs = _convs(s, client.tenant, ndr["awb"])
        assert len(convs) == 1
        conv = convs[0]
        assert conv.channel == "web" and conv.tms_api_key is None and conv.state == "OPENED"
        assert conv.first_contact_at is not None
        assert len(_agent_messages(s, conv.id)) >= 1  # the first agent message
        assert _markers(s, client.tenant, ndr["awb"]) == [
            {"ndr_id": ndr["ndr_id"], "result": "started", "conversation_id": conv.id,
             "messages": len(_agent_messages(s, conv.id))}]

    # AC2: a second poll (and a sweep, and a direct repeat call) creates no duplicate.
    with session_scope() as s:
        again = poll_once(s, client, on_new=starter.on_new, state=state)
        assert again["new"] == 0
        sweep = starter.sweep(s)
        assert sweep["attempted"] == 0
        ship = s.exec(select(Shipment).where(Shipment.tenant == client.tenant, Shipment.awb == ndr["awb"])).one()
        assert starter.on_new(s, ship) == "exists"
    with session_scope() as s:
        assert len(_convs(s, client.tenant, ndr["awb"])) == 1
        assert len(_markers(s, client.tenant, ndr["awb"])) == 1


def test_ac2_locally_opted_out_awb_gets_nothing_and_no_tms_read(mock_tms, monkeypatch):
    srv, http, key, client = _tenant(mock_tms)
    ndr = _new_ndr(http, key)
    with session_scope() as s:
        s.add(OptOut(tenant=client.tenant, awb=ndr["awb"], source="customer"))
    gets = _CountingGets(client, monkeypatch)
    starter = _starter(client)
    with session_scope() as s:
        stats = poll_once(s, client, on_new=starter.on_new, state=_caught_up())
    assert stats["on_new"].get("opted_out") == 1
    assert gets.calls == 0  # decided before any TMS call
    with session_scope() as s:
        assert _convs(s, client.tenant, ndr["awb"]) == []
        assert _markers(s, client.tenant, ndr["awb"])[0]["result"] == "opted_out"
        assert starter.sweep(s)["attempted"] == 0  # final: never retried


def test_ac2_tms_opted_out_awb_gets_closed_conversation_without_message(mock_tms):
    srv, http, key, client = _tenant(mock_tms)
    ndr = _new_ndr(http, key)
    # Opted out in the TMS through another channel: no local OptOut row.
    r = http.post(f"/v1/shipments/{ndr['awb']}/opt-out", headers={"Authorization": f"Bearer {key}"}, json={})
    assert r.status_code == 200
    starter = _starter(client)
    with session_scope() as s:
        stats = poll_once(s, client, on_new=starter.on_new, state=_caught_up())
    assert stats["on_new"].get("opted_out_tms") == 1
    with session_scope() as s:
        convs = _convs(s, client.tenant, ndr["awb"])
        assert len(convs) == 1 and convs[0].state == "CLOSED" and convs[0].outcome == "opt_out"
        assert _agent_messages(s, convs[0].id) == []
        assert s.get(OptOut, (client.tenant, ndr["awb"])) is not None  # C1.3 rule 12
        assert _markers(s, client.tenant, ndr["awb"])[0]["result"] == "opted_out_tms"


def test_ac2_ndr_older_than_service_start_is_not_started(mock_tms):
    srv, http, key, client = _tenant(mock_tms)
    ndr = _new_ndr(http, key)
    starter = _starter(client, since=_now() + timedelta(hours=1))  # service started after the NDR
    with session_scope() as s:
        stats = poll_once(s, client, on_new=starter.on_new, state=_caught_up())
        assert stats["on_new"].get("stale", 0) >= 1 and "started" not in stats["on_new"]
        assert starter.sweep(s)["attempted"] == 0
    with session_scope() as s:
        assert _convs(s, client.tenant, ndr["awb"]) == []


def test_new_ndr_on_same_awb_gets_its_own_conversation(mock_tms):
    """Idempotency is per (tenant, AWB, ndr_id): a later failed attempt is a new NDR."""
    srv, http, key, client = _tenant(mock_tms)
    ndr = _new_ndr(http, key)
    starter = _starter(client)
    state = _caught_up()
    with session_scope() as s:
        poll_once(s, client, on_new=starter.on_new, state=state)
    r = http.post(f"/v1/_debug/shipments/{ndr['awb']}/delivery_failed", params={"api_key": key})
    assert r.status_code in (200, 201), r.text
    with session_scope() as s:
        stats = poll_once(s, client, on_new=starter.on_new, state=state)
        assert stats["on_new"].get("started") == 1
    with session_scope() as s:
        convs = _convs(s, client.tenant, ndr["awb"])
        markers = _markers(s, client.tenant, ndr["awb"])
    assert len(convs) == 2 and len({m["ndr_id"] for m in markers}) == 2


# ------------------------------------------------------------------ races (never start twice)

def _ingest(client, ndr, source="poll"):
    with session_scope() as s:
        ship, is_new = upsert_ndr(s, client.tenant, ndr, source=source)
        assert is_new
        return ship.id


class _SlowEcho:
    """ECHO start that sleeps inside, widening the race window."""

    def __init__(self, delay=0.2):
        self.delay = delay
        self.calls = 0

    def start_conversation(self, session, shipment, **kw):
        self.calls += 1
        time.sleep(self.delay)
        return ECHO_ORCHESTRATOR.start_conversation(session, shipment, **kw)


def test_concurrent_starts_for_one_ndr_make_one_conversation(mock_tms, monkeypatch):
    srv, http, key, client = _tenant(mock_tms)
    ndr = _new_ndr(http, key)
    shipment_id = _ingest(client, ndr)
    slow = _SlowEcho()
    monkeypatch.setattr(autostart, "_orchestrator", lambda: slow)
    starter = _starter(client)
    barrier = threading.Barrier(4)
    results = []

    def worker(i):
        with session_scope() as s:
            ship = s.get(Shipment, shipment_id)
            barrier.wait()
            if i % 2:
                results.append(starter.on_new(s, ship))  # poll / webhook callbacks
            else:
                results.append(starter.sweep(s).get("started", 0) and "started" or "swept")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert results.count("started") == 1, results
    assert slow.calls == 1
    with session_scope() as s:
        assert len(_convs(s, client.tenant, ndr["awb"])) == 1
        assert [m["result"] for m in _markers(s, client.tenant, ndr["awb"])] == ["started"]


def test_conversation_created_elsewhere_for_this_ndr_counts_as_started(mock_tms, monkeypatch):
    srv, http, key, client = _tenant(mock_tms)
    ndr = _new_ndr(http, key)
    shipment_id = _ingest(client, ndr)
    with session_scope() as s:
        ECHO_ORCHESTRATOR.start_conversation(s, s.get(Shipment, shipment_id), channel="web")
    monkeypatch.setattr(autostart, "_orchestrator", lambda: pytest.fail("must not start"))
    with session_scope() as s:
        assert _starter(client).on_new(s, s.get(Shipment, shipment_id)) == "exists"


# ------------------------------------------------------------------ budget, failures, skips

def test_budget_skip_defers_then_the_sweep_starts_it(mock_tms, monkeypatch):
    srv, http, key, client = _tenant(mock_tms)
    ndr = _new_ndr(http, key)
    shipment_id = _ingest(client, ndr, source="webhook")
    clock = {"t": 1000.0}
    lim = RateLimiter(28, clock=lambda: clock["t"], sleep=lambda s: None)
    for _ in range(13):
        lim.acquire()  # 15 free: an optional read must leave 16
    budget_client = TmsClient(key, http=http, limiter=lim, sleep=lambda s: None)
    monkeypatch.setattr(autostart, "_orchestrator", lambda: ECHO_ORCHESTRATOR)
    starter = _starter(budget_client, optional_headroom=16)
    with session_scope() as s:
        assert starter.on_new(s, s.get(Shipment, shipment_id)) == "deferred"
    assert budget_client.stats["requests"] == 0  # nothing sent: C2.3 optional headroom kept
    with session_scope() as s:
        assert _convs(s, client.tenant, ndr["awb"]) == [] and _markers(s, client.tenant, ndr["awb"]) == []
    clock["t"] += 61  # the window frees up
    with session_scope() as s:
        stats = starter.sweep(s)
    assert stats.get("started") == 1
    with session_scope() as s:
        assert len(_convs(s, client.tenant, ndr["awb"])) == 1


def test_tms_read_failure_defers_and_never_greets_blind(mock_tms, monkeypatch):
    srv, http, key, client = _tenant(mock_tms)
    ndr = _new_ndr(http, key)
    shipment_id = _ingest(client, ndr)

    def handler(req):
        return httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "x"}})

    broken = TmsClient(key, http=httpx.Client(base_url="http://t", transport=httpx.MockTransport(handler)),
                       limiter=RateLimiter(10**6), sleep=lambda s: None, max_retries=1)
    monkeypatch.setattr(autostart, "_orchestrator", lambda: pytest.fail("must not start without the TMS state"))
    with session_scope() as s:
        assert _starter(broken).on_new(s, s.get(Shipment, shipment_id)) == "deferred"
        assert _markers(s, client.tenant, ndr["awb"]) == []


def _fake_client(key, shipment_body):
    def handler(req):
        return httpx.Response(200, json=shipment_body)

    return TmsClient(key, http=httpx.Client(base_url="http://t", transport=httpx.MockTransport(handler)),
                     limiter=RateLimiter(10**6), sleep=lambda s: None)


def test_shipment_no_longer_in_ndr_status_is_not_contacted(mock_tms, monkeypatch):
    srv, http, key, client = _tenant(mock_tms)
    ndr = _new_ndr(http, key)
    shipment_id = _ingest(client, ndr)
    fake = _fake_client(key, {"awb": ndr["awb"], "status": "RTO_CONFIRMED", "next_attempt": None, "opted_out": False,
                              "timeline": []})
    monkeypatch.setattr(autostart, "_orchestrator", lambda: pytest.fail("must not start"))
    with session_scope() as s:
        assert _starter(fake).on_new(s, s.get(Shipment, shipment_id)) == "not_open"
        m = _markers(s, client.tenant, ndr["awb"])
    assert m[0]["result"] == "not_open" and m[0]["tms_status"] == "RTO_CONFIRMED"


def test_orchestrator_error_is_marked_and_not_retried(mock_tms, monkeypatch, caplog):
    srv, http, key, client = _tenant(mock_tms)
    ndr = _new_ndr(http, key)
    shipment_id = _ingest(client, ndr)

    class Boom:
        calls = 0

        def start_conversation(self, session, shipment, **kw):
            Boom.calls += 1
            ECHO_ORCHESTRATOR.start_conversation(session, shipment, **kw)  # half-done work is rolled back
            raise RuntimeError(f"boom {key} 9876543210")

    monkeypatch.setattr(autostart, "_orchestrator", lambda: Boom())
    starter = _starter(client)
    with session_scope() as s:
        assert starter.on_new(s, s.get(Shipment, shipment_id)) == "error"
        assert starter.sweep(s)["attempted"] == 0
    assert Boom.calls == 1
    with session_scope() as s:
        assert _convs(s, client.tenant, ndr["awb"]) == []
        assert _markers(s, client.tenant, ndr["awb"])[0]["result"] == "error"
    out = "\n".join(r.getMessage() for r in caplog.records)
    assert "RuntimeError" in out and key not in out and "9876543210" not in out


def test_demo_shipments_other_tenants_and_expired_ndrs_are_skipped(mock_tms, monkeypatch):
    srv, http, key, client = _tenant(mock_tms)
    monkeypatch.setattr(autostart, "_orchestrator", lambda: pytest.fail("must not start"))
    demo = _new_ndr(http, key)
    demo_id = _ingest(client, demo, source="demo")
    other = _new_ndr(http, key)
    with session_scope() as s:
        other_ship, _ = upsert_ndr(s, "someothertenant", other, source="eval")
        other_id = other_ship.id
    old = _new_ndr(http, key)
    old_id = _ingest(client, old)
    starter = _starter(client, since=_now() - timedelta(days=2), max_age_min=0.0)
    with session_scope() as s:
        assert starter.on_new(s, s.get(Shipment, demo_id)) == "demo"
        assert starter.on_new(s, s.get(Shipment, other_id)) == "stale"
        assert starter.on_new(s, s.get(Shipment, old_id)) == "expired"
        assert _markers(s, client.tenant, old["awb"])[0]["result"] == "expired"


def test_webhook_ingested_ndr_is_started_by_the_sweep(mock_tms, monkeypatch):
    srv, http, key, client = _tenant(mock_tms)
    ndr = _new_ndr(http, key)
    _ingest(client, ndr, source="webhook")  # the webhook route calls no callback today
    monkeypatch.setattr(autostart, "_orchestrator", lambda: ECHO_ORCHESTRATOR)
    with session_scope() as s:
        assert _starter(client).sweep(s).get("started") == 1
    with session_scope() as s:
        assert len(_convs(s, client.tenant, ndr["awb"])) == 1


# ------------------------------------------------------------------ AC3 and wiring in app.main

def _cfg(**kw) -> Settings:
    kw.setdefault("poll_interval_s", 3600)
    kw.setdefault("autostart_interval_s", 3600)
    return Settings(_env_file=None, **kw)


def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv("AUTOSTART_ENABLED", raising=False)
    cfg = Settings(_env_file=None)
    assert cfg.autostart_enabled is False and autostart_active(cfg) is False


@pytest.mark.parametrize(
    "enabled, key, poll, secret, expected",
    [
        (False, "k", True, "", False),
        (True, "", True, "", False),
        (True, "k", False, "", False),  # no ingest source for our tenant (host default)
        (True, "k", False, "w" * 16, True),  # the webhook feeds the same path (B-15)
        (True, "k", False, "w", False),  # a secret under 16 characters does not mount the webhook (B-08)
    ],
)
def test_autostart_active_and_jobs(enabled, key, poll, secret, expected):
    from apscheduler.schedulers.background import BackgroundScheduler

    cfg = _cfg(autostart_enabled=enabled, tms_api_key=key, poll_enabled=poll, webhook_secret=secret)
    assert autostart_active(cfg) is expected
    sched = BackgroundScheduler()
    register_jobs(sched, cfg)
    assert (sched.get_job("autostart") is not None) is expected
    if expected:
        assert retry_active(cfg)


def test_health_reports_autostart():
    from fastapi.testclient import TestClient

    with TestClient(create_app(_cfg())) as c:
        assert c.get("/health").json()["autostart"] is False


@pytest.fixture
def builder(mock_tms):
    srv, http = mock_tms
    set_client_builder(lambda k: TmsClient(k, http=http, limiter=RateLimiter(100000), sleep=lambda s: None))
    yield
    set_client_builder(None)


@pytest.mark.parametrize("enabled", [False, True])
def test_ac3_poll_job_starts_only_with_the_flag(mock_tms, builder, monkeypatch, enabled):
    srv, http, key, client = _tenant(mock_tms, name=f"job-{enabled}")
    monkeypatch.setattr(autostart, "_orchestrator", lambda: ECHO_ORCHESTRATOR)
    cfg = _cfg(tms_api_key=key, poll_enabled=True, autostart_enabled=enabled, poll_idle_interval_s=0, poll_max_pages=100)
    job = _make_poll_job(cfg, started_at=_now() - timedelta(seconds=1))
    job()  # catch up on the seeds
    ndr = _new_ndr(http, key)
    job()  # the cycle that ingests the new NDR
    with session_scope() as s:
        assert s.exec(select(Shipment).where(Shipment.tenant == client.tenant, Shipment.awb == ndr["awb"])).first()
        convs = _convs(s, client.tenant, ndr["awb"])
        n_all = len(s.exec(select(Conversation).join(Shipment).where(Shipment.tenant == client.tenant)).all())
    assert len(convs) == (1 if enabled else 0)
    assert n_all == (1 if enabled else 0)  # no seed was started


def test_autostart_job_sweeps_with_the_flag(mock_tms, builder, monkeypatch):
    srv, http, key, client = _tenant(mock_tms, name="sweep-job")
    monkeypatch.setattr(autostart, "_orchestrator", lambda: ECHO_ORCHESTRATOR)
    ndr = _new_ndr(http, key)
    _ingest(client, ndr, source="webhook")
    cfg = _cfg(tms_api_key=key, webhook_secret="w" * 16, autostart_enabled=True)
    _make_autostart_job(cfg, _now() - timedelta(seconds=5))()
    with session_scope() as s:
        assert len(_convs(s, client.tenant, ndr["awb"])) == 1
