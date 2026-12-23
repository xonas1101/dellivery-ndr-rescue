"""B-11: demo endpoints (CONTRACTS C8, C8.0, C8.6), outbox-side chaos (C8.5), the demo jobs switch
and the static frontend mount (C3.11). Mock TMS only; no live calls."""
from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app.api import demo as demo_mod
from app.api import eval as eval_api
from app.config import Settings, get_settings
from app.db import session_scope
from app.ingest.service import upsert_ndr
from app.main import create_app, demo_active, register_jobs, retry_active, tick_active
from app.models import Conversation, Message, Shipment, TimelineEvent, WritebackOp, utcnow
from app.tms import client as client_mod
from app.tms.client import RateLimiter, TmsClient, key_fingerprint
from app.writeback import chaos
from tests.conftest import ECHO_ORCHESTRATOR, new_sandbox_awb, next_valid_day, scale_settings, write_orchestrator

USER = "ops-demo"
PASSWORD = "demo-password-123"
AUTH = {"Authorization": "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()}
POST_H = {**AUTH, "X-Console": "1"}


@pytest.fixture(autouse=True)
def _reset_demo_state():
    demo_mod.BUDGET.reset()
    chaos.set_lost_response_rate(0.0)
    yield
    demo_mod.BUDGET.reset()
    chaos.set_lost_response_rate(0.0)


def _setup(monkeypatch, mock_tms, orchestrator=None, **overrides):
    """Our TMS_API_KEY = a fresh mock tenant; demo and eval hooks on; one shared client per key."""
    srv, http = mock_tms
    key = http.post("/v1/sandbox/tenants", json={"name": "demo"}).json()["api_key"]
    values = dict(tms_api_key=key, enable_demo=True, enable_eval_hooks=True, demo_min_interval_s=0.0,
                  demo_budget_per_min=1000, console_user=USER, console_password=PASSWORD)
    values.update(overrides)
    scale_settings(monkeypatch, **values)
    monkeypatch.setattr(client_mod, "_builder", client_mod._builder)
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    client_mod.set_client_builder(lambda k: TmsClient(k, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None))
    orch = orchestrator or ECHO_ORCHESTRATOR
    monkeypatch.setattr(eval_api, "_orchestrator", lambda: orch)
    return srv, http, key, TestClient(create_app(get_settings()))


def _create(api, reason="CUSTOMER_NOT_REACHABLE", language="hi", **extra):
    return api.post("/api/demo/ndrs", json={"reason_code": reason, "language": language, **extra}, headers=POST_H)


# ------------------------------------------------------------------ flag, auth, config

DEMO_ROUTES = [("GET", "/api/demo/config"), ("POST", "/api/demo/ndrs"), ("GET", "/api/demo/chaos"), ("POST", "/api/demo/chaos"),
               ("POST", "/api/demo/conversations/0b7e9d4c-2a1f-4c3e-9d8b-7a6f5e4d3c2b/messages"),
               ("GET", "/api/demo/conversations/0b7e9d4c-2a1f-4c3e-9d8b-7a6f5e4d3c2b/slot-options"),
               ("POST", "/api/demo/conversations/0b7e9d4c-2a1f-4c3e-9d8b-7a6f5e4d3c2b/remind")]


@pytest.mark.parametrize("method,path", DEMO_ROUTES)
def test_flag_off_is_404_before_the_body_and_auth_still_applies(monkeypatch, mock_tms, method, path):
    *_, api = _setup(monkeypatch, mock_tms, enable_demo=False)
    r = api.request(method, path, headers=POST_H, content=b"not json")
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
    assert api.request(method, path).status_code == 401


@pytest.mark.parametrize("method,path", DEMO_ROUTES)
def test_empty_key_is_503_demo_not_configured(monkeypatch, mock_tms, method, path):
    *_, api = _setup(monkeypatch, mock_tms, tms_api_key="")
    r = api.request(method, path, headers=POST_H, json={})
    assert r.status_code == 503 and r.json() == {"detail": "demo_not_configured"}


def test_config(monkeypatch, mock_tms):
    *_, api = _setup(monkeypatch, mock_tms, demo_budget_per_min=12, demo_min_interval_s=20.0)
    body = api.get("/api/demo/config", headers=AUTH).json()
    assert body == {"enabled": True, "reason_codes": list(demo_mod.REASON_CODES), "languages": ["en", "hi", "hinglish", "ta"],
                    "min_interval_s": 20.0, "budget_per_min": 12, "chaos": {"lost_response_rate": 0.0}}
    assert key_fingerprint(get_settings().tms_api_key) not in json.dumps(body)


@pytest.mark.parametrize("path,body", [("/api/demo/chaos", {"lost_response_rate": 0.5}),
                                       ("/api/demo/ndrs", {"reason_code": "ADDRESS_ISSUE", "language": "en"})])
def test_csrf_four_rejections_and_one_accepted(monkeypatch, mock_tms, path, body):
    *_, api = _setup(monkeypatch, mock_tms)
    raw = json.dumps(body)
    ok = {**AUTH, "X-Console": "1", "Content-Type": "application/json"}
    bad = [{**ok, "Sec-Fetch-Site": "cross-site"}, {**ok, "Origin": "https://evil.example.com"},
           {**ok, "Content-Type": "text/plain"}, {k: v for k, v in ok.items() if k != "X-Console"}]
    for h in bad:
        r = api.post(path, content=raw, headers=h)
        assert r.status_code == 403 and r.json() == {"detail": "csrf_rejected"}, h
    assert chaos.lost_response_rate() == 0.0
    r = api.post(path, content=raw, headers={**ok, "Sec-Fetch-Site": "same-origin", "Origin": "http://testserver"})
    assert r.status_code in (200, 201), r.text


# ------------------------------------------------------------------ C8.2 create, C8.3 play, C8.4 chips

def test_create_returns_a_demo_conversation_that_play_and_chips_drive(monkeypatch, mock_tms):
    *_, key, api = _setup(monkeypatch, mock_tms)
    r = _create(api, language="hi", customer_name="Asha Rao")
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"conversation_id", "awb", "language", "messages"}
    assert body["messages"] and set(body["messages"][0]) == {"id", "role", "text", "language", "created_at", "author", "delivered"}
    assert all(m["role"] == "agent" and m["delivered"] is True for m in body["messages"])
    cid = body["conversation_id"]
    with session_scope() as s:
        conv = s.get(Conversation, cid)
        assert conv.channel == "web" and conv.tms_api_key is None
        sh = s.get(Shipment, conv.shipment_id)
        assert sh.tenant == key_fingerprint(key) and sh.awb == body["awb"]
        ev = s.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == sh.id, TimelineEvent.type == "ndr_received")).first()
        assert json.loads(ev.detail_json)["source"] == "demo"
        assert demo_mod.is_demo_conversation(s, conv)

    r = api.post(f"/api/demo/conversations/{cid}/messages", json={"text": "kal subah"}, headers=POST_H)
    assert r.status_code == 200, r.text
    msgs = r.json()["messages"]
    assert [m["text"] for m in msgs] == ["Thanks, we got your message."] and msgs[0]["delivered"] is True

    r = api.get(f"/api/demo/conversations/{cid}/slot-options", headers=AUTH)
    assert r.status_code == 200
    opts = r.json()
    assert opts["language"] in ("en", "hi", "hinglish", "ta") and opts["options"]
    o = opts["options"][0]
    assert set(o) == {"date", "slot", "label", "text"} and o["label"] == o["text"]


@pytest.mark.parametrize("body", [{"reason_code": "NOPE", "language": "en"}, {"reason_code": "ADDRESS_ISSUE", "language": "fr"},
                                  {"reason_code": "ADDRESS_ISSUE", "language": "en", "customer_name": "Robert'); DROP"},
                                  {"reason_code": "ADDRESS_ISSUE", "language": "en", "customer_name": "x" * 41},
                                  {"reason_code": "ADDRESS_ISSUE", "language": "en", "customer_name": "   "},
                                  {"language": "en"}])
def test_create_invalid_is_422_and_charges_nothing(monkeypatch, mock_tms, body):
    *_, api = _setup(monkeypatch, mock_tms, demo_budget_per_min=2)
    r = api.post("/api/demo/ndrs", json=body, headers=POST_H)
    assert r.status_code == 422 and r.json() == {"detail": "invalid_request"}
    assert _create(api).status_code == 201  # the full budget is still there


def test_create_pacing_interval_is_429_with_retry_after(monkeypatch, mock_tms):
    *_, api = _setup(monkeypatch, mock_tms, demo_min_interval_s=20.0)
    assert _create(api).status_code == 201
    r = _create(api)
    assert r.status_code == 429 and r.json() == {"detail": "demo_rate_limited"}
    assert 1 <= int(r.headers["retry-after"]) <= 20


def test_demo_budget_429_on_play_and_no_tms_call(monkeypatch, mock_tms):
    *_, api = _setup(monkeypatch, mock_tms, demo_budget_per_min=6)
    cid = _create(api).json()["conversation_id"]  # 2 of 6
    assert api.post(f"/api/demo/conversations/{cid}/messages", json={"text": "hi"}, headers=POST_H).status_code == 200  # 6 of 6
    r = api.post(f"/api/demo/conversations/{cid}/messages", json={"text": "hello"}, headers=POST_H)
    assert r.status_code == 429 and r.json() == {"detail": "demo_rate_limited"} and int(r.headers["retry-after"]) >= 1
    with session_scope() as s:
        assert "hello" not in [m.text for m in s.exec(select(Message).where(Message.conversation_id == cid)).all()]


def test_budget_rolling_window_unit():
    t = [1000.0]
    b = demo_mod.DemoBudget(clock=lambda: t[0])
    assert b.reserve(4, 12) is None and b.reserve(4, 12) is None
    t[0] += 30
    assert b.reserve(4, 12) is None
    assert b.reserve(2, 12) == pytest.approx(30.0)  # the first 4 leave the window at +60
    t[0] += 30
    assert b.reserve(4, 12) is None
    assert b.reserve(13, 12) == 60.0
    assert b.reserve(2, 12, min_interval_s=20) is None
    assert b.reserve(2, 12, min_interval_s=20) == pytest.approx(20.0)


def test_create_refuses_an_existing_shipment(monkeypatch, mock_tms):
    srv, http, key, api = _setup(monkeypatch, mock_tms)
    awb = new_sandbox_awb(http, key)
    client = client_mod.get_client(key)
    with session_scope() as s:
        upsert_ndr(s, key_fingerprint(key), client.get_ndr(awb), source="poll")
    monkeypatch.setattr(TmsClient, "create_sandbox_ndr", lambda self, *a: {"awb": awb})
    r = _create(api)
    assert r.status_code == 503 and r.json() == {"detail": "tms_unavailable"} and r.headers["retry-after"] == "5"
    with session_scope() as s:
        sh = s.exec(select(Shipment).where(Shipment.awb == awb)).one()
        assert s.exec(select(Conversation).where(Conversation.shipment_id == sh.id)).first() is None
        sources = [json.loads(e.detail_json)["source"] for e in
                   s.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == sh.id, TimelineEvent.type == "ndr_received")).all()]
        assert sources == ["poll"]


HOOK = "demo-webhook-secret-0001"


def _hook_on_create(monkeypatch, api, change=lambda ndr: ndr, after=lambda awb: None):
    """The TMS delivers its webhook for a new sandbox NDR before the create call has stored it."""
    real = TmsClient.create_sandbox_ndr

    def create(self, *a):
        out = real(self, *a)
        ndr = change(json.loads(json.dumps(self.get_ndr(out["awb"]))))
        r = api.post(f"/api/webhooks/tms/{HOOK}/ndr", json=ndr)
        assert r.status_code == 200 and r.json()["new"] is True
        after(out["awb"])
        return out

    monkeypatch.setattr(TmsClient, "create_sandbox_ndr", create)


def _received(s, shipment_id):
    return [json.loads(e.detail_json) for e in
            s.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == shipment_id, TimelineEvent.type == "ndr_received")).all()]


def test_create_takes_over_the_row_its_own_webhook_stored_first(monkeypatch, mock_tms):
    *_, api = _setup(monkeypatch, mock_tms, webhook_secret=HOOK)

    def thin(ndr):  # a webhook body may carry less than the feed item
        ndr["customer"].pop("preferred_language", None)
        return ndr

    _hook_on_create(monkeypatch, api, change=thin)
    r = _create(api, reason="ADDRESS_ISSUE", language="hinglish")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["messages"] and all(m["delivered"] is True for m in body["messages"])
    with session_scope() as s:
        sh = s.exec(select(Shipment).where(Shipment.awb == body["awb"])).one()
        assert sh.preferred_language == "hinglish"  # refreshed from the feed item
        received = _received(s, sh.id)
        assert len(received) == 1 and received[0]["source"] == "demo" and received[0]["via"] == "webhook"
        assert demo_mod.is_demo_conversation(s, s.get(Conversation, body["conversation_id"]))
    r = api.post(f"/api/demo/conversations/{body['conversation_id']}/messages", json={"text": "kal"}, headers=POST_H)
    assert r.status_code == 200, r.text


def test_create_survives_a_webhook_that_wins_the_insert(monkeypatch, mock_tms):
    """The webhook commits between the route's lookup and its insert: one retry, one shipment."""
    from sqlalchemy.exc import IntegrityError

    *_, key, api = _setup(monkeypatch, mock_tms, webhook_secret=HOOK)
    real, calls = demo_mod.upsert_ndr, []

    def racing(s, tenant, ndr, source):
        calls.append(source)
        if len(calls) == 1:
            s.rollback()
            assert api.post(f"/api/webhooks/tms/{HOOK}/ndr", json=ndr).json()["new"] is True
            raise IntegrityError("insert", {}, Exception("unique"))
        return real(s, tenant, ndr, source=source)

    monkeypatch.setattr(demo_mod, "upsert_ndr", racing)
    r = _create(api)
    assert r.status_code == 201, r.text
    with session_scope() as s:
        sh = s.exec(select(Shipment).where(Shipment.awb == r.json()["awb"])).one()
        assert len(s.exec(select(Conversation).where(Conversation.shipment_id == sh.id)).all()) == 1


def test_create_refuses_a_webhook_row_that_already_has_a_conversation(monkeypatch, mock_tms):
    *_, api = _setup(monkeypatch, mock_tms, webhook_secret=HOOK)
    seen = []

    def talk(awb):
        seen.append(awb)
        with session_scope() as s:
            sh = s.exec(select(Shipment).where(Shipment.awb == awb)).one()
            ECHO_ORCHESTRATOR.start_conversation(s, sh, channel="eval", tms_shipment=None)

    _hook_on_create(monkeypatch, api, after=talk)
    r = _create(api)
    assert r.status_code == 503 and r.json() == {"detail": "tms_unavailable"}
    with session_scope() as s:
        sh = s.exec(select(Shipment).where(Shipment.awb == seen[0])).one()
        assert [d["source"] for d in _received(s, sh.id)] == ["webhook"]


def test_create_waits_for_the_shipment_lock_and_starts_nothing_when_busy(monkeypatch, mock_tms):
    """Auto-start greets under this lock; the demo must not greet the same shipment beside it."""
    from contextlib import contextmanager

    from app.locks import LockBusy

    *_, key, api = _setup(monkeypatch, mock_tms)
    held = []

    @contextmanager
    def busy(tenant, awb, timeout=None):
        held.append((tenant, awb))
        raise LockBusy()
        yield

    monkeypatch.setattr(demo_mod, "shipment_lock", busy)
    r = _create(api)
    assert r.status_code == 503 and r.json() == {"detail": "tms_unavailable"}
    assert held[0][0] == key_fingerprint(key)
    with session_scope() as s:
        assert s.exec(select(Shipment).where(Shipment.awb == held[0][1])).first() is None


def test_create_tms_failure_is_503_and_stores_nothing(monkeypatch, mock_tms):
    from app.tms.client import TmsError

    *_, api = _setup(monkeypatch, mock_tms)

    def boom(self, *a):
        raise TmsError("down", status=500, retryable=True, attempts=3)

    monkeypatch.setattr(TmsClient, "create_sandbox_ndr", boom)
    with session_scope() as s:
        before = len(s.exec(select(Conversation)).all())
    r = _create(api)
    assert r.status_code == 503 and r.json() == {"detail": "tms_unavailable"}
    with session_scope() as s:
        assert len(s.exec(select(Conversation)).all()) == before


def test_play_rejects_empty_text(monkeypatch, mock_tms):
    *_, api = _setup(monkeypatch, mock_tms)
    cid = _create(api).json()["conversation_id"]
    for body in ({"text": "  "}, {"text": 5}, {}):
        assert api.post(f"/api/demo/conversations/{cid}/messages", json=body, headers=POST_H).status_code == 422
    assert api.post("/api/demo/conversations/not-a-uuid/messages", json={"text": "x"}, headers=POST_H).status_code == 404


# ------------------------------------------------------------------ isolation (R-06 AC, C8): eval key == TMS_API_KEY

def _poller_web_conversation(key: str, http) -> str:
    awb = new_sandbox_awb(http, key)
    client = client_mod.get_client(key)
    with session_scope() as s:
        sh, _ = upsert_ndr(s, key_fingerprint(key), client.get_ndr(awb), source="poll")
        cid, _ = ECHO_ORCHESTRATOR.start_conversation(s, sh, channel="web")
    return cid


def test_chaos_never_affects_eval_tenants(monkeypatch, mock_tms):
    """B-11 AC1 / R-06: one tenant and one shared client for the eval key and TMS_API_KEY. Chaos at
    1.0: the eval conversation books once with no injected loss; the demo write recovers (verified
    or a replayed same-key retry) with one booking; non-demo conversations are 404 on the demo
    routes; ops send on the poller's web conversation is not delivered; the demo budget's 429
    never blocks the eval hook."""
    srv, http, key, api = _setup(monkeypatch, mock_tms, orchestrator=write_orchestrator(), demo_budget_per_min=6)
    day = next_valid_day(1)
    chaos.set_lost_response_rate(1.0)

    # eval conversation on the same key
    eval_awb = new_sandbox_awb(http, key)
    r = api.post("/api/eval/conversations", json={"awb": eval_awb, "tms_api_key": key})
    assert r.status_code == 200
    eval_cid = r.json()["conversation_id"]
    r = api.post(f"/api/eval/conversations/{eval_cid}/messages", json={"text": f"book {day} morning"})
    assert r.status_code == 200 and r.json()["messages"][0]["text"].startswith("result=succeeded")

    # demo conversation: create (2) + one write turn (4) = the whole budget of 6
    demo_cid = _create(api).json()["conversation_id"]
    r = api.post(f"/api/demo/conversations/{demo_cid}/messages", json={"text": f"book {day} evening"}, headers=POST_H)
    assert r.status_code == 200  # (write_orchestrator stores no Message rows: the ops are checked below)

    with session_scope() as s:
        eval_op = s.exec(select(WritebackOp).where(WritebackOp.conversation_id == eval_cid)).one()
        demo_op = s.exec(select(WritebackOp).where(WritebackOp.conversation_id == demo_cid)).one()
        assert eval_op.status == "succeeded"
        assert demo_op.status in ("succeeded", "verified")

        def ok_detail(op):
            ev = s.exec(select(TimelineEvent).where(TimelineEvent.type.in_(("writeback_succeeded", "writeback_verified")))
                        .where(TimelineEvent.conversation_id == op.conversation_id)).one()
            return json.loads(ev.detail_json)

        assert "chaos_lost_response" not in ok_detail(eval_op)
        assert ok_detail(demo_op).get("chaos_lost_response") is True
        assert s.get(Conversation, eval_cid).tms_api_key == key and s.get(Conversation, demo_cid).tms_api_key is None
    stats = http.get("/v1/_debug/stats", params={"api_key": key}).json()
    assert stats["writes"]["reattempt"] == 2 and stats["double_booked_awbs"] == []

    # demo routes: 404 for the eval conversation and for a web conversation the poller started
    web_cid = _poller_web_conversation(key, http)
    for cid in (eval_cid, web_cid):
        assert api.post(f"/api/demo/conversations/{cid}/messages", json={"text": "hi"}, headers=POST_H).json() == {"detail": "conversation_not_found"}
        assert api.get(f"/api/demo/conversations/{cid}/slot-options", headers=AUTH).status_code == 404
        assert api.post(f"/api/demo/conversations/{cid}/remind", json={}, headers=POST_H).status_code == 404

    # ops send on the poller's web conversation: stored, not delivered
    assert api.post(f"/api/console/conversations/{web_cid}/takeover", json={}, headers=POST_H).status_code == 200
    r = api.post(f"/api/console/conversations/{web_cid}/messages", json={"text": "Our team is looking at it."}, headers=POST_H)
    assert r.status_code == 201 and r.json()["delivered"] is False

    # the demo budget is used up, the eval hook is not affected
    r = api.post(f"/api/demo/conversations/{demo_cid}/messages", json={"text": "hello"}, headers=POST_H)
    assert r.status_code == 429
    r2 = api.post("/api/eval/conversations", json={"awb": new_sandbox_awb(http, key), "tms_api_key": key})
    assert r2.status_code == 200


def test_chaos_never_reaches_an_eval_conversation_resuming_a_demo_op(monkeypatch, mock_tms):
    """R-07 F3: an eval conversation on a demo-created AWB re-uses the demo's failed op (same
    Idempotency-Key). Chaos follows the conversation that executes the write, so it stays off."""
    from app.agent import orchestrator
    from app.tms.client import TmsError

    *_, key, api = _setup(monkeypatch, mock_tms, orchestrator=orchestrator)
    created = _create(api, reason="ADDRESS_ISSUE", language="en").json()
    demo_cid, address = created["conversation_id"], "Flat 12, Shanti Apartments, MG Road, near City Mall, 400013"
    play = f"/api/demo/conversations/{demo_cid}/messages"
    assert api.post(play, json={"text": address}, headers=POST_H).status_code == 200

    def down(self, *a, **k):
        raise TmsError("server error", status=500, retryable=True, uncertain=True)

    with monkeypatch.context() as m:  # the demo's write and its read-back both fail
        m.setattr(TmsClient, "write", down)
        m.setattr(TmsClient, "get_shipment", down)
        assert api.post(play, json={"text": "yes"}, headers=POST_H).status_code == 200

    chaos.set_lost_response_rate(1.0)
    eval_cid = api.post("/api/eval/conversations", json={"awb": created["awb"], "tms_api_key": key}).json()["conversation_id"]
    for text in (address, "yes"):
        assert api.post(f"/api/eval/conversations/{eval_cid}/messages", json={"text": text}).status_code == 200
    with session_scope() as s:
        op = s.exec(select(WritebackOp).join(Shipment).where(Shipment.awb == created["awb"])).one()
        assert op.conversation_id == demo_cid and op.status in ("succeeded", "verified")  # shared op, landed
        details = [json.loads(e.detail_json) for e in
                   s.exec(select(TimelineEvent).where(TimelineEvent.conversation_id == eval_cid)).all()]
    assert not any("chaos_lost_response" in d for d in details)


def test_chaos_is_off_when_the_retry_job_resumes_a_demo_op(monkeypatch, mock_tms):
    """R-08 L3: a resumed op may have been re-run by an eval conversation, so chaos never touches it."""
    from app.agent import orchestrator
    from app.tms.client import TmsError
    from app.writeback import outbox

    *_, key, api = _setup(monkeypatch, mock_tms, orchestrator=orchestrator)
    created = _create(api, reason="ADDRESS_ISSUE", language="en").json()
    play = f"/api/demo/conversations/{created['conversation_id']}/messages"
    address = "Flat 12, Shanti Apartments, MG Road, near City Mall, 400013"
    assert api.post(play, json={"text": address}, headers=POST_H).status_code == 200

    def down(self, *a, **k):
        raise TmsError("server error", status=500, retryable=True, uncertain=True)

    with monkeypatch.context() as m:
        m.setattr(TmsClient, "write", down)
        m.setattr(TmsClient, "get_shipment", down)
        assert api.post(play, json={"text": "yes"}, headers=POST_H).status_code == 200

    drops = []
    monkeypatch.setattr(chaos, "drop", lambda: drops.append(1) or True)
    chaos.set_lost_response_rate(1.0)
    with session_scope() as s:
        op = s.exec(select(WritebackOp).join(Shipment).where(Shipment.awb == created["awb"])).one()
        assert op.status not in ("succeeded", "verified")
        assert outbox.resume(s, client_mod.get_client(key), op).status in ("succeeded", "verified")
    assert drops == []


def test_default_budget_fits_a_full_address_conversation(monkeypatch, mock_tms):
    """R-07 F2: create + 4 customer turns inside one minute, and within the 25/min cap of D1(c)."""
    default = Settings.model_fields["demo_budget_per_min"].default
    assert 2 + 4 * 4 <= default <= 25
    *_, api = _setup(monkeypatch, mock_tms, demo_budget_per_min=default)
    cid = _create(api).json()["conversation_id"]
    for i in range(4):
        r = api.post(f"/api/demo/conversations/{cid}/messages", json={"text": f"turn {i}"}, headers=POST_H)
        assert r.status_code == 200, i


def test_chaos_resend_under_same_key_is_a_replay_with_one_booking(monkeypatch, mock_tms):
    """When the interim read-back cannot see the write, the outbox re-sends under the same key and
    the TMS replays it: `succeeded`, `replayed`, one booking."""
    srv, http, key, api = _setup(monkeypatch, mock_tms, orchestrator=write_orchestrator())
    cid = _create(api).json()["conversation_id"]
    chaos.set_lost_response_rate(1.0)
    monkeypatch.setattr(srv, "FAIL_READBACK", True)  # every read after the write fails
    r = api.post(f"/api/demo/conversations/{cid}/messages", json={"text": f"book {next_valid_day(2)} morning"}, headers=POST_H)
    assert r.status_code == 200
    with session_scope() as s:
        op = s.exec(select(WritebackOp).where(WritebackOp.conversation_id == cid)).one()
        assert op.status == "succeeded" and op.attempts == 2
        ev = s.exec(select(TimelineEvent).where(TimelineEvent.conversation_id == cid, TimelineEvent.type == "writeback_succeeded")).one()
        d = json.loads(ev.detail_json)
        assert d["replayed"] is True and d["chaos_lost_response"] is True
    stats = http.get("/v1/_debug/stats", params={"api_key": key}).json()
    assert stats["writes"]["reattempt"] == 1 and stats["double_booked_awbs"] == []


def test_chaos_off_leaves_demo_writes_alone(monkeypatch, mock_tms):
    srv, http, key, api = _setup(monkeypatch, mock_tms, orchestrator=write_orchestrator())
    cid = _create(api).json()["conversation_id"]
    api.post(f"/api/demo/conversations/{cid}/messages", json={"text": f"book {next_valid_day(1)} morning"}, headers=POST_H)
    with session_scope() as s:
        ev = s.exec(select(TimelineEvent).where(TimelineEvent.conversation_id == cid, TimelineEvent.type == "writeback_succeeded")).one()
        assert "chaos_lost_response" not in json.loads(ev.detail_json)


def test_chaos_endpoints(monkeypatch, mock_tms):
    *_, api = _setup(monkeypatch, mock_tms)
    assert api.get("/api/demo/chaos", headers=AUTH).json() == {"lost_response_rate": 0.0, "scope": "demo_conversations"}
    assert api.post("/api/demo/chaos", json={"lost_response_rate": 0.25}, headers=POST_H).json() == {"lost_response_rate": 0.25, "scope": "demo_conversations"}
    for bad in (1.5, -0.1, "0.5", True, None):
        r = api.post("/api/demo/chaos", json={"lost_response_rate": bad}, headers=POST_H)
        assert r.status_code == 422 and r.json() == {"detail": "invalid_request"}, bad
    assert chaos.lost_response_rate() == 0.25
    assert api.get("/api/demo/config", headers=AUTH).json()["chaos"] == {"lost_response_rate": 0.25}


# ------------------------------------------------------------------ C8.6 remind

def _with_remind(remind_now):
    return SimpleNamespace(start_conversation=ECHO_ORCHESTRATOR.start_conversation,
                           handle_customer_message=ECHO_ORCHESTRATOR.handle_customer_message,
                           tick=ECHO_ORCHESTRATOR.tick, remind_now=remind_now)


def _stub_remind(calls):
    def remind_now(session, conv, now, *, ignore_quiet_hours):
        calls.append(ignore_quiet_hours)
        if conv.reminder_sent_at is not None:
            return False
        msg = Message(conversation_id=conv.id, role="agent", text="Reminder: pick a day for delivery.", language="en", created_at=now)
        session.add(msg)
        session.flush()
        conv.reminder_sent_at = now
        session.add(conv)
        session.add(TimelineEvent(shipment_id=conv.shipment_id, conversation_id=conv.id, type="reminder",
                                  detail_json=json.dumps({"message_id": msg.id})))
        return True

    return remind_now


def test_remind_501_until_the_orchestrator_has_remind_now(monkeypatch, mock_tms):
    *_, api = _setup(monkeypatch, mock_tms)  # ECHO_ORCHESTRATOR: no remind_now
    cid = _create(api).json()["conversation_id"]
    r = api.post(f"/api/demo/conversations/{cid}/remind", json={}, headers=POST_H)
    assert r.status_code == 501 and r.json() == {"detail": "not_available"}
    with session_scope() as s:
        assert s.get(Conversation, cid).reminder_sent_at is None


def test_remind_runs_the_hook_once_then_409(monkeypatch, mock_tms):
    calls = []
    *_, api = _setup(monkeypatch, mock_tms, orchestrator=_with_remind(_stub_remind(calls)))
    cid = _create(api).json()["conversation_id"]
    r = api.post(f"/api/demo/conversations/{cid}/remind", json={}, headers=POST_H)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"messages", "reminder_sent_at"} and body["reminder_sent_at"].endswith("Z")
    assert [m["text"] for m in body["messages"]] == ["Reminder: pick a day for delivery."]
    assert body["messages"][0]["delivered"] is True and calls == [True]
    with session_scope() as s:
        assert s.get(Conversation, cid).reminder_sent_at is not None
        assert s.exec(select(TimelineEvent).where(TimelineEvent.conversation_id == cid, TimelineEvent.type == "reminder")).one()
    r = api.post(f"/api/demo/conversations/{cid}/remind", json={}, headers=POST_H)
    assert r.status_code == 409 and r.json() == {"detail": "reminder_already_sent"}
    assert calls == [True]  # never called a second time


def test_remind_declined_is_409_and_rolls_back(monkeypatch, mock_tms):
    def declines(session, conv, now, *, ignore_quiet_hours):
        session.add(Message(conversation_id=conv.id, role="agent", text="should not persist", language="en"))
        session.flush()
        return False

    *_, api = _setup(monkeypatch, mock_tms, orchestrator=_with_remind(declines))
    cid = _create(api).json()["conversation_id"]
    r = api.post(f"/api/demo/conversations/{cid}/remind", json={}, headers=POST_H)
    assert r.status_code == 409 and r.json() == {"detail": "reminder_not_sent"}
    with session_scope() as s:
        assert "should not persist" not in [m.text for m in s.exec(select(Message).where(Message.conversation_id == cid)).all()]


def test_remind_body_must_be_an_object(monkeypatch, mock_tms):
    *_, api = _setup(monkeypatch, mock_tms, orchestrator=_with_remind(_stub_remind([])))
    cid = _create(api).json()["conversation_id"]
    r = api.post(f"/api/demo/conversations/{cid}/remind", content=b"[]", headers={**POST_H, "Content-Type": "application/json"})
    assert r.status_code == 422


def test_remind_with_the_real_orchestrator_if_available(monkeypatch, mock_tms):
    """With the real orchestrator: 200 and one `reminder` event once C-09's remind_now exists,
    501 before. Either way a second call never sends a second reminder."""
    from app.agent import orchestrator as real

    *_, api = _setup(monkeypatch, mock_tms, orchestrator=real)
    cid = _create(api, language="en").json()["conversation_id"]
    r = api.post(f"/api/demo/conversations/{cid}/remind", json={}, headers=POST_H)
    if not callable(getattr(real, "remind_now", None)):
        assert r.status_code == 501
        return
    assert r.status_code == 200, r.text
    assert api.post(f"/api/demo/conversations/{cid}/remind", json={}, headers=POST_H).status_code == 409
    with session_scope() as s:
        assert len(s.exec(select(TimelineEvent).where(TimelineEvent.conversation_id == cid, TimelineEvent.type == "reminder")).all()) == 1


# ------------------------------------------------------------------ jobs and /health

def _settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


@pytest.mark.parametrize("kw,expected", [({}, False), ({"enable_demo": True}, False), ({"tms_api_key": "k"}, False),
                                         ({"enable_demo": True, "tms_api_key": "k"}, True)])
def test_demo_only_deploy_runs_the_retry_job_and_tick(kw, expected):
    from apscheduler.schedulers.background import BackgroundScheduler

    cfg = _settings(**kw)
    assert demo_active(cfg) is expected and retry_active(cfg) is expected and tick_active(cfg) is expected
    sched = BackgroundScheduler()
    register_jobs(sched, cfg)
    assert {j.id for j in sched.get_jobs()} == ({"retry", "tick"} if expected else set())


def test_health_reports_demo_frontend_and_effective_llm(monkeypatch, tmp_path):
    from app.llm import extract

    c = TestClient(create_app(_settings(enable_demo=True, tms_api_key="k", llm_provider="gemini")))
    monkeypatch.setattr(extract, "enabled", lambda: False)
    b = c.get("/health").json()
    assert b["demo"] is True and b["frontend"] is False and b["llm"] == "none"
    monkeypatch.setattr(extract, "enabled", lambda: True)
    assert c.get("/health").json()["llm"] == "gemini"


def test_llm_effective_state_needs_a_key(monkeypatch):
    from app.llm import extract
    from app.main import llm_state

    scale_settings(monkeypatch, llm_provider="gemini", gemini_api_key="")
    assert extract.enabled() is False and llm_state() == "none"
    scale_settings(monkeypatch, gemini_api_key="x")
    assert llm_state() == "gemini"


def test_llm_settings_defaults():
    cfg = _settings()
    assert cfg.llm_model == "gemini-3.5-flash-lite" and cfg.llm_timeout_s == 4.5


# ------------------------------------------------------------------ static frontend (C3.11)

@pytest.fixture
def export_dir(tmp_path):
    out = tmp_path / "out"
    for rel, text in {"index.html": "<html>home</html>", "console/index.html": "<html>console</html>",
                      "chat/index.html": "<html>chat</html>", "404.html": "<html>missing</html>",
                      "_next/static/chunks/app.js": "console.log(1)"}.items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return out


def _static_client(export_dir, **kw):
    cfg = _settings(console_user=USER, console_password=PASSWORD, frontend_dir=str(export_dir), **kw)
    return TestClient(create_app(cfg))


@pytest.mark.parametrize("path", ["/", "/index.html", "/console/", "/console/?c=0b7e9d4c-2a1f-4c3e-9d8b-7a6f5e4d3c2b", "/chat/",
                                  "/_next/static/chunks/app.js", "/nope/"])
def test_static_pages_need_credentials(export_dir, path):
    r = _static_client(export_dir).get(path)
    assert r.status_code == 401 and r.json() == {"detail": "unauthorized"}


def test_static_pages_served_with_credentials_trailing_slash_layout(export_dir):
    c = _static_client(export_dir)
    assert c.get("/health").json()["frontend"] is True
    r = c.get("/", headers=AUTH)
    assert r.status_code == 200 and "home" in r.text
    assert r.headers["permissions-policy"].startswith("microphone=(self)")
    assert "console" in c.get("/console/", headers=AUTH).text
    assert "console" in c.get("/console/?c=0b7e9d4c-2a1f-4c3e-9d8b-7a6f5e4d3c2b", headers=AUTH).text
    assert "chat" in c.get("/chat/?c=x", headers=AUTH).text
    r = c.get("/console", headers=AUTH, follow_redirects=False)
    assert r.status_code in (301, 307, 308) and r.headers["location"].endswith("/console/")
    assert c.get("/_next/static/chunks/app.js", headers=AUTH).text == "console.log(1)"
    r = c.get("/missing-page/", headers=AUTH)
    assert r.status_code == 404 and "missing" in r.text


def test_pages_are_revalidated_and_hashed_assets_are_cached(export_dir):
    """A page cached without revalidation would outlive a redeploy and ask for chunks that are gone."""
    c = _static_client(export_dir)
    for path in ("/", "/console/", "/missing-page/"):
        assert c.get(path, headers=AUTH).headers["cache-control"] == "no-cache", path
    asset = c.get("/_next/static/chunks/app.js", headers=AUTH).headers["cache-control"]
    assert asset == "private, max-age=31536000, immutable"
    etag = c.get("/console/", headers=AUTH).headers["etag"]
    r = c.get("/console/", headers={**AUTH, "If-None-Match": etag})
    assert r.status_code == 304 and r.headers["cache-control"] == "no-cache"
    r = c.get("/_next/static/chunks/gone.js", headers=AUTH)
    assert r.status_code == 404 and r.headers["cache-control"] == "no-cache"


def test_api_and_health_take_precedence_over_the_export(export_dir):
    c = _static_client(export_dir, enable_demo=True, tms_api_key="k")
    assert c.get("/health").json()["ok"] is True
    for path in ("/api/console/nope", "/api/nope", "/api/demo/nope"):
        r = c.get(path, headers=AUTH)
        assert r.status_code == 404 and r.json() == {"detail": "Not Found"}, path
    assert c.get("/api/console/me", headers=AUTH).json() == {"user": USER}
    assert c.get("/api/demo/chaos", headers=AUTH).status_code == 200


def test_frontend_dir_without_index_is_not_mounted(tmp_path):
    c = TestClient(create_app(_settings(console_user=USER, console_password=PASSWORD, frontend_dir=str(tmp_path))))
    assert c.get("/health").json()["frontend"] is False
    assert c.get("/", headers=AUTH).status_code == 404
