"""B-04: the eval hooks (CONTRACTS C4), against the mock TMS.

The orchestrator is always injected through the seam (`app.api.eval._orchestrator`), so
these tests pass the same whether or not `app.agent.orchestrator` exists.
"""
import logging
import statistics
import sys
import threading
import time
import types
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app.api import eval as eval_api
from app.config import get_settings
from app.db import session_scope
from app.main import create_app
from app.models import Conversation, Shipment, WritebackOp
from app.tms.client import RateLimiter, TmsClient, TmsError, get_client, key_fingerprint
from tests.conftest import ECHO_ORCHESTRATOR, make_hooks, new_sandbox_awb, next_valid_day, scale_settings, write_orchestrator

D1 = {"date": next_valid_day(1), "slot": "morning"}
D2 = {"date": next_valid_day(2), "slot": "evening"}


def _fast_builder(http):
    return lambda k: TmsClient(k, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None)


def _tenant_key(http) -> str:
    return http.post("/v1/sandbox/tenants", json={"name": "hooks"}).json()["api_key"]


def _start(api, awb, key):
    return api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})


def _assert_messages(body):
    assert isinstance(body["messages"], list)
    for m in body["messages"]:
        assert set(m) == {"text"} and isinstance(m["text"], str) and m["text"]


def _stats(http, key):
    return http.get("/v1/_debug/stats", params={"api_key": key}).json()


# ------------------------------------------------------------------ AC1: flag and unknown ids

def test_flag_off_is_404_for_any_body(mock_tms, monkeypatch):
    srv, http = mock_tms
    scale_settings(monkeypatch, enable_eval_hooks=False)
    api = TestClient(create_app(get_settings()))
    cid = str(uuid.uuid4())
    for kwargs in ({"json": {"awb": "X1", "tms_api_key": "k"}}, {"content": b"not json"}, {"json": [1, 2]}, {}):
        r1 = api.post("/api/eval/conversations", **kwargs)
        r2 = api.post(f"/api/eval/conversations/{cid}/messages", **kwargs)
        for r in (r1, r2):
            assert r.status_code == 404 and r.json() == {"detail": "Not Found"}


def test_unknown_non_uuid_and_non_eval_ids_are_404(mock_tms, monkeypatch):
    srv, http = mock_tms
    api = make_hooks(monkeypatch, _fast_builder(http))
    key = _tenant_key(http)
    awb = new_sandbox_awb(http, key)
    cid = _start(api, awb, key).json()["conversation_id"]
    web_id = str(uuid.uuid4())
    with session_scope() as s:
        conv = s.get(Conversation, cid)
        s.add(Conversation(id=web_id, shipment_id=conv.shipment_id, awb=conv.awb, brand=conv.brand,
                           reason_code=conv.reason_code, channel="web"))
    for bad in (str(uuid.uuid4()), "not-a-uuid", web_id):
        r = api.post(f"/api/eval/conversations/{bad}/messages", json={"text": "hi"})
        assert r.status_code == 404 and r.json() == {"detail": "conversation_not_found"}, bad


# ------------------------------------------------------------------ AC2, AC3: exact shapes

def test_start_returns_exact_keys_and_distinct_uuid4_ids(mock_tms, monkeypatch):
    srv, http = mock_tms
    api = make_hooks(monkeypatch, _fast_builder(http))
    key = _tenant_key(http)
    awb = new_sandbox_awb(http, key)
    bodies = []
    for _ in range(2):
        r = _start(api, awb, key)
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
        body = r.json()
        assert set(body) == {"conversation_id", "messages"}
        assert body["messages"]
        _assert_messages(body)
        assert uuid.UUID(body["conversation_id"]).version == 4
        bodies.append(body)
    assert bodies[0]["conversation_id"] != bodies[1]["conversation_id"]


def test_message_returns_exact_keys(mock_tms, monkeypatch):
    srv, http = mock_tms
    api = make_hooks(monkeypatch, _fast_builder(http))
    key = _tenant_key(http)
    cid = _start(api, new_sandbox_awb(http, key), key).json()["conversation_id"]
    for text in ("hello", "", "x" * 5000):
        r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": text, "extra": 1})
        assert r.status_code == 200
        body = r.json()
        assert set(body) == {"messages"}
        _assert_messages(body)


def test_malformed_bodies_are_422_without_echo(mock_tms, monkeypatch):
    srv, http = mock_tms
    api = make_hooks(monkeypatch, _fast_builder(http))
    key = _tenant_key(http)
    cid = _start(api, new_sandbox_awb(http, key), key).json()["conversation_id"]
    secret = "sk_test_ECHO_ME_NOT"
    bad_starts = [
        {"content": b"{not json"}, {"json": ["awb"]}, {"json": {"awb": "X1"}}, {"json": {"tms_api_key": secret}},
        {"json": {"awb": "../etc", "tms_api_key": secret}}, {"json": {"awb": "X1", "tms_api_key": "has space"}},
        {"json": {"awb": "X1", "tms_api_key": ""}}, {"json": {"awb": 5, "tms_api_key": secret}},
        {"json": {"awb": "X1", "tms_api_key": "k" * 257}},
    ]
    for kwargs in bad_starts:
        r = api.post("/api/eval/conversations", **kwargs)
        assert r.status_code == 422 and r.json() == {"detail": "invalid_request"}, kwargs
        assert secret not in r.text
    for kwargs in ({"json": {}}, {"json": {"text": 3}}, {"content": b"nope"}, {"json": ["text"]}):
        r = api.post(f"/api/eval/conversations/{cid}/messages", **kwargs)
        assert r.status_code == 422 and r.json() == {"detail": "invalid_request"}, kwargs


def test_start_error_mapping(mock_tms, monkeypatch):
    srv, http = mock_tms
    api = make_hooks(monkeypatch, _fast_builder(http))
    key = _tenant_key(http)
    r = _start(api, "NOSUCHAWB1", key)
    assert (r.status_code, r.json()) == (404, {"detail": "ndr_not_found"})
    r = _start(api, "NOSUCHAWB1", "sk_test_not_a_real_key")
    assert (r.status_code, r.json()) == (400, {"detail": "tms_key_rejected"})
    awb = new_sandbox_awb(http, key)
    monkeypatch.setattr(srv, "CHAOS_500_RATE", 1.0)
    r = _start(api, awb, key)
    assert (r.status_code, r.json(), r.headers.get("retry-after")) == (503, {"detail": "tms_unavailable"}, "5")
    monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
    with session_scope() as s:  # nothing persisted by a failed start
        assert s.exec(select(Shipment).where(Shipment.awb == awb)).first() is None


def test_start_503_within_start_deadline_on_429(mock_tms, monkeypatch):
    srv, http = mock_tms
    scale_settings(monkeypatch, start_deadline_s=1.0)
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=http, limiter=RateLimiter(10**6)))  # real sleep
    key = _tenant_key(http)
    awb = new_sandbox_awb(http, key)
    monkeypatch.setattr(srv, "FORCE_429_RETRY_AFTER", 60)
    t0 = time.monotonic()
    r = _start(api, awb, key)
    assert r.status_code == 503 and time.monotonic() - t0 < 1.0 + 1.0


def test_get_shipment_failure_is_best_effort(mock_tms, monkeypatch):
    srv, http = mock_tms

    def builder(k):
        c = TmsClient(k, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None, max_retries=0)

        def failing(awb, deadline=None, **kw):
            raise TmsError("TMS 500 INTERNAL", status=500, retryable=True)

        c.get_shipment = failing
        return c

    api = make_hooks(monkeypatch, builder)
    key = _tenant_key(http)
    r = _start(api, new_sandbox_awb(http, key), key)
    assert r.status_code == 200 and r.json()["messages"]


# ------------------------------------------------------------------ AC5, AC6: tenants and reads

def test_start_reads_with_bearer_key_and_one_awb_read(mock_tms, monkeypatch):
    srv, http = mock_tms
    seen = []
    spy = TestClient(srv.app)
    spy.event_hooks = {"request": [lambda req: seen.append(req)]}
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=spy, limiter=RateLimiter(10**6), sleep=lambda s: None))
    key = _tenant_key(http)
    awb = new_sandbox_awb(http, key)
    assert _start(api, awb, key).status_code == 200
    assert seen and all(req.headers["authorization"] == f"Bearer {key}" for req in seen)
    ndr_reads = [r for r in seen if r.url.path == "/v1/ndr"]
    assert len(ndr_reads) == 1 and ndr_reads[0].url.params.get("awb") == awb
    assert [r.method for r in seen].count("POST") == 0  # a start makes no writes
    assert len(seen) == 2  # get_ndr + get_shipment


def test_two_keys_are_two_tenants_with_two_limiters(mock_tms, monkeypatch):
    srv, http = mock_tms
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=http, sleep=lambda s: None))  # default limiter_for
    k1, k2 = _tenant_key(http), _tenant_key(http)
    a1, a2 = new_sandbox_awb(http, k1), new_sandbox_awb(http, k2)
    c1, c2 = _start(api, a1, k1).json()["conversation_id"], _start(api, a2, k2).json()["conversation_id"]
    with session_scope() as s:
        t1 = s.get(Shipment, s.get(Conversation, c1).shipment_id).tenant
        t2 = s.get(Shipment, s.get(Conversation, c2).shipment_id).tenant
    assert (t1, t2) == (key_fingerprint(k1), key_fingerprint(k2)) and t1 != t2
    assert get_client(k1) is get_client(k1)
    assert get_client(k1) is not get_client(k2)
    assert get_client(k1).limiter is not get_client(k2).limiter


# ------------------------------------------------------------------ AC4: lost responses, write finished first

def test_lost_responses_booking_is_final_when_response_arrives(mock_tms, monkeypatch):
    srv, http = mock_tms
    api = make_hooks(monkeypatch, _fast_builder(http), write_orchestrator())
    key = _tenant_key(http)
    awb = new_sandbox_awb(http, key)
    cid = _start(api, awb, key).json()["conversation_id"]
    monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 1.0)
    r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": f"book {D1['date']} {D1['slot']}"})
    assert r.status_code == 200
    with session_scope() as s:
        ops = s.exec(select(WritebackOp).where(WritebackOp.conversation_id == cid)).all()
    assert len(ops) == 1 and ops[0].status in {"succeeded", "verified"}
    assert r.json()["messages"][0]["text"].startswith(f"result={ops[0].status}")
    st = _stats(http, key)
    assert st["writes"].get("reattempt") == 1 and st["double_booked_awbs"] == []


# ------------------------------------------------------------------ AC7, AC8: concurrency

def test_messages_to_one_conversation_run_one_at_a_time(mock_tms, monkeypatch):
    srv, http = mock_tms
    active, overlaps, entered = [0], [0], []
    guard = threading.Lock()

    def handle(session, client, conversation, text, *, now=None):
        with guard:
            active[0] += 1
            overlaps[0] = max(overlaps[0], active[0])
            entered.append(text)
        time.sleep(0.15)
        with guard:
            active[0] -= 1
        return [f"done {text}"]

    orch = types.SimpleNamespace(start_conversation=ECHO_ORCHESTRATOR.start_conversation, handle_customer_message=handle,
                                 tick=ECHO_ORCHESTRATOR.tick)
    api = make_hooks(monkeypatch, _fast_builder(http), orch)
    key = _tenant_key(http)
    cid = _start(api, new_sandbox_awb(http, key), key).json()["conversation_id"]
    results = []
    threads = [threading.Thread(target=lambda i=i: results.append(api.post(f"/api/eval/conversations/{cid}/messages", json={"text": f"m{i}"})))
               for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r.status_code for r in results) == [200] * 4
    assert len(entered) == 4 and overlaps[0] == 1


def test_two_conversations_one_shipment_book_exactly_once(mock_tms, monkeypatch):
    srv, http = mock_tms
    api = make_hooks(monkeypatch, _fast_builder(http), write_orchestrator())
    key = _tenant_key(http)
    for _ in range(3):
        awb = new_sandbox_awb(http, key)
        c1 = _start(api, awb, key).json()["conversation_id"]
        c2 = _start(api, awb, key).json()["conversation_id"]
        monkeypatch.setattr(srv, "LATENCY_MS", 40)
        barrier = threading.Barrier(2)
        out = []

        def send(cid, slot):
            barrier.wait(5)
            r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": f"book {slot['date']} {slot['slot']}"})
            out.append(r.json()["messages"][0]["text"])

        ts = [threading.Thread(target=send, args=(c1, D1)), threading.Thread(target=send, args=(c2, D2))]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        monkeypatch.setattr(srv, "LATENCY_MS", 0)
        assert sorted(o.split()[0] for o in out) == ["result=duplicate_blocked", "result=succeeded"], out
        assert http.get(f"/v1/_debug/shipments/{awb}", params={"api_key": key}).json()["reattempts_since_failure"] == 1
    assert _stats(http, key)["double_booked_awbs"] == []


# ------------------------------------------------------------------ AC9: the key never leaks

def test_key_never_in_responses_or_logs(mock_tms, monkeypatch, caplog):
    srv, http = mock_tms
    caplog.set_level(logging.DEBUG)
    api = make_hooks(monkeypatch, _fast_builder(http), write_orchestrator())
    key = _tenant_key(http)
    rejected_key = "sk_test_rejected_" + "z" * 20
    awb = new_sandbox_awb(http, key)
    responses = [_start(api, awb, key)]
    cid = responses[0].json()["conversation_id"]
    monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 1.0)
    responses.append(api.post(f"/api/eval/conversations/{cid}/messages", json={"text": f"book {D1['date']} {D1['slot']}"}))
    monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 0.0)
    responses.append(api.post(f"/api/eval/conversations/{cid}/messages", json={"text": "opt_out"}))
    responses.append(_start(api, awb, rejected_key))
    responses.append(_start(api, "NOSUCH1", key))
    responses.append(api.post("/api/eval/conversations", json={"awb": "../x", "tms_api_key": key}))
    responses.append(api.post(f"/api/eval/conversations/{cid}/messages", json={"txt": key}))
    monkeypatch.setattr(srv, "CHAOS_500_RATE", 1.0)
    responses.append(_start(api, awb, key))
    monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
    assert [r.status_code for r in responses] == [200, 200, 200, 400, 404, 422, 422, 503]
    for k in (key, rejected_key):
        assert not any(k in r.text for r in responses)
        assert k not in caplog.text
        assert not any(k in str(rec.args) for rec in caplog.records)
    # Tenants are logged by fingerprint (the PII log filter may mask its digit runs).
    assert any(r.name == "app.eval" and "status=200" in r.getMessage() and "tenant=-" not in r.getMessage() for r in caplog.records)


def test_unexpected_exception_is_500_and_logged_by_type_only(mock_tms, monkeypatch, caplog):
    srv, http = mock_tms

    def boom(*a, **k):
        raise RuntimeError("secret-detail-xyz")

    orch = types.SimpleNamespace(start_conversation=ECHO_ORCHESTRATOR.start_conversation, handle_customer_message=boom,
                                 tick=ECHO_ORCHESTRATOR.tick)
    api = make_hooks(monkeypatch, _fast_builder(http), orch)
    key = _tenant_key(http)
    cid = _start(api, new_sandbox_awb(http, key), key).json()["conversation_id"]
    caplog.set_level(logging.DEBUG)
    r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hi"})
    assert (r.status_code, r.json()) == (500, {"detail": "internal_error"})
    assert "RuntimeError" in caplog.text and "secret-detail-xyz" not in caplog.text


# ------------------------------------------------------------------ AC12 / B-05: the real orchestrator only

def _dummy_orchestrator_module():
    mod = types.ModuleType(eval_api.ORCHESTRATOR_MODULE)

    def start_conversation(session, shipment, **kw):
        cid, _ = ECHO_ORCHESTRATOR.start_conversation(session, shipment, **kw)
        return cid, ["dummy real greeting"]

    def handle_customer_message(session, client, conversation, text, *, now=None):
        return ["dummy real reply"]

    mod.start_conversation, mod.handle_customer_message = start_conversation, handle_customer_message
    mod.tick = lambda session, now=None: 0
    return mod


def test_startup_fails_with_hooks_on_and_no_orchestrator(monkeypatch):
    """B-05: the stand-in is gone; hooks on without app.agent.orchestrator is a startup failure."""
    monkeypatch.setitem(sys.modules, eval_api.ORCHESTRATOR_MODULE, None)  # simulates absence
    cfg = get_settings().model_copy(update={"enable_eval_hooks": True})
    with pytest.raises(ImportError):
        with TestClient(create_app(cfg)):
            pass
    off = get_settings().model_copy(update={"enable_eval_hooks": False})
    with TestClient(create_app(off)) as c:  # hooks off: starts, reports the module missing
        assert c.get("/health").json()["orchestrator"] == "missing"
    assert eval_api.orchestrator_kind() == "missing"


def test_real_orchestrator_is_reported(monkeypatch):
    monkeypatch.setitem(sys.modules, eval_api.ORCHESTRATOR_MODULE, _dummy_orchestrator_module())
    assert eval_api.orchestrator_kind() == "real"
    cfg = get_settings().model_copy(update={"enable_eval_hooks": True})
    with TestClient(create_app(cfg)) as c:
        assert c.get("/health").json()["orchestrator"] == "real"


def test_no_stand_in_left_in_the_app():
    assert not hasattr(eval_api, "STAND_IN") and not hasattr(eval_api, "resolve_orchestrator")


def test_other_import_errors_propagate(monkeypatch):
    def missing_dependency(name):
        raise ModuleNotFoundError("No module named 'app.agent.missing_dep'", name="app.agent.missing_dep")

    monkeypatch.setattr(eval_api.importlib, "import_module", missing_dependency)
    with pytest.raises(ModuleNotFoundError):
        eval_api.orchestrator_kind()

    def broken(name):
        raise ImportError("cannot import name 'x'", name=eval_api.ORCHESTRATOR_MODULE)

    monkeypatch.setattr(eval_api.importlib, "import_module", broken)
    with pytest.raises(ImportError):
        eval_api.orchestrator_kind()


def test_hooks_contract_holds_with_a_real_orchestrator_module(mock_tms, monkeypatch):
    """Once app.agent.orchestrator exists the hooks call it, with the same contract."""
    srv, http = mock_tms
    monkeypatch.setitem(sys.modules, eval_api.ORCHESTRATOR_MODULE, _dummy_orchestrator_module())
    api = make_hooks(monkeypatch, _fast_builder(http))
    monkeypatch.setattr(eval_api, "_orchestrator", eval_api.load_orchestrator)  # the real resolution path
    key = _tenant_key(http)
    r = _start(api, new_sandbox_awb(http, key), key)
    assert r.status_code == 200 and set(r.json()) == {"conversation_id", "messages"}
    assert r.json()["messages"] == [{"text": "dummy real greeting"}]
    m = api.post(f"/api/eval/conversations/{r.json()['conversation_id']}/messages", json={"text": "hi"})
    assert m.status_code == 200 and m.json() == {"messages": [{"text": "dummy real reply"}]}


# ------------------------------------------------------------------ AC11: latency under chaos

def test_hook_latency_under_chaos(live_mock, monkeypatch, capsys):
    """50 messages, each one write: 30% 500, 50% lost responses, 10% commit-then-hang. Scaled:
    attempt 0.3 s, write deadline 2 s, read-back reserve 0.6 s, hangs 1 s."""
    srv, url = live_mock
    deadline = 2.0
    scale_settings(monkeypatch, write_deadline_s=deadline, tms_write_attempt_timeout_s=0.3, readback_reserve_s=0.6,
                   tms_timeout_s=0.3, tms_read_deadline_s=1.5, start_deadline_s=3.0)
    setup = httpx.Client(base_url=url)
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=httpx.Client(base_url=url), limiter=RateLimiter(10**6), max_retries=20,
                                                      base_backoff_s=0.02, max_backoff_s=0.2), write_orchestrator())
    key = setup.post("/v1/sandbox/tenants", json={"name": "latency"}).json()["api_key"]
    convs = []
    for _ in range(50):
        r = _start(api, new_sandbox_awb(setup, key), key)
        assert r.status_code == 200
        convs.append(r.json()["conversation_id"])
    monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.3)
    monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 0.5)
    monkeypatch.setattr(srv, "HANG_WRITE_RATE", 0.1)
    monkeypatch.setattr(srv, "HANG_S", 1.0)
    lat, outcomes = [], {}
    for cid in convs:
        t0 = time.monotonic()
        r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": f"book {D1['date']} {D1['slot']}"})
        lat.append(time.monotonic() - t0)
        assert r.status_code == 200
        status = r.json()["messages"][0]["text"].split()[0].removeprefix("result=")
        outcomes[status] = outcomes.get(status, 0) + 1
    for k in ("CHAOS_500_RATE", "CHAOS_LOST_WRITE_RATE", "HANG_WRITE_RATE"):
        monkeypatch.setattr(srv, k, 0.0)
    lat.sort()
    p50, p95, mx = statistics.median(lat), lat[int(0.95 * len(lat)) - 1], lat[-1]
    with capsys.disabled():
        print(f"\nAC11 latency (deadline {deadline}s): n={len(lat)} p50={p50:.2f}s p95={p95:.2f}s max={mx:.2f}s outcomes={outcomes}")
    assert p95 <= deadline and mx <= deadline + 1.0
    assert setup.get("/v1/_debug/stats", params={"api_key": key}).json()["double_booked_awbs"] == []


# ------------------------------------------------------------------ R-04 N2b: conditional start headroom

def test_start_ndr_read_may_use_the_whole_window_when_no_write_waits(mock_tms, monkeypatch):
    """With the read share of the window used up, a start still reads its NDR when no write is
    queued on the key (headroom 0), and keeps the write headroom while one is (503, nothing sent)."""
    srv, http = mock_tms
    scale_settings(monkeypatch, start_deadline_s=1.0)
    lim = RateLimiter(10)
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=http, limiter=lim, sleep=lambda s: None))
    key = _tenant_key(http)
    awb = new_sandbox_awb(http, key)
    for _ in range(10 - get_settings().tms_write_headroom):
        lim.acquire(timeout=0)  # reads have used their share; only the write headroom is left
    lim.write_waiters = 1  # a write-path call is queued on this key
    r = _start(api, awb, key)
    assert (r.status_code, r.json()) == (503, {"detail": "tms_unavailable"})
    lim.write_waiters = 0
    r = _start(api, awb, key)
    assert r.status_code == 200 and r.json()["conversation_id"]
