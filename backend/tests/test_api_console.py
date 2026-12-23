"""B-10: console API (CONTRACTS C6) and live updates (C7).

Auth is B-08's real middleware (`ConsoleAuthMiddleware`): the app is built with console
credentials and every client sends them. An extra innermost test middleware then swaps the
authenticated user for the header `X-Test-User` (default: keep "ops"; "-" = drop the user), so
the routes' own 401 and multi-user cases (takeover by someone else) stay testable.
"""
from __future__ import annotations

import base64
import json
import queue
import re
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app.api import console
from app.api.views import mask_initials, mask_phone, mask_pincode
from app.config import get_settings
from app.db import session_scope
from app.locks import conversation_lock
from app.main import create_app
from app.models import LLMCall, Message, OptOut, Shipment, TimelineEvent, WritebackOp, Conversation, utcnow
from app.timeline import add_event
from tests.conftest import scale_settings

PHONE = "9876543210"
LINE1 = "12, Lake View Road, Indiranagar"
PIN = "560038"
NAME = "Deepa Chandra"
EVAL_KEY = "sk_eval_SECRET_" + "x" * 20
CSRF = {"X-Console": "1", "Content-Type": "application/json"}
ITEM_KEYS = {
    "id", "awb", "brand", "reason_code", "channel", "tenant", "state", "outcome", "language", "agent_paused",
    "taken_over_by", "needs_human", "opted_out", "customer_initials", "cod_amount", "cod_and_rto_cost_at_risk_inr",
    "last_message", "writeback", "created_at", "first_contact_at", "last_customer_at", "resolved_at",
    "last_activity_at", "sla",
}
DETAIL_KEYS = ITEM_KEYS | {"outcome_detail", "reminder_sent_at", "shipment", "ops", "other_conversations", "cursor"}
SLA_KEYS = {"first_contact", "first_contact_due_at", "resolve", "resolve_due_at", "breached"}
MESSAGE_KEYS = {"id", "role", "text", "language", "created_at", "author", "delivered"}
TIMELINE_KEYS = {"id", "type", "category", "conversation_id", "created_at", "detail"}
OP_KEYS = {"id", "action", "payload", "status", "not_sent", "attempts", "executions", "idempotency_key",
           "next_retry_at", "last_error", "created_at", "updated_at"}
CONTROL_KEYS = {"id", "state", "agent_paused", "taken_over_by", "needs_human"}
REAL_HOOK = console._hand_back_hook
ISO_Z = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


CONSOLE_PASSWORD = "console-test-password"
AUTH = {"Authorization": "Basic " + base64.b64encode(f"ops:{CONSOLE_PASSWORD}".encode()).decode()}


class SwapUser:
    """Innermost, after the real auth middleware: swaps request.state.console_user for X-Test-User."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            user = dict(scope["headers"]).get(b"x-test-user")
            state = scope.setdefault("state", {})
            if user == b"-":
                state.pop("console_user", None)
            elif user and "console_user" in state:
                state["console_user"] = user.decode()
        await self.app(scope, receive, send)


def make_app(gzip: bool = False):
    from starlette.middleware import Middleware

    from app.api.auth import ConsoleAuthMiddleware

    app = create_app(get_settings())  # the shared settings: tests patch them after the app is built
    # Only the auth middleware gets a copy with credentials, so nothing leaks into other tests.
    for i, m in enumerate(app.user_middleware):
        if m.cls is ConsoleAuthMiddleware:
            creds = m.kwargs["settings"].model_copy(update={"console_user": "ops", "console_password": CONSOLE_PASSWORD})
            app.user_middleware[i] = Middleware(ConsoleAuthMiddleware, **{**m.kwargs, "settings": creds})
    if gzip:
        from starlette.middleware.gzip import GZipMiddleware

        app.add_middleware(GZipMiddleware, minimum_size=1)
    app.user_middleware.append(Middleware(SwapUser))  # innermost: runs after ConsoleAuthMiddleware
    return app


@pytest.fixture
def api(monkeypatch):
    scale_settings(monkeypatch, console_lock_wait_s=0.3)
    monkeypatch.setattr(console, "_hand_back_hook", lambda: None)
    return TestClient(make_app(), headers=AUTH)


# ------------------------------------------------------------------ seeding

def tenant() -> str:
    return uuid.uuid4().hex[:12]


def seed(*, ten=None, channel="web", state="OPENED", outcome=None, reason="CUSTOMER_NOT_REACHABLE", brand="UrbanKurta",
         language="en", cod=1499.0, attempted_at=None, created_at=None, first_contact_at=None, last_customer_at=None,
         resolved_at=None, paused=False, by=None, source="poll", awb=None, ship_created_at=None, key=None,
         remark=f"Phone {PHONE} switched off at {LINE1}") -> tuple[str, int]:
    now = utcnow()
    with session_scope() as s:
        sh = Shipment(tenant=ten or tenant(), awb=awb or f"DLV{uuid.uuid4().hex[:10].upper()}",
                      ndr_id=f"NDR-{uuid.uuid4().hex[:6]}", brand=brand, reason_code=reason, courier_remark=remark,
                      attempted_at=attempted_at or now - timedelta(minutes=10), cod_amount=cod, customer_name=NAME,
                      customer_phone=PHONE, preferred_language="hi", address_line1=LINE1, address_city="Bengaluru",
                      address_pincode=PIN, items_json=json.dumps([{"sku": "UK-1", "name": "Cotton kurta", "qty": 1}]),
                      created_at=ship_created_at or now - timedelta(minutes=9))
        s.add(sh)
        s.flush()
        add_event(s, sh.id, "ndr_received", {"ndr_id": sh.ndr_id, "reason_code": reason, "courier_remark": remark,
                                             "attempt_no": 1, "source": source})
        cid = str(uuid.uuid4())
        s.add(Conversation(id=cid, shipment_id=sh.id, awb=sh.awb, brand=brand, reason_code=reason, channel=channel,
                           state=state, outcome=outcome, language=language, agent_paused=paused, taken_over_by=by,
                           tms_api_key=key or (EVAL_KEY if channel == "eval" else None),
                           created_at=created_at or now - timedelta(minutes=8),
                           first_contact_at=first_contact_at, last_customer_at=last_customer_at,
                           resolved_at=resolved_at, context_json=json.dumps({"secret_ctx": "do-not-return"})))
        return cid, sh.id


def add_msg(cid, role, text, *, at=None, mid=None) -> int:
    with session_scope() as s:
        m = Message(id=mid, conversation_id=cid, role=role, text=text, created_at=at or utcnow())
        s.add(m)
        s.flush()
        return m.id


def add_op(cid, sid, *, action="reattempt", payload=None, status="pending", last_error=None, ndr_id=None) -> int:
    with session_scope() as s:
        sh = s.get(Shipment, sid)
        op = WritebackOp(shipment_id=sid, ndr_id=ndr_id or sh.ndr_id, conversation_id=cid, action=action,
                         payload_json=json.dumps(payload or {"date": "2026-12-24", "slot": "morning"}),
                         idempotency_key=f"ndr-{uuid.uuid4().hex}{uuid.uuid4().hex}", status=status, attempts=1,
                         executions=1, last_error=last_error, response_json=json.dumps({"secret_resp": PHONE}))
        s.add(op)
        s.flush()
        return op.id


def conv_row(cid) -> Conversation:
    with session_scope() as s:
        return s.get(Conversation, cid)


def events_of(cid, type_=None):
    with session_scope() as s:
        q = select(TimelineEvent).where(TimelineEvent.conversation_id == cid)
        if type_:
            q = q.where(TimelineEvent.type == type_)
        return s.exec(q.order_by(TimelineEvent.id)).all()


def messages_of(cid):
    with session_scope() as s:
        return s.exec(select(Message).where(Message.conversation_id == cid).order_by(Message.id)).all()


def inbox(api, **params):
    return api.get("/api/console/conversations", params=params)


def post(api, path, body=None, headers=None, user=None):
    h = dict(CSRF)
    if headers is not None:
        h = headers
    if user:
        h["X-Test-User"] = user
    return api.post(path, content=json.dumps({} if body is None else body), headers=h)


# ------------------------------------------------------------------ auth stub (C6.0)

def test_every_route_needs_the_console_user(api):
    cid, _ = seed()
    gets = ["/api/console/conversations", f"/api/console/conversations/{cid}",
            f"/api/console/conversations/{cid}/messages", f"/api/console/conversations/{cid}/timeline",
            "/api/console/metrics", "/api/console/stream", "/api/console/changes?after=m0-e0",
            "/api/console/tms-health"]
    for path in gets:
        r = api.get(path, headers={"X-Test-User": "-"})
        assert r.status_code == 401, path
        assert r.json() == {"detail": "unauthorized"}
        assert r.headers["www-authenticate"].startswith('Basic realm="dellivery-console"')
    for path in ("messages", "takeover", "hand-back"):
        r = post(api, f"/api/console/conversations/{cid}/{path}", {"text": "hi"}, headers={**CSRF, "X-Test-User": "-"})
        assert r.status_code == 401, path
    assert conv_row(cid).agent_paused is False


def test_every_console_route_depends_on_console_user():
    """Structural check for B-08: every route under /api/console reads the user."""
    from app.api.auth import console_user

    app = create_app(get_settings())
    found = 0
    for route in app.routes:
        if getattr(route, "path", "").startswith("/api/console"):
            found += 1
            calls = set()
            stack = list(route.dependant.dependencies)
            while stack:
                d = stack.pop()
                calls.add(d.call)
                stack.extend(d.dependencies)
            assert console_user in calls, route.path
    assert found == 12


# ------------------------------------------------------------------ C6.9 TMS health (B-13)

HEALTH_KEYS = {"tenant", "role", "requests", "retries", "rate_limited", "server_errors", "network_errors", "replays",
               "budget_skips", "pincode_cache_hits", "last_error_at", "last_error_status", "limiter"}
OUR_KEY = "sk_ours_SECRET_" + "y" * 20
AWB = "DLVHEALTH01"
SHIP = {"awb": AWB, "status": "NDR", "timeline": [], "next_attempt": None}


@pytest.fixture
def tms(monkeypatch):
    """Cached clients answered by a script: tms(key, *steps) queues responses or exceptions."""
    from app.tms import client as client_mod

    steps: dict[str, list] = {}

    def build(key):
        def handler(request):
            step = steps[key].pop(0)
            if isinstance(step, Exception):
                raise step
            return step

        return client_mod.TmsClient(key, http=httpx.Client(base_url="http://t", transport=httpx.MockTransport(handler)),
                                    limiter=client_mod.RateLimiter(28), sleep=lambda s: None)

    monkeypatch.setattr(client_mod, "RATE_LIMIT_PAUSE_MAX_S", 0.0)
    scale_settings(monkeypatch, tms_api_key=OUR_KEY)
    client_mod.set_client_builder(build)

    def queue_steps(key, *new):
        steps.setdefault(key, []).extend(new)
        return client_mod.get_client(key)

    yield queue_steps
    client_mod.set_client_builder(None)


def health(api) -> dict:
    r = api.get("/api/console/tms-health")
    assert r.status_code == 200, r.text
    return r.json()


def ok():
    return httpx.Response(200, json=SHIP)


def test_tms_health_is_empty_before_any_call(api, tms):
    body = health(api)
    assert set(body) == {"tenants", "since", "generated_at"} and body["tenants"] == []
    assert ISO_Z.match(body["since"]) and ISO_Z.match(body["generated_at"]) and body["since"] <= body["generated_at"]


def test_tms_health_counts_per_tenant(api, tms):
    ours = tms(OUR_KEY, httpx.Response(500), httpx.Response(503), httpx.Response(429, headers={"Retry-After": "1"}),
               httpx.ConnectTimeout("no"), ok(), ok())
    ours.get_shipment(AWB)
    ours.get_shipment(AWB)
    tms(EVAL_KEY, ok()).get_shipment(AWB)
    a, b = health(api)["tenants"]
    assert set(a) == set(b) == HEALTH_KEYS
    assert (a["role"], a["tenant"]) == ("ours", ours.tenant) and b["role"] == "eval"
    assert {k: a[k] for k in ("requests", "retries", "rate_limited", "server_errors", "network_errors")} == {
        "requests": 6, "retries": 4, "rate_limited": 1, "server_errors": 2, "network_errors": 1}
    assert ISO_Z.match(a["last_error_at"]) and a["last_error_status"] is None  # the last one was a network error
    assert a["limiter"] == {"capacity": 28, "free": 22, "paused_until": None, "write_waiters": 0}
    assert b["requests"] == 1 and b["retries"] == b["server_errors"] == 0
    assert b["last_error_at"] is None and b["last_error_status"] is None


@pytest.mark.parametrize("status,recorded", [(404, None), (409, None), (422, None), (500, 500), (429, 429), (408, 408),
                                             (302, 302), (401, 401), (403, 403)])
def test_tms_health_last_error_status(api, tms, status, recorded):
    from app.tms.client import TmsError

    c = tms(OUR_KEY, httpx.Response(status))
    with pytest.raises(TmsError):
        c.get_shipment(AWB, max_retries=0)
    [t] = health(api)["tenants"]
    assert t["last_error_status"] == recorded and (t["last_error_at"] is None) == (recorded is None)


def test_tms_health_keeps_a_rejected_key_and_continues_its_counters(api, tms):
    from app.tms.client import TmsError, get_client

    first = tms(OUR_KEY, httpx.Response(401), ok())
    with pytest.raises(TmsError):
        first.get_shipment(AWB)
    [t] = health(api)["tenants"]
    assert t["requests"] == 1 and t["last_error_status"] == 401 and t["role"] == "ours"
    again = get_client(OUR_KEY)
    assert again is not first  # C2.2: the client was evicted
    again.get_shipment(AWB)
    [t] = health(api)["tenants"]
    assert t["requests"] == 2 and t["last_error_status"] == 401


def test_tms_health_keeps_at_most_20_rejected_keys(api, tms):
    from app.tms.client import TmsError

    for i in range(25):
        with pytest.raises(TmsError):
            tms(f"bad-key-{i}", httpx.Response(401)).get_shipment(AWB)
    assert len(health(api)["tenants"]) == 20


def test_tms_health_paused_limiter(api, tms):
    c = tms(OUR_KEY, ok())
    c.limiter.paused_until = c.limiter.clock() + 30
    [t] = health(api)["tenants"]
    left = datetime.fromisoformat(t["limiter"]["paused_until"]) - utcnow()
    assert timedelta(seconds=25) < left <= timedelta(seconds=30)
    assert t["limiter"]["free"] == 28


def test_tms_health_returns_no_key_awb_or_error_text(api, tms):
    from app.tms.client import TmsError

    c = tms(OUR_KEY, httpx.Response(500, json={"error": {"code": "BOOM", "message": f"{NAME} {PHONE} {OUR_KEY}"}}))
    with pytest.raises(TmsError):
        c.get_shipment(AWB, max_retries=0)
    text = api.get("/api/console/tms-health").text
    for secret in (OUR_KEY, OUR_KEY[:12], AWB, NAME, PHONE, "BOOM", "shipments"):
        assert secret not in text, secret


def test_tms_health_counts_survive_concurrent_calls(api, tms):
    n, per = 8, 40
    c = tms(OUR_KEY, *[ok() for _ in range(n * per)])
    from app.tms.client import RateLimiter

    c.limiter = RateLimiter(10**6)
    threads = [threading.Thread(target=lambda: [c.get_shipment(AWB) for _ in range(per)]) for _ in range(n)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert health(api)["tenants"][0]["requests"] == n * per


def test_tms_health_contract_example_has_the_built_key_set():
    from pathlib import Path

    doc = (Path(__file__).resolve().parents[2] / "docs" / "CONTRACTS.md").read_text(encoding="utf-8")
    section = doc.split("### C6.9 TMS health", 1)[1].split("### C6.10", 1)[0]
    example, empty = (json.loads(m) for m in re.findall(r"```json\n(.*?)```", section, re.S))
    assert set(example) == set(empty) == {"tenants", "since", "generated_at"}
    for t in example["tenants"]:
        assert set(t) == HEALTH_KEYS and set(t["limiter"]) == {"capacity", "free", "paused_until", "write_waiters"}


# ------------------------------------------------------------------ C6.3.1 rupees at risk (B-13)

def test_inbox_risk_matches_the_documented_examples_and_sorts_by_it(api):
    ten = tenant()
    expected = {}
    for cod, outcome, risk in [(2499, None, 2674), (1499, "handoff", 1674), (899, "no_reply", 1074), (0, None, 175),
                               *[(1499, o, 0) for o in ("reattempt", "address_update", "prepaid", "rto", "opt_out", "closed")]]:
        expected[seed(ten=ten, cod=cod, outcome=outcome)[0]] = risk
    for order, sign in (("desc", -1), ("asc", 1)):
        items = inbox(api, tenant=ten, sort="cod_and_rto_cost_at_risk_inr", order=order).json()["items"]
        got = [(i["id"], i["cod_and_rto_cost_at_risk_inr"]) for i in items]
        assert dict(got) == expected
        assert got == sorted(expected.items(), key=lambda kv: (sign * kv[1], kv[0]))  # ties by id ascending


@pytest.mark.parametrize("order", ["asc", "desc"])
def test_inbox_risk_paging_is_stable_with_ties(api, order):
    ten = tenant()
    seeded = {seed(ten=ten, cod=cod)[0] for cod in (500, 500, 500, 500, 500, 900, 900)}
    params = dict(tenant=ten, sort="cod_and_rto_cost_at_risk_inr", order=order)
    whole = [i["id"] for i in inbox(api, **params).json()["items"]]
    paged, page = [], 1
    while page:
        body = inbox(api, **params, per_page=2, page=page).json()
        paged += [i["id"] for i in body["items"]]
        page = body["next_page"]
    assert paged == whole and len(paged) == 7 and set(paged) == seeded


# ------------------------------------------------------------------ inbox (C6.3)

def test_inbox_item_key_set_and_values(api):
    ten = tenant()
    now = utcnow()
    cid, sid = seed(ten=ten, state="HANDOFF", outcome="handoff", first_contact_at=now - timedelta(minutes=7),
                    last_customer_at=now - timedelta(minutes=2))
    add_msg(cid, "agent", f"Namaste {NAME}, call {PHONE}")
    add_op(cid, sid, status="pending")
    add_op(cid, sid, status="failed")
    r = inbox(api, tenant=ten)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"items", "page", "per_page", "total", "next_page", "counts", "cursor"}
    assert body["total"] == 1 and body["next_page"] is None and body["page"] == 1 and body["per_page"] == 50
    assert set(body["counts"]) == {"open", "needs_human", "taken_over", "sla_breached"}
    assert re.fullmatch(r"m\d+-e\d+", body["cursor"])
    item = body["items"][0]
    assert set(item) == ITEM_KEYS
    assert set(item["sla"]) == SLA_KEYS
    assert item["id"] == cid and item["tenant"] == ten and item["needs_human"] is True
    assert item["customer_initials"] == "D. C."
    assert item["cod_amount"] == 1499 and item["cod_and_rto_cost_at_risk_inr"] == 1499 + 175
    assert item["writeback"] == {"latest_action": "reattempt", "latest_status": "failed", "unresolved_ops": 2}
    assert item["last_message"]["role"] == "agent"
    assert PHONE not in item["last_message"]["text"] and "Deepa" not in item["last_message"]["text"]
    for k in ("created_at", "first_contact_at", "last_customer_at", "last_activity_at"):
        assert ISO_Z.match(item[k]), k
    assert item["sla"]["first_contact"] == "met" and item["sla"]["resolve"] == "pending"


def test_inbox_filters_sort_pagination_and_counts(api):
    ten = tenant()
    now = utcnow()
    a, _ = seed(ten=ten, state="HANDOFF", outcome="handoff", awb="ZZA" + uuid.uuid4().hex[:8].upper(),
                first_contact_at=now - timedelta(minutes=5), cod=100)
    b, _ = seed(ten=ten, state="HANDOFF", outcome="handoff", paused=True, by="ops",
                first_contact_at=now - timedelta(minutes=5), cod=900)
    c, _ = seed(ten=ten, state="RESOLVED", outcome="reattempt", first_contact_at=now - timedelta(minutes=5),
                resolved_at=now - timedelta(minutes=1), language="hi", last_customer_at=now)
    d, _ = seed(ten=ten, state="OPENED", attempted_at=now - timedelta(hours=3))  # first contact breached

    def ids(**p):
        r = inbox(api, tenant=ten, **p)
        assert r.status_code == 200, r.text
        return [i["id"] for i in r.json()["items"]]

    assert set(ids()) == {a, b, c, d}
    assert ids(needs_human="true") == [a]
    assert ids(taken_over="true") == [b]
    assert ids(outcome="none") == [d]
    assert set(ids(outcome="handoff,reattempt")) == {a, b, c}
    assert ids(state="RESOLVED") == [c]
    assert ids(language="hi") == [c]
    assert ids(sla_breach="true") == [d]
    assert ids(awb="ZZA") == [a]
    assert ids(sort="last_activity")[0] == c
    risk = ids(sort="cod_and_rto_cost_at_risk_inr", order="desc")
    assert risk[0] == d and risk[-1] == c  # d: 1499 + 175; c is resolved: 0
    assert ids(sort="sla_due", order="asc")[-1] in (c, d)  # nothing pending sorts last
    page1 = inbox(api, tenant=ten, per_page=3, sort="created_at").json()
    page2 = inbox(api, tenant=ten, per_page=3, page=2, sort="created_at").json()
    assert page1["next_page"] == 2 and page2["next_page"] is None
    assert len(page1["items"]) == 3 and len(page2["items"]) == 1
    assert {i["id"] for i in page1["items"] + page2["items"]} == {a, b, c, d}
    counts = inbox(api, tenant=ten, state="RESOLVED").json()["counts"]  # counts ignore other filters
    assert counts == {"open": 3, "needs_human": 1, "taken_over": 1, "sla_breached": 1}


@pytest.mark.parametrize("param,value", [
    ("state", "NOPE"), ("outcome", "x"), ("reason", "OTHER"), ("language", "fr"), ("channel", "sms"),
    ("tenant", "NOT-HEX"), ("needs_human", "yes"), ("sla_breach", "1"), ("awb", "a b"), ("sort", "inr_at_risk"),
    ("order", "up"), ("page", "0"), ("per_page", "101"), ("state", "OPENED,"),
])
def test_inbox_rejects_unknown_filter_values(api, param, value):
    r = inbox(api, **{param: value})
    assert r.status_code == 400
    assert r.json() == {"detail": "invalid_filter", "param": param}


# ------------------------------------------------------------------ detail (C6.4) and masking (AC4)

def test_detail_key_set_masking_and_ops(api):
    now = utcnow()
    cid, sid = seed(state="HANDOFF", outcome="handoff", first_contact_at=now)
    other, _ = seed()  # different shipment: not listed
    add_op(cid, sid, status="pending", last_error="not_sent: TMS 503 for " + PHONE)
    new_line = "45, Brigade Gardens, Church Street"
    add_op(cid, sid, action="address", payload={"line1": new_line, "landmark": "Near Big Temple", "pincode": "560001",
                                                "city": "Bengaluru"}, status="succeeded")
    r = api.get(f"/api/console/conversations/{cid}")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == DETAIL_KEYS
    sh = body["shipment"]
    assert set(sh) == {"awb", "ndr_id", "brand", "reason_code", "courier_remark", "attempt_no", "attempted_at",
                       "payment_mode", "cod_amount", "tms_status", "preferred_language", "customer", "address", "items"}
    assert sh["customer"] == {"initials": "D. C.", "phone": "\u2022" * 6 + "3210"}
    assert sh["address"]["pincode"] == "560***" and sh["address"]["city"] == "Bengaluru"
    assert "Lake View" not in sh["address"]["line1"] and "[" in sh["address"]["line1"]
    assert sh["items"] == [{"sku": "UK-1", "name": "Cotton kurta", "qty": 1}]
    assert PHONE not in sh["courier_remark"]
    ops = body["ops"]
    assert [set(o) for o in ops] == [OP_KEYS, OP_KEYS]
    assert ops[0]["not_sent"] is True and ops[0]["last_error"].startswith("TMS 503")
    assert PHONE not in ops[0]["last_error"]
    addr = ops[1]["payload"]
    assert addr["pincode"] == "560***" and addr["city"] == "Bengaluru"
    assert "Brigade" not in addr["line1"] and "Temple" not in addr["landmark"]
    assert body["other_conversations"] == []
    assert all(o["idempotency_key"].startswith("ndr-") and len(o["idempotency_key"]) > 60 for o in ops)


def test_detail_lists_other_conversations_of_the_shipment(api):
    cid, sid = seed()
    second = str(uuid.uuid4())
    with session_scope() as s:
        c = s.get(Conversation, cid)
        s.add(Conversation(id=second, shipment_id=sid, awb=c.awb, brand=c.brand, reason_code=c.reason_code))
    body = api.get(f"/api/console/conversations/{cid}").json()
    assert [o["id"] for o in body["other_conversations"]] == [second]
    assert set(body["other_conversations"][0]) == {"id", "state", "created_at"}


@pytest.mark.parametrize("bad", ["not-a-uuid", str(uuid.uuid4())])
def test_unknown_conversation_is_404(api, bad):
    for path in ("", "/messages", "/timeline"):
        r = api.get(f"/api/console/conversations/{bad}{path}")
        assert r.status_code == 404 and r.json() == {"detail": "conversation_not_found"}
    for path in ("/messages", "/takeover", "/hand-back"):
        r = post(api, f"/api/console/conversations/{bad}{path}", {"text": "hi"})
        assert r.status_code == 404 and r.json() == {"detail": "conversation_not_found"}


def test_no_pii_key_or_private_json_in_any_console_response(api):
    """AC4: regex over every console response on a seeded DB."""
    ten = tenant()
    cid, sid = seed(ten=ten, channel="eval", state="AWAITING_CONFIRMATION")
    wid, wsid = seed(ten=ten, paused=True, by="ops")
    for c, s_ in ((cid, sid), (wid, wsid)):
        add_msg(c, "customer", f"my number is {PHONE} and I live at {LINE1} {PIN}, I am {NAME}")
        add_msg(c, "agent", f"Confirming {LINE1}, {PIN}?")
        add_op(c, s_, action="address", payload={"line1": LINE1, "pincode": PIN}, status="failed",
               last_error=f"oops {PHONE}")
        with session_scope() as s:
            add_event(s, s_, "confirm_back", {"action": "address", "payload": {"line1": LINE1, "pincode": PIN},
                                              "message_id": 1}, conversation_id=c)
            add_event(s, s_, "writeback_failed", {"action": "address", "payload": {"line1": LINE1, "pincode": PIN},
                                                  "idempotency_key": "ndr-abc", "attempts": 1,
                                                  "error": f"TMS said {PHONE}"}, conversation_id=c)
    assert post(api, f"/api/console/conversations/{wid}/messages", {"text": f"call {PHONE} at {LINE1}"}).status_code == 201
    responses = [
        inbox(api, tenant=ten), api.get(f"/api/console/metrics?tenant={ten}"),
        api.get("/api/console/changes", params={"after": "m0-e0", "limit": 500}),
    ]
    for c in (cid, wid):
        responses += [api.get(f"/api/console/conversations/{c}"), api.get(f"/api/console/conversations/{c}/messages"),
                      api.get(f"/api/console/conversations/{c}/timeline"),
                      api.get("/api/console/changes", params={"after": "m0-e0", "conversation_id": c})]
    for r in responses:
        assert r.status_code == 200, r.text
        text = r.text
        assert not re.search(r"(?<![0-9A-Za-z-])\d{10}(?![0-9A-Za-z])", text), r.url  # a uuid may hold 10 digits
        for secret in (PHONE, "Lake View", "Indiranagar", PIN, EVAL_KEY, "secret_ctx", "secret_resp", "Deepa",
                       "tms_api_key", "context_json", "response_json"):
            assert secret not in text, (secret, str(r.url))


def test_mask_helpers():
    assert mask_phone("+91 98765 43210") == "\u2022" * 6 + "3210"
    assert mask_phone("") is None
    assert mask_pincode("560038") == "560***"
    assert mask_initials("deepa chandra") == "D. C."
    assert mask_initials("") is None


# ------------------------------------------------------------------ messages (C6.5)

def test_messages_list_roles_authors_and_paging(api):
    cid, _ = seed(paused=True, by="asha")
    add_msg(cid, "agent", "hello")
    add_msg(cid, "customer", "kal subah")
    add_msg(cid, "system", "note")
    r = post(api, f"/api/console/conversations/{cid}/messages", {"text": "We are checking."}, user="asha")
    assert r.status_code == 201
    body = api.get(f"/api/console/conversations/{cid}/messages").json()
    assert set(body) == {"items", "next_after_id", "cursor"}
    assert [m["role"] for m in body["items"]] == ["agent", "customer", "system", "ops"]
    assert all(set(m) == MESSAGE_KEYS for m in body["items"])
    assert [m["author"] for m in body["items"]] == [None, None, None, "asha"]
    assert body["next_after_id"] is None
    first = api.get(f"/api/console/conversations/{cid}/messages", params={"limit": 2}).json()
    assert len(first["items"]) == 2 and first["next_after_id"] == first["items"][1]["id"]
    rest = api.get(f"/api/console/conversations/{cid}/messages", params={"after_id": first["next_after_id"]}).json()
    assert [m["role"] for m in rest["items"]] == ["system", "ops"]
    assert api.get(f"/api/console/conversations/{cid}/messages", params={"limit": 0}).json() == \
        {"detail": "invalid_filter", "param": "limit"}


# ------------------------------------------------------------------ ops composer (C6.5, F14)

def test_ops_send_happy_path_stores_ops_message_and_event(api):
    cid, _ = seed(paused=True, by="ops")
    r = post(api, f"/api/console/conversations/{cid}/messages", {"text": "  Hamari team dekh rahi hai.  "})
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"message", "delivered", "warnings"}
    assert set(body["message"]) == MESSAGE_KEYS
    assert body["message"]["role"] == "ops" and body["message"]["author"] == "ops" and body["message"]["language"] is None
    assert body["delivered"] is False and body["warnings"] == []
    msgs = messages_of(cid)
    assert [(m.role, m.text) for m in msgs] == [("ops", "Hamari team dekh rahi hai.")]
    ev = events_of(cid, "ops_message")
    assert len(ev) == 1 and json.loads(ev[0].detail_json) == {"message_id": msgs[0].id, "by": "ops"}


def test_ops_send_delivered_only_for_demo_conversations(api):
    cid, _ = seed(paused=True, by="ops", source="demo")
    assert post(api, f"/api/console/conversations/{cid}/messages", {"text": "Hi"}).json()["delivered"] is True


def test_ops_send_to_opted_out_conversation_is_409_and_stores_nothing(api):
    cid, sid = seed(paused=True, by="ops")
    with session_scope() as s:
        sh = s.get(Shipment, sid)
        s.add(OptOut(tenant=sh.tenant, awb=sh.awb))
    before = len(events_of(cid))
    r = post(api, f"/api/console/conversations/{cid}/messages", {"text": "Hello"})
    assert r.status_code == 409 and r.json() == {"detail": "opted_out"}
    assert messages_of(cid) == [] and len(events_of(cid)) == before


def test_ops_promise_is_blocked_not_stored_and_recorded(api):
    cid, _ = seed(paused=True, by="ops")
    r = post(api, f"/api/console/conversations/{cid}/messages", {"text": "We will give you a 20% discount and a refund"})
    assert r.status_code == 422
    body = r.json()
    assert body["detail"] == "promise_blocked" and body["reasons"] and set(body) == {"detail", "reasons"}
    assert messages_of(cid) == []
    ev = events_of(cid, "guard_blocked")
    assert len(ev) == 1
    detail = json.loads(ev[0].detail_json)
    assert detail["source"] == "ops" and detail["by"] == "ops" and detail["reasons"] == body["reasons"]


def test_ops_booking_claim_warns_without_a_confirmed_op(api):
    cid, sid = seed(paused=True, by="ops")
    url = f"/api/console/conversations/{cid}/messages"
    assert post(api, url, {"text": "Your delivery is booked for tomorrow."}).json()["warnings"] == \
        ["booking_claim_without_confirmed_op"]
    assert post(api, url, {"text": "Aapka order book kar diya hai"}).json()["warnings"] == \
        ["booking_claim_without_confirmed_op"]
    assert post(api, url, {"text": "It is not confirmed yet, we will call you."}).json()["warnings"] == []
    assert post(api, url, {"text": "We are looking into it."}).json()["warnings"] == []
    add_op(cid, sid, status="verified")
    assert post(api, url, {"text": "Your delivery is booked for tomorrow."}).json()["warnings"] == []
    assert len(messages_of(cid)) == 5  # a warning never blocks


@pytest.mark.parametrize("text", [
    "Kal tak delivery ho jayega", "Pakka kal aa jayega", "Delivery is guaranteed tomorrow",
    "I guarantee it reaches you", "kal ho jaegi delivery", "पक्का कल हो जाएगा", "गारंटी है",
])
def test_ops_promise_of_delivery_warns_only(api, text):
    """R-05 L3: "ho jayega" / "pakka" / "guarantee(d)" read as a claim that it is arranged: a
    warning without a confirmed op, never a block."""
    cid, sid = seed(paused=True, by="ops")
    r = post(api, f"/api/console/conversations/{cid}/messages", {"text": text})
    assert r.status_code == 201, r.text
    assert r.json()["warnings"] == ["booking_claim_without_confirmed_op"]
    add_op(cid, sid, status="verified")
    assert post(api, f"/api/console/conversations/{cid}/messages", {"text": text}).json()["warnings"] == []


def test_booking_claim_new_words_need_whole_words():
    for text in ("unpakkaged", "guaranteeing nothing yet", "hojayegaa", "We will check and call you."):
        assert console.booking_claim(text) is False, text
    for text in ("ho jayega", "PAKKA", "guaranteed", "guarantees"):
        assert console.booking_claim(text) is True, text


def test_ops_send_restarts_the_silence_clock(api):
    """R-05 M1: an ops message is the latest message we sent, so `last_agent_at` moves to it."""
    cid, _ = seed(paused=True, by="ops")
    old = utcnow() - timedelta(hours=3)
    with session_scope() as s:
        c = s.get(Conversation, cid)
        c.last_agent_at = old
        s.add(c)
    before = utcnow()
    r = post(api, f"/api/console/conversations/{cid}/messages", {"text": "Hamari team dekh rahi hai."})
    assert r.status_code == 201
    at = conv_row(cid).last_agent_at
    msg = messages_of(cid)[-1]
    assert at is not None and at.replace(tzinfo=timezone.utc) >= before.replace(tzinfo=timezone.utc) - timedelta(seconds=1)
    assert at.replace(tzinfo=None) == msg.created_at.replace(tzinfo=None)
    # a refused send (promise blocked) leaves the clock alone
    with session_scope() as s:
        c = s.get(Conversation, cid)
        c.last_agent_at = old
        s.add(c)
    assert post(api, f"/api/console/conversations/{cid}/messages", {"text": "We will give you a refund"}).status_code == 422
    assert conv_row(cid).last_agent_at.replace(tzinfo=None) == old.replace(tzinfo=None)


@pytest.mark.parametrize("kwargs,status,detail", [
    ({"channel": "eval", "paused": True, "by": "ops"}, 409, "eval_conversation_read_only"),
    ({"state": "CLOSED", "paused": True, "by": "ops"}, 409, "conversation_closed"),
    ({}, 409, "not_taken_over"),
    ({"paused": True, "by": "someone"}, 409, "taken_over_by_other"),
])
def test_ops_send_refusals(api, kwargs, status, detail):
    cid, _ = seed(**kwargs)
    r = post(api, f"/api/console/conversations/{cid}/messages", {"text": "Hello"})
    assert r.status_code == status and r.json()["detail"] == detail
    if detail == "taken_over_by_other":
        assert r.json()["taken_over_by"] == "someone"
    assert messages_of(cid) == []


@pytest.mark.parametrize("body", [{"text": ""}, {"text": "   "}, {"text": "x" * 2001}, {"text": 5}, {}, [1]])
def test_ops_send_invalid_body(api, body):
    cid, _ = seed(paused=True, by="ops")
    r = post(api, f"/api/console/conversations/{cid}/messages", body)
    assert r.status_code == 422 and r.json() == {"detail": "invalid_request"}


# ------------------------------------------------------------------ CSRF (C6.1)

@pytest.mark.parametrize("headers", [
    {**CSRF, "Sec-Fetch-Site": "cross-site"},
    {**CSRF, "Origin": "https://evil.example"},
    {"X-Console": "1", "Content-Type": "text/plain"},
    {"Content-Type": "application/json"},
])
@pytest.mark.parametrize("path", ["takeover", "hand-back", "messages"])
def test_csrf_rejections_change_nothing(api, headers, path):
    cid, _ = seed(paused=path != "takeover", by="ops" if path != "takeover" else None)
    before = conv_row(cid)
    r = post(api, f"/api/console/conversations/{cid}/{path}", {"text": "hello"}, headers=dict(headers))
    assert r.status_code == 403 and r.json() == {"detail": "csrf_rejected"}
    after = conv_row(cid)
    assert (after.agent_paused, after.taken_over_by) == (before.agent_paused, before.taken_over_by)
    assert messages_of(cid) == []


def test_csrf_accepts_same_origin_with_charset(api):
    cid, _ = seed()
    h = {"X-Console": "1", "Content-Type": "application/json; charset=utf-8", "Sec-Fetch-Site": "same-origin",
         "Origin": "http://testserver"}
    r = post(api, f"/api/console/conversations/{cid}/takeover", {}, headers=h)
    assert r.status_code == 200, r.text


def test_takeover_needs_a_json_object_body(api):
    cid, _ = seed()
    r = api.post(f"/api/console/conversations/{cid}/takeover", content=b"", headers=CSRF)
    assert r.status_code == 422 and r.json() == {"detail": "invalid_request"}
    assert conv_row(cid).agent_paused is False


# ------------------------------------------------------------------ takeover / hand-back (C6.7)

def test_takeover_and_idempotent_repeat(api):
    cid, _ = seed(state="HANDOFF", outcome="handoff")
    r = post(api, f"/api/console/conversations/{cid}/takeover")
    assert r.status_code == 200
    assert r.json() == {"id": cid, "state": "HANDOFF", "agent_paused": True, "taken_over_by": "ops", "needs_human": False}
    assert set(r.json()) == CONTROL_KEYS
    again = post(api, f"/api/console/conversations/{cid}/takeover")
    assert again.status_code == 200 and again.json() == r.json()
    ev = events_of(cid, "takeover")
    assert len(ev) == 1 and json.loads(ev[0].detail_json) == {"by": "ops"}
    c = conv_row(cid)
    assert c.state == "HANDOFF" and json.loads(c.context_json) == {"secret_ctx": "do-not-return"}
    other = post(api, f"/api/console/conversations/{cid}/takeover", user="ravi")
    assert other.status_code == 409 and other.json() == {"detail": "taken_over_by_other", "taken_over_by": "ops"}


@pytest.mark.parametrize("kwargs,detail", [
    ({"channel": "eval"}, "eval_conversation_read_only"),
    ({"state": "CLOSED", "outcome": "opt_out"}, "conversation_closed"),
])
def test_takeover_refusals(api, kwargs, detail):
    cid, _ = seed(**kwargs)
    r = post(api, f"/api/console/conversations/{cid}/takeover")
    assert r.status_code == 409 and r.json() == {"detail": detail}
    assert conv_row(cid).agent_paused is False and events_of(cid, "takeover") == []


def test_hand_back_calls_the_hook_in_the_same_transaction(api, monkeypatch):
    cid, _ = seed(paused=True, by="ops", state="AWAITING_CONFIRMATION")
    calls = []

    def hook(session, conv, *, now=None):
        calls.append((conv.id, conv.agent_paused, now is not None and now.tzinfo is not None))
        conv.state = "COLLECTING"
        session.add(conv)

    monkeypatch.setattr(console, "_hand_back_hook", lambda: hook)
    r = post(api, f"/api/console/conversations/{cid}/hand-back")
    assert r.status_code == 200
    assert r.json() == {"id": cid, "state": "COLLECTING", "agent_paused": False, "taken_over_by": None,
                        "needs_human": False}
    assert calls == [(cid, False, True)]
    ev = events_of(cid, "hand_back")
    assert len(ev) == 1 and json.loads(ev[0].detail_json) == {"by": "ops"}


def test_hand_back_rolls_back_when_the_hook_raises(api, monkeypatch, caplog):
    cid, _ = seed(paused=True, by="ops", state="AWAITING_CONFIRMATION")

    def hook(session, conv, *, now=None):
        conv.state = "COLLECTING"
        raise RuntimeError(f"boom {PHONE}")

    monkeypatch.setattr(console, "_hand_back_hook", lambda: hook)
    r = post(api, f"/api/console/conversations/{cid}/hand-back")
    assert r.status_code == 500
    body = r.json()
    assert body["detail"] == "internal_error" and re.fullmatch(r"[0-9a-f]{12}", body["error_id"])
    c = conv_row(cid)
    assert (c.agent_paused, c.taken_over_by, c.state) == (True, "ops", "AWAITING_CONFIRMATION")
    assert events_of(cid, "hand_back") == []
    # The error id is in the log line (the C-02 log filter may mask a leading digit run of it).
    assert "type=RuntimeError" in caplog.text and cid in caplog.text and PHONE not in caplog.text


def test_hand_back_with_the_real_orchestrator_hook(api, monkeypatch):
    from app.agent import orchestrator

    monkeypatch.setattr(console, "_hand_back_hook", REAL_HOOK)  # the real lazy lookup
    cid, _ = seed(paused=True, by="ops", state="AWAITING_CONFIRMATION")
    with session_scope() as s:
        c = s.get(Conversation, cid)
        c.context_json = json.dumps({"pending": {"action": "reattempt", "payload": {"date": "2026-12-24",
                                                                                   "slot": "morning"}}})
        s.add(c)
    r = post(api, f"/api/console/conversations/{cid}/hand-back")
    assert r.status_code == 200 and r.json()["state"] == "COLLECTING"
    applied = events_of(cid, "hand_back_applied")
    assert len(applied) == 1
    assert json.loads(applied[0].detail_json) == {"from_state": "AWAITING_CONFIRMATION", "to_state": "COLLECTING",
                                                  "pending_dropped": True}
    assert "pending" not in json.loads(conv_row(cid).context_json)


def test_default_hook_lookup_finds_on_hand_back():
    from app.agent import orchestrator

    assert REAL_HOOK() is orchestrator.on_hand_back


@pytest.mark.parametrize("kwargs,detail", [
    ({"channel": "eval", "paused": True, "by": "ops"}, "eval_conversation_read_only"),
    ({}, "not_taken_over"),
    ({"paused": True, "by": "ravi"}, "taken_over_by_other"),
])
def test_hand_back_refusals(api, kwargs, detail):
    cid, _ = seed(**kwargs)
    r = post(api, f"/api/console/conversations/{cid}/hand-back")
    assert r.status_code == 409 and r.json()["detail"] == detail
    assert events_of(cid, "hand_back") == []


def test_hand_back_is_allowed_on_closed(api):
    cid, _ = seed(paused=True, by="ops", state="CLOSED", outcome="opt_out")
    r = post(api, f"/api/console/conversations/{cid}/hand-back")
    assert r.status_code == 200 and r.json()["agent_paused"] is False and r.json()["state"] == "CLOSED"


@pytest.mark.parametrize("path", ["takeover", "hand-back", "messages"])
def test_busy_conversation_lock_is_503_and_changes_nothing(api, path):
    cid, _ = seed(paused=path != "takeover", by="ops" if path != "takeover" else None)
    before = conv_row(cid)
    with conversation_lock(cid):
        t0 = time.monotonic()
        r = post(api, f"/api/console/conversations/{cid}/{path}", {"text": "hello"})
        waited = time.monotonic() - t0
    assert r.status_code == 503 and r.json() == {"detail": "conversation_busy"} and r.headers["retry-after"] == "5"
    assert waited >= 0.25  # the bounded wait (0.3 s in this test) was used
    after = conv_row(cid)
    assert (after.agent_paused, after.taken_over_by) == (before.agent_paused, before.taken_over_by)
    assert messages_of(cid) == []


def test_console_lock_wait_default_is_10s():
    from app.config import Settings

    assert Settings().console_lock_wait_s == 10.0


# ------------------------------------------------------------------ AC2 end to end with the real orchestrator

class NoTms:
    """A client for turns that need no TMS read (a slot turn). Any call fails the test."""
    tenant = "notms"

    def __getattr__(self, name):
        raise AssertionError(f"unexpected TMS call {name}")


def test_takeover_silences_the_agent_and_hand_back_resumes(api, monkeypatch):
    from app.agent import orchestrator

    monkeypatch.setattr(console, "_hand_back_hook", lambda: orchestrator.on_hand_back)
    with session_scope() as s:
        sh = Shipment(tenant=tenant(), awb=f"DLV{uuid.uuid4().hex[:10].upper()}", ndr_id="NDR-ac2", brand="Plum",
                      reason_code="CUSTOMER_NOT_REACHABLE", attempted_at=utcnow(), customer_name="Asha Test",
                      customer_phone=PHONE, preferred_language="en", address_line1="Flat 1", address_city="Pune",
                      address_pincode="411001")
        s.add(sh)
        s.flush()
        cid, greeting = orchestrator.start_conversation(s, sh, channel="web")
    assert greeting
    assert post(api, f"/api/console/conversations/{cid}/takeover").status_code == 200

    def turn(text):
        with conversation_lock(cid, timeout=5):
            with session_scope() as s:
                c = s.get(Conversation, cid)
                return orchestrator.handle_customer_message(s, NoTms(), c, text)

    assert turn("hello, when will it come?") == []
    assert messages_of(cid)[-1].role == "customer"
    assert post(api, f"/api/console/conversations/{cid}/messages", {"text": "Ek minute, dekh rahe hain."}).status_code == 201
    assert messages_of(cid)[-1].role == "ops"
    assert post(api, f"/api/console/conversations/{cid}/hand-back").status_code == 200
    replies = turn("hello, when will it come?")
    assert replies, "the agent answers again after hand-back"
    assert messages_of(cid)[-1].role == "agent"


# ------------------------------------------------------------------ timeline (C6.6)

def test_timeline_scope_categories_and_masking(api):
    cid, sid = seed()
    with session_scope() as s:
        add_event(s, sid, "slot_checked", {"date": "2026-12-24", "slot": "morning", "result": "ok", "alternative": None},
                  conversation_id=cid)
        add_event(s, sid, "writeback_requested", {"action": "address", "payload": {"line1": LINE1, "pincode": PIN},
                                                  "idempotency_key": "ndr-0123456789abcdef"}, conversation_id=cid)
        add_event(s, sid, "writeback_unconfirmed", {"action": "reattempt", "payload": {"date": "2026-12-24", "slot": "morning"},
                                                    "idempotency_key": "ndr-777", "attempts": 2, "error": "TMS 503",
                                                    "deadline_s": 25.0, "reason": "deadline", "op_id": 17,
                                                    "landed": "unknown"}, conversation_id=cid)
        add_event(s, sid, "retry_hook_failed", {"op_id": 17, "error_id": "abcdef012345"}, conversation_id=cid)
        add_event(s, sid, "something_new", {"note": f"call {PHONE}"}, conversation_id=cid)
    other, _ = seed()
    with session_scope() as s:
        add_event(s, sid, "intent", {"intent": "x"}, conversation_id=other)  # another conversation: excluded
    body = api.get(f"/api/console/conversations/{cid}/timeline").json()
    assert set(body) == {"items", "next_after_id", "cursor"}
    items = body["items"]
    assert all(set(i) == TIMELINE_KEYS for i in items)
    assert [i["type"] for i in items] == ["ndr_received", "slot_checked", "writeback_requested", "writeback_unconfirmed",
                                          "retry_hook_failed", "something_new"]
    assert [i["category"] for i in items] == ["ingest", "slot", "writeback", "writeback", "retry", "other"]
    assert items[0]["conversation_id"] is None and items[1]["conversation_id"] == cid
    assert PHONE not in items[0]["detail"]["courier_remark"] and items[0]["detail"]["source"] == "poll"
    assert items[1]["detail"] == {"date": "2026-12-24", "slot": "morning", "result": "ok", "alternative": None}
    wr = items[2]["detail"]
    assert wr["idempotency_key"] == "ndr-0123456789abcdef" and wr["payload"]["pincode"] == "560***"
    assert "Lake View" not in wr["payload"]["line1"]
    un = items[3]["detail"]
    assert un["error"] == "TMS 503" and un["op_id"] == 17 and un["deadline_s"] == 25.0 and un["idempotency_key"] == "ndr-777"
    assert PHONE not in items[5]["detail"]["note"]
    page = api.get(f"/api/console/conversations/{cid}/timeline", params={"limit": 2}).json()
    assert len(page["items"]) == 2 and page["next_after_id"] == page["items"][1]["id"]


def test_category_table_matches_the_contract():
    expect = {"ndr_received": "ingest", "auto_start": "ingest", "conversation_started": "conversation",
              "conversation_closed": "conversation", "context_corrupt": "conversation", "reminder": "conversation",
              "intent": "understanding", "slot_checked": "slot", "pincode_checked": "slot", "confirm_back": "confirm",
              "writeback_blocked": "writeback", "writeback_gave_up": "writeback", "write_not_sent": "writeback",
              "retry_applied": "retry", "retry_hook_failed": "retry", "handoff": "handoff",
              "handoff_resumed": "handoff", "guard_blocked": "safety", "opt_out": "safety", "takeover": "ops",
              "hand_back": "ops", "hand_back_applied": "ops", "ops_message": "ops", "tms_read_failed": "tms",
              "made_up": "other"}
    for t, cat in expect.items():
        ev = TimelineEvent(id=1, shipment_id=1, type=t, detail_json="{}", created_at=utcnow())
        assert console.timeline_view(ev, console.Masker(None))["category"] == cat, t


# ------------------------------------------------------------------ metrics (C6.8, AC6)

def test_metrics_on_a_seeded_db_equal_hand_computed_values(api):
    ten = tenant()
    t0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    m = timedelta(minutes=1)
    # a: rescued (reattempt), first contact 10 min after the attempt, resolved 300 s later
    a, sa = seed(ten=ten, state="RESOLVED", outcome="reattempt", attempted_at=t0, ship_created_at=t0 + 2 * m,
                 created_at=t0 + 5 * m, first_contact_at=t0 + 10 * m, last_customer_at=t0 + 12 * m,
                 resolved_at=t0 + 10 * m + timedelta(seconds=300))
    # b: rto, first contact 40 min after the attempt (late), but 5 min after ingest
    b, sb = seed(ten=ten, state="RESOLVED", outcome="rto", attempted_at=t0, ship_created_at=t0 + 35 * m,
                 created_at=t0 + 36 * m, first_contact_at=t0 + 40 * m, last_customer_at=t0 + 41 * m,
                 resolved_at=t0 + 40 * m + timedelta(seconds=100))
    # c: handoff, contacted, no reply
    c, sc = seed(ten=ten, state="HANDOFF", outcome="handoff", attempted_at=t0, ship_created_at=t0, created_at=t0 + m,
                 first_contact_at=t0 + 2 * m)
    # d: never contacted, due long passed -> counts in both denominators
    d, sd = seed(ten=ten, state="OPENED", attempted_at=t0, ship_created_at=t0, created_at=t0 + m)
    # e: outside the window (and another channel): excluded
    seed(ten=ten, channel="eval", state="OPENED", created_at=t0 + timedelta(days=3), ship_created_at=t0 + timedelta(days=3))
    add_msg(a, "agent", "x")
    add_msg(a, "agent", "y")
    add_msg(b, "agent", "z")
    add_msg(a, "customer", "c")
    op_a = add_op(a, sa, status="succeeded")
    add_op(a, sa, status="verified")  # a second ok re-attempt on the same NDR: the double-booking check sees it
    add_op(b, sb, action="rto", payload={"reason": "CUSTOMER_REFUSED"}, status="succeeded")
    add_op(c, sc, status="failed")
    with session_scope() as s:
        add_event(s, sc, "handoff", {"reason": "write_failed"}, conversation_id=c)
        add_event(s, sc, "handoff", {"reason": "unclear", "soft": True}, conversation_id=c)
        add_event(s, sc, "writeback_blocked", {"reason": "reattempt_already_booked"}, conversation_id=c)
        add_event(s, sa, "writeback_succeeded", {"op_id": op_a, "via": "retry"}, conversation_id=a)
        add_event(s, sa, "writeback_verified", {"op_id": op_a}, conversation_id=a)
        s.add(LLMCall(conversation_id=a, provider="gemini", model="m", purpose="nlu", prompt_masked="", response="",
                      cost_inr=0.25))
        s.add(LLMCall(conversation_id=c, provider="gemini", model="m", purpose="nlu", prompt_masked="", response="",
                      cost_inr=0.5))
    r = api.get("/api/console/metrics", params={"since": "2026-12-20T10:00:00+00:00", "until": "2026-12-21T00:00:00Z",
                                                "tenant": ten, "channel": "web"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"window", "funnel", "outcomes", "rto_requested_rate", "reattempt_success",
                         "reattempt_success_note", "median_time_to_resolve_s", "first_contact_within_30m",
                         "first_contact_from_ingest_within_30m", "reply_rate", "handoffs", "handoff_reasons", "cost",
                         "writeback", "targets", "assumptions"}
    assert body["window"] == {"since": "2026-12-20T10:00:00Z", "until": "2026-12-21T00:00:00Z", "channel": "web",
                              "tenant": ten}
    assert body["funnel"] == {"ndrs_ingested": 4, "conversations": 4, "contacted": 3, "replied": 2,
                              "outcome_collected": 2, "rescued": 1}
    assert body["outcomes"]["reattempt"] == 1 and body["outcomes"]["rto"] == 1
    assert body["outcomes"]["handoff"] == 1 and body["outcomes"]["none"] == 1 and body["outcomes"]["prepaid"] == 0
    assert body["rto_requested_rate"] == 0.25
    assert body["reattempt_success"] is None and body["reattempt_success_note"]
    assert body["median_time_to_resolve_s"] == 200.0  # median(300, 100)
    assert body["first_contact_within_30m"] == round(2 / 4, 3)  # a, c within; b late; d overdue
    assert body["first_contact_from_ingest_within_30m"] == round(3 / 4, 3)  # a, b, c within; d overdue
    assert body["reply_rate"] == round(2 / 3, 3)
    assert body["handoffs"] == 1 and body["handoff_reasons"] == {"write_failed": 1, "unclear": 1}
    assert body["cost"] == {"llm_inr": 0.75, "messaging_inr": 0.0, "inr_per_rescue": 0.75}
    wb = body["writeback"]
    assert wb["ops"] == {"pending": 0, "succeeded": 2, "verified": 1, "rejected": 0, "failed": 1}
    assert wb["blocked_duplicates"] == 1 and wb["duplicate_reattempt_ndrs"] == 1 and wb["resumed_ok"] == 1
    assert body["targets"]["first_contact_from_ingest_within_30m"] == 0.95
    assert "rto_rate" not in body and "rto_cost_avoided_inr" not in body


def test_metrics_reload_naive_datetimes_as_aware():
    """C3.1 / AC6: a value stored aware reloads aware and subtracts from now without error."""
    cid, _ = seed(first_contact_at=datetime(2026, 12, 20, 15, 30, tzinfo=timezone(timedelta(hours=5, minutes=30))))
    c = conv_row(cid)
    assert c.first_contact_at.tzinfo is not None
    assert c.first_contact_at == datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    assert (utcnow() - c.first_contact_at).total_seconds() > 0


def test_metrics_message_cost_setting(api, monkeypatch):
    ten = tenant()
    cid, sid = seed(ten=ten, state="RESOLVED", outcome="prepaid")
    add_msg(cid, "agent", "a")
    add_msg(cid, "agent", "b")
    scale_settings(monkeypatch, message_cost_inr=0.12)
    body = api.get("/api/console/metrics", params={"tenant": ten}).json()
    assert body["cost"] == {"llm_inr": 0.0, "messaging_inr": 0.24, "inr_per_rescue": 0.24}
    assert body["assumptions"]["message_cost_inr"] == 0.12


@pytest.mark.parametrize("params,param", [({"since": "yesterday"}, "since"), ({"until": "2026-12-20T10:00:00"}, "until"),
                                          ({"channel": "sms"}, "channel"), ({"tenant": "XYZ"}, "tenant")])
def test_metrics_rejects_bad_params(api, params, param):
    r = api.get("/api/console/metrics", params=params)
    assert r.status_code == 400 and r.json() == {"detail": "invalid_filter", "param": param}


# ------------------------------------------------------------------ C7: poll engine

def _cfg(**kw):
    cfg = get_settings().model_copy()
    for k, v in kw.items():
        setattr(cfg, k, v)
    return cfg


BASE_ID = 1_500_000_000


def test_late_lower_id_is_delivered_once_on_the_same_connection():
    """R-06 AC: a row with a higher id is streamed, then a row with a LOWER id commits; it is
    delivered on the same connection within the look-back, exactly once."""
    cid, sid = seed()
    try:
        cfg = _cfg(sse_lookback_s=60.0)
        tail = console.Tail(conversation_id=cid, shipment_id=sid)
        console.start_at_current(tail, cfg)
        start_cursor = tail.cursor
        high = add_msg(cid, "customer", "high", mid=BASE_ID + 10)
        items, more = console.poll_changes(tail, cfg)
        assert [(i["event"], i["data"]["id"]) for i in items if i["event"] == "message"] == [("message", high)]
        assert any(i["event"] == "conversation" for i in items) and more is False
        low = add_msg(cid, "agent", "low, committed late", mid=BASE_ID + 5)
        items, _ = console.poll_changes(tail, cfg)
        assert [i["data"]["id"] for i in items if i["event"] == "message"] == [low]
        assert tail.m == high  # the cursor never moves back
        items, _ = console.poll_changes(tail, cfg)
        assert [i for i in items if i["event"] == "message"] == []  # exactly once

        # Reconnect with the last cursor: look-back rows at or below it are re-sent (clients dedupe).
        again = console.Tail(m=tail.m, e=tail.e, conversation_id=cid, shipment_id=sid)
        items, _ = console.poll_changes(again, cfg)
        assert sorted(i["data"]["id"] for i in items if i["event"] == "message") == [low, high]
        assert start_cursor != tail.cursor
    finally:
        # Explicit ids near BASE_ID do not advance the Postgres sequence: later rows would get
        # lower ids than every cursor and break other tests. Remove them.
        with session_scope() as s:
            for m in s.exec(select(Message).where(Message.id >= BASE_ID)).all():
                s.delete(m)


def test_rows_older_than_the_lookback_are_not_resent_and_sent_set_is_pruned():
    cid, sid = seed()
    cfg = _cfg(sse_lookback_s=60.0)
    old = add_msg(cid, "customer", "old", at=utcnow() - timedelta(minutes=5))
    tail = console.Tail(m=old - 1 if old > 1 else 0, e=console.MAX_ROW_ID, conversation_id=cid, shipment_id=sid)
    items, _ = console.poll_changes(tail, cfg)
    assert [i["data"]["id"] for i in items if i["event"] == "message"] == [old]  # above the cursor: sent
    assert ("message", old) not in tail.sent  # older than the look-back: pruned at once
    items, _ = console.poll_changes(tail, cfg)
    assert [i for i in items if i["event"] == "message"] == []


def test_inbox_scope_sends_conversation_snapshots_only():
    cid, sid = seed()
    cfg = _cfg()
    tail = console.Tail()
    console.start_at_current(tail, cfg)
    add_msg(cid, "customer", "hi")
    with session_scope() as s:
        add_event(s, sid, "intent", {"intent": "greet"}, conversation_id=cid)
    items, _ = console.poll_changes(tail, cfg)
    assert {i["event"] for i in items} == {"conversation"}
    snap = [i for i in items if i["data"]["id"] == cid]
    assert len(snap) == 1 and set(snap[0]["data"]) == ITEM_KEYS
    assert snap[0]["id"] == tail.cursor


def test_start_without_cursor_replays_nothing():
    cid, sid = seed()
    add_msg(cid, "customer", "before the stream")
    tail = console.Tail(conversation_id=cid, shipment_id=sid)
    console.start_at_current(tail, _cfg())
    items, _ = console.poll_changes(tail, _cfg())
    assert items == []


def test_changes_endpoint(api):
    cid, sid = seed()
    r = api.get("/api/console/changes")
    assert r.status_code == 400 and r.json() == {"detail": "invalid_filter", "param": "after"}
    assert api.get("/api/console/changes", params={"after": "garbage"}).json() == \
        {"detail": "invalid_filter", "param": "after"}
    cursor = api.get(f"/api/console/conversations/{cid}/messages").json()["cursor"]
    ids = [add_msg(cid, "customer", f"m{i}") for i in range(3)]
    r = api.get("/api/console/changes", params={"after": cursor, "conversation_id": cid, "limit": 2})
    body = r.json()
    assert set(body) == {"items", "cursor", "more"}
    assert body["more"] is True
    assert all(set(i) == {"event", "id", "data"} for i in body["items"])
    got = [i["data"]["id"] for i in body["items"] if i["event"] == "message"]
    assert got[:2] == ids[:2]
    msg = next(i for i in body["items"] if i["event"] == "message")
    assert set(msg["data"]) == MESSAGE_KEYS | {"conversation_id"}
    nxt = api.get("/api/console/changes", params={"after": body["cursor"], "conversation_id": cid}).json()
    # look-back rows at or below the cursor are re-sent on every call; the new one arrives too
    assert set(i["data"]["id"] for i in nxt["items"] if i["event"] == "message") >= {ids[2]}
    assert nxt["more"] is False
    assert api.get("/api/console/changes", params={"after": "m0-e0", "conversation_id": str(uuid.uuid4())}).status_code == 404


# ------------------------------------------------------------------ C7: live stream over HTTP

@pytest.fixture(params=[False, True], ids=["plain", "gzip"])
def live_console(monkeypatch, request):
    """The console app served by uvicorn in a thread (the in-process TestClient buffers streams).
    Also run with GZipMiddleware added: the stream must never be compressed (it would buffer)."""
    import uvicorn

    scale_settings(monkeypatch, sse_poll_s=0.1, sse_heartbeat_s=0.5)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(make_app(gzip=request.param), host="127.0.0.1", port=port, log_level="warning",
                                           lifespan="off", timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(10)


class Reader:
    """Reads SSE frames from a streaming response in a thread."""

    def __init__(self, url, headers=None):
        self.q: queue.Queue = queue.Queue()
        self.client = httpx.Client(timeout=httpx.Timeout(10.0, read=30.0), headers=AUTH)
        self.headers = None
        self.raw: list[str] = []
        self._cm = self.client.stream("GET", url, headers=headers or {})
        self.resp = self._cm.__enter__()
        self.headers = self.resp.headers
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        frame: dict = {}
        try:
            for line in self.resp.iter_lines():
                self.raw.append(line)
                if line == "":
                    if frame:
                        self.q.put(frame)
                    frame = {}
                elif line.startswith(":"):
                    self.q.put({"comment": line})
                else:
                    k, _, v = line.partition(": ")
                    frame[k] = v
        except Exception:  # noqa: BLE001  closed by the test
            pass

    def next(self, pred, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                f = self.q.get(timeout=max(0.01, end - time.monotonic()))
            except queue.Empty:
                break
            if pred(f):
                return f
        return None

    def drain(self, seconds):
        out = []
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                out.append(self.q.get(timeout=0.05))
            except queue.Empty:
                pass
        return out

    def close(self):
        try:
            self._cm.__exit__(None, None, None)
        finally:
            self.client.close()


def _is_msg(mid):
    return lambda f: f.get("event") == "message" and json.loads(f["data"])["id"] == mid


def test_stream_delivers_a_new_message_within_2s_and_never_twice(live_console):
    cid, _ = seed()
    rd = Reader(f"{live_console}/api/console/stream?conversation_id={cid}", headers={"Accept-Encoding": "gzip"})
    try:
        assert rd.resp.status_code == 200
        assert "content-encoding" not in rd.headers  # never compressed, even with GZipMiddleware
        assert rd.headers["content-type"].startswith("text/event-stream")
        assert rd.headers["cache-control"] == "no-cache" and rd.headers["x-accel-buffering"] == "no"
        assert rd.next(lambda f: f.get("retry") == "3000", 2)
        time.sleep(0.3)
        t0 = time.monotonic()
        mid = add_msg(cid, "customer", f"haan sahi hai {PHONE}")
        frame = rd.next(_is_msg(mid), 2.0)
        assert frame is not None and time.monotonic() - t0 < 2.0
        data = json.loads(frame["data"])
        assert data["conversation_id"] == cid and PHONE not in data["text"]
        assert re.fullmatch(r"m\d+-e\d+", frame["id"])
        conv = rd.next(lambda f: f.get("event") == "conversation", 2.0)
        assert conv is not None and json.loads(conv["data"])["id"] == cid
        assert rd.next(lambda f: "comment" in f and f["comment"] == ": ping", 2.0)  # heartbeat
        later = rd.drain(1.0)
        assert not [f for f in later if _is_msg(mid)(f)]  # never twice on one connection
        last_id = frame["id"]
    finally:
        rd.close()

    # Reconnect with Last-Event-ID: the look-back row at or below the cursor is re-sent once,
    # a new row is delivered once.
    rd = Reader(f"{live_console}/api/console/stream?conversation_id={cid}&after=m0-e0",
                headers={"Last-Event-ID": last_id})
    try:
        assert rd.next(_is_msg(mid), 2.0) is not None
        new = add_msg(cid, "agent", "naya")
        assert rd.next(_is_msg(new), 2.0) is not None
        frames = rd.drain(1.0)
        assert not [f for f in frames if _is_msg(mid)(f) or _is_msg(new)(f)]
    finally:
        rd.close()


def test_stream_rejects_bad_cursor_and_unknown_conversation(api):
    assert api.get("/api/console/stream", params={"after": "x"}).json() == {"detail": "invalid_filter", "param": "after"}
    assert api.get("/api/console/stream", params={"conversation_id": str(uuid.uuid4())}).status_code == 404


def test_cursor_ids_beyond_the_integer_column_are_rejected_not_500(api):
    """A cursor id above Postgres INTEGER range used to reach the query and fail with 500 there."""
    big = f"m1-e{2**31}"
    for path in ("/api/console/stream", "/api/console/changes"):
        r = api.get(path, params={"after": big})
        assert r.status_code == 400 and r.json() == {"detail": "invalid_filter", "param": "after"}, (path, r.text)
    assert api.get("/api/console/changes", params={"after": f"m{2**31 - 1}-e{2**31 - 1}"}).status_code == 200


def test_stream_holds_no_db_connection_between_polls(live_console):
    """C7.1 notes: each poll's session is closed before the generator sleeps."""
    from app import db

    cid, _ = seed()
    pool = db.engine.pool
    readers = [Reader(f"{live_console}/api/console/stream?conversation_id={cid}") for _ in range(3)]
    try:
        time.sleep(0.6)
        checked_out = [pool.checkedout() for _ in range(10) if not time.sleep(0.03)]
        assert min(checked_out) == 0
    finally:
        for rd in readers:
            rd.close()


def test_a_new_address_echoed_in_messages_is_masked(api):
    """The confirm-back echoes the customer's NEW address, which the shipment row does not know:
    the conversation's confirmed/written addresses are masked too (C6.1)."""
    cid, sid = seed()
    new = {"line1": "Flat 7, Shanti Kunj, Sector 21", "landmark": "Near Hanuman Mandir", "pincode": "411045"}
    with session_scope() as s:
        add_event(s, sid, "confirm_back", {"action": "address", "payload": new, "message_id": 1}, conversation_id=cid)
    add_msg(cid, "agent", f"Confirm: {new['line1']}, near {new['landmark']}, {new['pincode']}. Sahi hai?")
    for r in (api.get(f"/api/console/conversations/{cid}/messages"), api.get(f"/api/console/conversations/{cid}"),
              api.get(f"/api/console/conversations/{cid}/timeline")):
        for secret in ("Shanti", "Hanuman", "411045"):
            assert secret not in r.text, (secret, str(r.url))


UNCONFIRMED = [
    ("Flat 12, Shanti Apartments, Sector 4, near SBI ATM, pincode 560001",
     ("Shanti", "Apartments", "SBI", "ATM", "560001")),
    ("House 9, 2nd Cross, Kamaraj Nagar, landmark Hanuman temple, pin 600020",
     ("Kamaraj", "Hanuman", "temple", "600020", "2nd Cross")),
]


@pytest.mark.parametrize("typed,secrets", UNCONFIRMED)
def test_an_unconfirmed_typed_address_never_reaches_the_console(api, typed, secrets):
    """R-05 L2: an address the customer typed but never confirmed (no confirm-back, no op) is not
    known PII; its building names and landmarks are masked in every console response anyway."""
    cid, _ = seed()
    add_msg(cid, "customer", f"Haan ji. My new address is {typed}")
    add_msg(cid, "customer", typed)  # the last message: the inbox preview too
    responses = [api.get(f"/api/console/conversations/{cid}/messages"), api.get(f"/api/console/conversations/{cid}"),
                 api.get(f"/api/console/conversations/{cid}/timeline"), api.get("/api/console/conversations")]
    for r in responses:
        assert r.status_code == 200
        for secret in secrets:
            assert secret not in r.text, (secret, str(r.url))
    texts = [m["text"] for m in responses[0].json()["items"]]
    assert texts == ["Haan ji. [ADDR]", "[ADDR]"]


@pytest.mark.parametrize("typed,secrets", UNCONFIRMED)
def test_a_partial_or_pending_context_address_is_masked_in_agent_text(api, typed, secrets):
    """R-05 L2: the agent echoing the address still being collected (`ctx["address"]`) or a
    pending confirm-back payload is masked like a confirmed one."""
    if "SBI" in typed:
        line1, landmark = typed.split(", near ")[0], "SBI ATM"
    else:
        line1, landmark = typed.split(", landmark ")[0], "Hanuman temple"
    for ctx in ({"address": {"line1": line1, "landmark": landmark, "pincode": None, "invalid": []}},
                {"pending": {"action": "address", "payload": {"line1": line1, "landmark": landmark, "pincode": "560001"}}}):
        cid, _ = seed()
        with session_scope() as s:
            c = s.get(Conversation, cid)
            c.context_json = json.dumps(ctx)
            s.add(c)
        add_msg(cid, "agent", f"Got it: {line1}, landmark {landmark}. Please share the 6-digit pincode.")
        for r in (api.get(f"/api/console/conversations/{cid}/messages"), api.get("/api/console/conversations")):
            for secret in [x for x in secrets if not x.isdigit()]:
                assert secret not in r.text, (secret, ctx)


def test_customer_messages_without_an_address_cue_are_unchanged(api):
    cid, _ = seed()
    for text in ("Kal shaam 5 baje ke baad aana", "Main ghar pe nahi hoon", "I am out of station till Monday"):
        add_msg(cid, "customer", text)
    got = [m["text"] for m in api.get(f"/api/console/conversations/{cid}/messages").json()["items"]]
    assert got == ["Kal shaam 5 baje ke baad aana", "Main ghar pe nahi hoon", "I am out of station till Monday"]


def test_the_app_adds_no_compression_middleware():
    from starlette.middleware.gzip import GZipMiddleware

    assert all(m.cls is not GZipMiddleware for m in create_app(get_settings()).user_middleware)


def test_delivered_per_message(api):
    """C6.5 `delivered`: inbound always; system never; web agent/ops only on demo conversations;
    eval agent messages except those `tick` created (reminder / no-reply handoff note)."""
    web, _ = seed()
    demo, _ = seed(source="demo")
    ev_c, ev_s = seed(channel="eval")
    for cid in (web, demo):
        add_msg(cid, "agent", "greeting")
        add_msg(cid, "customer", "hi")
        add_msg(cid, "system", "note")
    add_msg(ev_c, "agent", "greeting")
    add_msg(ev_c, "customer", "hi")
    reminder = add_msg(ev_c, "agent", "reminder")
    note = add_msg(ev_c, "agent", "handoff note")
    with session_scope() as s:
        add_event(s, ev_s, "reminder", {"message_id": reminder}, conversation_id=ev_c)
        add_event(s, ev_s, "handoff", {"reason": "no_reply", "soft": True, "message_id": note}, conversation_id=ev_c)

    def got(cid):
        return [(m["role"], m["delivered"]) for m in api.get(f"/api/console/conversations/{cid}/messages").json()["items"]]

    assert got(web) == [("agent", False), ("customer", True), ("system", False)]
    assert got(demo) == [("agent", True), ("customer", True), ("system", False)]
    assert got(ev_c) == [("agent", True), ("customer", True), ("agent", False), ("agent", False)]
    cfg = _cfg()
    tail = console.Tail(m=0, e=console.MAX_ROW_ID, conversation_id=demo, shipment_id=None)
    console._bind_conversation(tail)
    items, _ = console.poll_changes(tail, cfg, limit=500)
    assert [i["data"]["delivered"] for i in items if i["event"] == "message"] == [True, True, False]


def test_ops_message_item_carries_delivered(api):
    cid, _ = seed(paused=True, by="ops", source="demo")
    body = post(api, f"/api/console/conversations/{cid}/messages", {"text": "Hi"}).json()
    assert body["delivered"] is True and body["message"]["delivered"] is True


def test_csrf_trusted_origin_for_a_dev_proxy(api, monkeypatch):
    cid, _ = seed()
    h = {**CSRF, "Origin": "http://localhost:3000", "Sec-Fetch-Site": "same-origin"}
    assert post(api, f"/api/console/conversations/{cid}/takeover", {}, headers=dict(h)).status_code == 403
    scale_settings(monkeypatch, csrf_trusted_origins="http://localhost:3000, http://127.0.0.1:3000")
    assert post(api, f"/api/console/conversations/{cid}/takeover", {}, headers=dict(h)).status_code == 200
    bad = {**h, "Origin": "http://localhost:3001"}
    assert post(api, f"/api/console/conversations/{cid}/hand-back", {}, headers=bad).status_code == 403


def test_csrf_trusted_origins_default_is_empty():
    from app.config import Settings

    assert Settings(_env_file=None).csrf_trusted_origins == ""
