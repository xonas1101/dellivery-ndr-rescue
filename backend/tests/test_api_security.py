"""B-08: safety wiring. Console auth (C6.0, D5 = HTTP Basic), the open allow-list, CORS,
security headers, the webhook secret, the handler-level PII log filter, error ids, the reminder
job and the "no PII in logs" checks (R-00 F11, R-03 F12)."""
from __future__ import annotations

import ast
import base64
import io
import logging
import re
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app.api import auth as auth_mod
from app.api import webhooks
from app.api.auth import ConsoleAuthMiddleware, SecurityHeadersMiddleware, client_ip, is_open
from app.config import Settings, get_settings
from app.db import session_scope
from app.errlog import new_error_id
from app.main import create_app, register_jobs
from app.models import Shipment
from app.safety.pii import install_log_filter
from app.tms.client import RateLimiter, TmsClient, key_fingerprint
from tests.conftest import make_hooks, new_sandbox_awb

USER = "ops-lead"
PASSWORD = "correct-horse-battery"  # 21 characters
WEBHOOK_SECRET = "wh_" + "s" * 40
APP_DIR = Path(__file__).resolve().parents[1] / "app"


def _cfg(**kw) -> Settings:
    base = {"console_user": USER, "console_password": PASSWORD, "poll_interval_s": 3600}
    base.update(kw)
    return Settings(_env_file=None, **base)


def _basic(user: str = USER, password: str = PASSWORD) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


def _client(**kw) -> TestClient:
    return TestClient(create_app(_cfg(**kw)))


# ------------------------------------------------------------------ AC5: auth (C6.0)

PROTECTED_GETS = ["/api/console/me", "/", "/index.html", "/docs", "/openapi.json", "/redoc", "/_next/static/chunks/app.js",
                  "/api/console/x", "/api/console/conversations", "/api/console/metrics", "/api/demo/config",
                  "/favicon.ico", "/api/webhooks/tms/ndr"]


@pytest.mark.parametrize("path", PROTECTED_GETS)
def test_protected_paths_need_credentials(path):
    c = _client()
    r = c.get(path)
    assert r.status_code == 401, path
    assert r.json() == {"detail": "unauthorized"}
    assert r.headers["www-authenticate"] == 'Basic realm="dellivery-console", charset="UTF-8"'
    assert r.headers["cache-control"] == "no-store"


def test_console_route_401_without_and_200_with_credentials():
    c = _client()
    assert c.get("/api/console/conversations").status_code == 401
    r = c.get("/api/console/conversations", headers=_basic())
    assert r.status_code == 200 and "items" in r.json()
    assert c.get("/api/console/metrics", headers=_basic()).status_code == 200


def test_static_and_unknown_paths_with_credentials_are_plain_404():
    c = _client()
    for path in ("/", "/_next/static/chunks/app.js", "/api/console/x"):
        r = c.get(path, headers=_basic())
        assert r.status_code == 404, path


def test_api_docs_off_by_default_even_with_credentials():
    c = _client()
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(path).status_code == 401
        assert c.get(path, headers=_basic()).status_code == 404


def test_api_docs_when_enabled_are_behind_auth():
    c = _client(enable_api_docs=True)
    assert c.get("/openapi.json").status_code == 401
    assert c.get("/docs").status_code == 401
    assert c.get("/openapi.json", headers=_basic()).status_code == 200
    assert c.get("/docs", headers=_basic()).status_code == 200


@pytest.mark.parametrize("user, password, why", [
    ("", PASSWORD, "no user"),
    (USER, "", "no password"),
    (USER, "123456789", "9 characters"),
    (USER, "x" * 11, "11 characters"),
    ("", "", "nothing set"),
])
def test_unconfigured_auth_fails_closed_with_503(user, password, why):
    c = _client(console_user=user, console_password=password)
    for path in ("/api/console/conversations", "/", "/docs", "/api/console/x"):
        r = c.get(path, headers=_basic(user or "u", password or "p"))
        assert r.status_code == 503, (why, path)
        assert r.json() == {"detail": "console_auth_not_configured"}
        assert "www-authenticate" not in r.headers
    body = c.get("/health").json()
    assert body["console_auth"] is False


def test_twelve_character_password_is_enough():
    c = _client(console_password="x" * 12)
    assert c.get("/health").json()["console_auth"] is True
    assert c.get("/api/console/conversations", headers=_basic(USER, "x" * 12)).status_code == 200


def test_auth_defaults_are_unset():
    cfg = Settings(_env_file=None)
    assert cfg.console_user == "" and cfg.console_password == ""
    assert cfg.auth_fail_max == 10 and cfg.auth_fail_window_s == 60.0 and cfg.auth_trusted_proxy_hops == 0
    assert cfg.enable_api_docs is False and cfg.cors_origins == ""


def test_env_names_are_read(monkeypatch):
    monkeypatch.setenv("CONSOLE_USER", "a")
    monkeypatch.setenv("CONSOLE_PASSWORD", "b" * 12)
    monkeypatch.setenv("AUTH_FAIL_MAX", "3")
    monkeypatch.setenv("AUTH_TRUSTED_PROXY_HOPS", "1")
    monkeypatch.setenv("ENABLE_API_DOCS", "true")
    cfg = Settings(_env_file=None)
    assert (cfg.console_user, cfg.console_password, cfg.auth_fail_max, cfg.auth_trusted_proxy_hops,
            cfg.enable_api_docs) == ("a", "b" * 12, 3, 1, True)


@pytest.mark.parametrize("header", [
    "Basic " + base64.b64encode(f"{USER}:wrong-password-xx".encode()).decode(),
    "Basic " + base64.b64encode(f"other:{PASSWORD}".encode()).decode(),
    "Basic " + base64.b64encode(f"{USER}{PASSWORD}".encode()).decode(),  # no colon
    "Basic !!!not-base64!!!",
    "Bearer " + PASSWORD,
    "Basic ",
    "Basic " + "A" * 5000,
])
def test_wrong_or_malformed_credentials_are_401(header):
    r = _client().get("/api/console/conversations", headers={"Authorization": header})
    assert r.status_code == 401 and r.json() == {"detail": "unauthorized"}
    assert "www-authenticate" in r.headers


def test_password_containing_colons_and_unicode():
    pw = "pa:ss:wörd-12345"
    c = _client(console_password=pw)
    assert c.get("/api/console/conversations", headers=_basic(USER, pw)).status_code == 200


def test_credentials_are_never_echoed():
    r = _client().get("/api/console/conversations", headers=_basic(USER, "wrong-password-xx"))
    assert "wrong-password" not in r.text and PASSWORD not in r.text and USER not in r.text


def test_me_returns_the_authenticated_user():
    """C6.11 (F-03): the same name takeover and send record; behind auth like every console route."""
    c = _client()
    r = c.get("/api/console/me", headers=_basic())
    assert r.status_code == 200 and r.json() == {"user": USER}
    assert c.get("/api/console/me").status_code == 401
    assert c.get("/api/console/me", headers=_basic(USER, "wrong-password-xx")).status_code == 401
    assert _client(console_password="short").get("/api/console/me", headers=_basic()).status_code == 503


def test_middleware_sets_console_user_for_the_routes():
    """The takeover route records the authenticated name (C6.0: the user name is the ops identity)."""
    c = _client()
    r = c.post(f"/api/console/conversations/{uuid.uuid4()}/takeover", content="{}",
               headers={**_basic(), "X-Console": "1", "Content-Type": "application/json"})
    assert r.status_code == 404 and r.json() == {"detail": "conversation_not_found"}  # authenticated, then the route ran


def test_a_forged_state_from_the_client_cannot_authenticate():
    """Only the middleware sets console_user: nothing a request carries can pre-set it."""
    c = _client()
    assert c.get("/api/console/conversations", headers={"X-Test-User": "ops", "Console-User": "ops"}).status_code == 401


def test_path_tricks_are_not_allow_listed():
    for path in ("/api/eval/../console/conversations", "/api/eval/./x", "/api/eval//x", "/health/",
                 "/api/eval\\..\\console", "/healthz", "/api/evalx", "/api/webhooks/tms/../../console/x"):
        assert is_open(path, "GET", webhook_mounted=True) is False, path
    assert is_open("/health", "POST", webhook_mounted=False) is False
    assert is_open("/health", "HEAD", webhook_mounted=False) is True
    assert is_open("/api/eval/conversations", "POST", webhook_mounted=False) is True
    assert is_open("/api/webhooks/tms/ndr", "POST", webhook_mounted=False) is False
    assert is_open("/api/webhooks/tms/ndr", "POST", webhook_mounted=True) is True
    c = _client()
    assert c.get("/api/eval/../console/conversations").status_code == 401


def test_auth_is_pure_asgi_never_base_http_middleware():
    """BaseHTTPMiddleware buffers streaming bodies and would hold back the SSE stream."""
    from starlette.middleware.base import BaseHTTPMiddleware

    app = create_app(_cfg(cors_origins="https://ops.example.com"))
    classes = [m.cls for m in app.user_middleware]
    assert ConsoleAuthMiddleware in classes and SecurityHeadersMiddleware in classes
    for cls in classes:
        assert not (isinstance(cls, type) and issubclass(cls, BaseHTTPMiddleware)), cls


def test_sse_stream_is_reachable_with_credentials():
    """Smoke: the stream answers through the real auth middleware (the live, unbuffered delivery
    tests in test_api_console.py run through the same middleware)."""
    c = _client()
    assert c.get("/api/console/stream").status_code == 401
    r = c.get("/api/console/changes?after=m0-e0", headers=_basic())
    assert r.status_code == 200


# ------------------------------------------------------------------ AC5: failure limiter (R-06)

def _fail(c, n, headers=None):
    return [c.get("/api/console/conversations", headers={**_basic(USER, "wrong-password-xx"), **(headers or {})}).status_code
            for _ in range(n)]


def test_eleventh_failure_from_one_ip_is_429():
    c = _client()
    assert _fail(c, 10) == [401] * 10
    r = c.get("/api/console/conversations", headers=_basic(USER, "wrong-password-xx"))
    assert r.status_code == 429 and r.json() == {"detail": "too_many_auth_failures"}
    assert 1 <= int(r.headers["retry-after"]) <= 60
    # R-05 M2: the right password still gets in while the IP is over the limit
    assert c.get("/api/console/conversations", headers=_basic()).status_code == 200
    # ... wrong, malformed or missing credentials keep getting 429
    assert c.get("/api/console/conversations", headers=_basic(USER, "wrong-password-xx")).status_code == 429
    assert c.get("/api/console/conversations", headers=_basic("intruder", PASSWORD)).status_code == 429
    assert c.get("/api/console/conversations", headers={"Authorization": "Basic !!!"}).status_code == 429
    assert c.get("/api/console/conversations").status_code == 429
    # the allow-list is never limited
    assert c.get("/health").status_code == 200


def test_blocked_ip_does_not_extend_its_window_and_lets_the_right_password_through():
    """R-05 M2: while blocked, wrong guesses are refused without being counted again, so the
    window still ends on time; the right password is never refused for the IP's failures."""
    t = [1000.0]
    c = TestClient(create_app(_cfg()))
    c.get("/health")  # builds the middleware stack
    mw = _auth_middleware(c.app)
    mw.limiter.clock = lambda: t[0]
    assert _fail(c, 10) == [401] * 10
    t[0] += 30
    assert _fail(c, 5) == [429] * 5
    assert c.get("/api/console/me", headers=_basic()).status_code == 200
    t[0] += 30.5  # 60 s after the first failure: the window is over despite the 429s in it
    assert _fail(c, 1) == [401]


def test_shared_proxy_hop_cannot_lock_out_the_ops_user():
    """Bots and the ops user behind one shared rightmost X-Forwarded-For hop (a misconfigured
    AUTH_TRUSTED_PROXY_HOPS): the bots get 429, the ops user still signs in."""
    c = _client(auth_trusted_proxy_hops=1)
    shared = {"X-Forwarded-For": "203.0.113.9"}
    assert _fail(c, 12, shared)[-1] == 429
    assert c.get("/api/console/conversations", headers={**_basic(), **shared}).status_code == 200


def _auth_middleware(app):
    """The ConsoleAuthMiddleware instance of a built app (the stack is built on first request)."""
    node = app.middleware_stack
    while node is not None and not isinstance(node, ConsoleAuthMiddleware):
        node = getattr(node, "app", None)
    assert node is not None
    return node


def _xff_logs(caplog):
    return [r.getMessage() for r in caplog.records if "xff_shape" in r.getMessage()]


def test_forwarded_for_shape_is_logged_once_without_addresses(caplog):
    """R-05 M2 diagnostic: the first request with X-Forwarded-For logs the entry count and
    whether the chosen entry repeats elsewhere, once per process, never an address."""
    caplog.set_level(logging.INFO, logger="app.api.auth")
    c = _client(auth_trusted_proxy_hops=1)
    c.get("/health")  # no header: nothing logged yet
    assert _xff_logs(caplog) == []
    c.get("/health", headers={"X-Forwarded-For": "198.51.100.23, 10.44.0.17"})
    c.get("/health", headers={"X-Forwarded-For": "192.0.2.1"})
    msgs = _xff_logs(caplog)
    assert msgs == ["auth xff_shape entries=2 trusted_hops=1 chosen_equals_other=False"]
    for ip in ("198.51.100.23", "10.44.0.17", "192.0.2.1", "198", "10.44"):
        assert ip not in caplog.text


def test_forwarded_shape_reports_a_repeated_chosen_entry():
    def scope(xff):
        return {"headers": [(b"x-forwarded-for", xff.encode())], "client": ("127.0.0.1", 1)}

    assert auth_mod.forwarded_shape({"headers": []}, 1) is None
    assert auth_mod.forwarded_shape(scope("1.1.1.1, 2.2.2.2"), 1) == (2, False)
    assert auth_mod.forwarded_shape(scope("2.2.2.2, 1.1.1.1, 2.2.2.2"), 1) == (3, True)
    assert auth_mod.forwarded_shape(scope("2.2.2.2, 1.1.1.1, 2.2.2.2"), 2) == (3, False)
    assert auth_mod.forwarded_shape(scope("1.1.1.1"), 2) == (1, False)  # fewer entries than hops
    assert auth_mod.forwarded_shape(scope("1.1.1.1, 1.1.1.1"), 0) == (2, False)  # hops 0: peer used


def test_missing_credentials_are_not_counted():
    """A browser's first request (no Authorization yet) is a 401 but not a guess."""
    c = _client()
    for _ in range(25):
        assert c.get("/api/console/conversations").status_code == 401
    assert c.get("/api/console/conversations", headers=_basic()).status_code == 200


def test_window_expires():
    t = [1000.0]
    lim = auth_mod.AuthFailureLimiter(3, 60.0, clock=lambda: t[0])
    for _ in range(3):
        lim.record("1.2.3.4")
    assert lim.retry_after("1.2.3.4") == 60
    assert lim.retry_after("5.6.7.8") == 0
    t[0] += 59.2
    assert lim.retry_after("1.2.3.4") == 1
    t[0] += 1.0
    assert lim.retry_after("1.2.3.4") == 0


def test_limiter_memory_is_bounded(monkeypatch):
    monkeypatch.setattr(auth_mod, "MAX_TRACKED_IPS", 50)
    lim = auth_mod.AuthFailureLimiter(3, 60.0)
    for i in range(500):
        lim.record(f"10.0.{i // 256}.{i % 256}")
    assert len(lim._fails) <= 50


def test_client_ip_rules():
    scope = {"client": ("10.1.2.3", 5000), "headers": [(b"x-forwarded-for", b"6.6.6.6, 203.0.113.9")]}
    assert client_ip(scope, 0) == "10.1.2.3"  # direct: the socket peer
    assert client_ip(scope, 1) == "203.0.113.9"  # behind one proxy: the entry it appended
    assert client_ip(scope, 2) == "6.6.6.6"
    assert client_ip(scope, 3) == "10.1.2.3"  # fewer entries than hops: not via the proxy
    assert client_ip({"client": None, "headers": []}, 0) == "unknown"
    two_headers = {"client": ("10.0.0.1", 1), "headers": [(b"x-forwarded-for", b"1.1.1.1"), (b"x-forwarded-for", b"2.2.2.2")]}
    assert client_ip(two_headers, 1) == "2.2.2.2"


def test_behind_a_proxy_a_forged_forwarded_for_does_not_escape_the_limit():
    c = _client(auth_trusted_proxy_hops=1)
    real = "198.51.100.7"
    codes = [c.get("/api/console/conversations", headers={**_basic(USER, "wrong-password-xx"),
                                                          "X-Forwarded-For": f"{i}.{i}.{i}.{i}, {real}"}).status_code
             for i in range(1, 12)]
    assert codes == [401] * 10 + [429]
    # another client behind the same proxy is unaffected
    other = c.get("/api/console/conversations", headers={**_basic(), "X-Forwarded-For": "192.0.2.44"})
    assert other.status_code == 200


# ------------------------------------------------------------------ AC5 / AC2: open paths

def test_health_and_eval_hooks_need_no_credentials(monkeypatch):
    c = _client(enable_eval_hooks=False)
    assert c.get("/health").status_code == 200
    r = c.head("/health")  # R-05 L1: HEAD is served, not 405
    assert r.status_code == 200 and r.content == b""
    assert c.post("/health").status_code == 401  # only GET/HEAD are open
    # hooks off: the routes say 404 themselves (not 401), so the hooks are not behind auth
    assert c.post("/api/eval/conversations", json={"awb": "X", "tms_api_key": "k"}).status_code == 404
    c_on = _client(enable_eval_hooks=True)
    r = c_on.post("/api/eval/conversations", content=b"{}", headers={"Content-Type": "application/json"})
    assert r.status_code == 422  # reached the route with no credentials
    r = c_on.post(f"/api/eval/conversations/{uuid.uuid4()}/messages", json={"text": "hi"})
    assert r.status_code == 404 and "www-authenticate" not in r.headers


def test_eval_hooks_stay_open_when_console_auth_is_unconfigured(mock_tms, monkeypatch):
    """The organisers' hooks never depend on the console credentials being set."""
    srv, http = mock_tms
    from app.config import get_settings as gs
    from tests.conftest import scale_settings

    scale_settings(monkeypatch, console_user="", console_password="")
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None))
    key = http.post("/v1/sandbox/tenants", json={"name": "sec"}).json()["api_key"]
    awb = new_sandbox_awb(http, key)
    r = api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
    assert r.status_code == 200 and set(r.json()) == {"conversation_id", "messages"}
    assert api.get("/api/console/conversations").status_code == 503
    assert gs().console_password == ""


def _route_methods(app):
    from fastapi.routing import APIRoute
    from starlette.routing import Route

    out = []
    for r in app.routes:
        if isinstance(r, (APIRoute, Route)):
            path = re.sub(r"\{[^}]+\}", "x", r.path)
            for m in sorted(r.methods or {"GET"}):
                out.append((m, path, r.path))
    return out


# The allow-list, exactly: (method, route path). A new open route must be added here on purpose.
EXPECTED_OPEN = {
    ("GET", "/health"), ("HEAD", "/health"),
    ("POST", "/api/eval/conversations"), ("POST", "/api/eval/conversations/{conversation_id}/messages"),
    ("POST", "/api/webhooks/tms/ndr"), ("POST", "/api/webhooks/tms/{secret}/ndr"),
}


def test_every_route_is_protected_or_explicitly_allow_listed():
    """Builds the fullest app (hooks, webhook, docs on) and calls every route without credentials:
    each one is either on EXPECTED_OPEN or answers 401 from the middleware."""
    cfg = _cfg(enable_eval_hooks=True, webhook_secret=WEBHOOK_SECRET, enable_api_docs=True,
               enable_demo=True, tms_api_key="demo-key")  # B-11: the demo routes are enumerated too
    app = create_app(cfg)
    c = TestClient(app)
    seen_open = set()
    routes = _route_methods(app)
    assert len(routes) >= 15
    for method, path, template in routes:
        r = c.request(method, path)
        if r.status_code == 401 and (method == "HEAD" or r.json() == {"detail": "unauthorized"}):
            assert (method, template) not in EXPECTED_OPEN, (method, template)
            continue
        assert (method, template) in EXPECTED_OPEN, f"{method} {template} is reachable without credentials ({r.status_code})"
        seen_open.add((method, template))
    # every allow-listed route that exists in this app was actually reachable
    existing = {(m, t) for m, _, t in routes}
    assert seen_open == EXPECTED_OPEN & existing
    assert {("POST", "/api/eval/conversations"), ("GET", "/health")} <= seen_open
    assert ("GET", "/api/console/me") in existing and ("GET", "/api/console/me") not in seen_open
    assert ("POST", "/api/demo/conversations/{conversation_id}/remind") in existing


def test_webhook_prefix_needs_credentials_when_unmounted():
    c = _client(webhook_secret="")
    assert c.post(f"/api/webhooks/tms/{WEBHOOK_SECRET}/ndr", json={}).status_code == 401
    assert c.post("/api/webhooks/tms/ndr", json={}).status_code == 401


# ------------------------------------------------------------------ AC4: CORS

def test_cors_unset_sends_no_allow_origin():
    c = _client()
    r = c.get("/health", headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in r.headers
    pre = c.options("/api/console/conversations", headers={"Origin": "https://evil.example.com",
                                                           "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in pre.headers
    r = c.post("/api/eval/conversations", json={}, headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in r.headers


def test_cors_wildcard_is_ignored():
    c = _client(cors_origins="*")
    r = c.get("/health", headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in r.headers


def test_cors_listed_origin_without_credentials():
    c = _client(cors_origins="https://ops.example.com, *")
    r = c.get("/health", headers={"Origin": "https://ops.example.com"})
    assert r.headers["access-control-allow-origin"] == "https://ops.example.com"
    assert "access-control-allow-credentials" not in r.headers
    pre = c.options("/api/console/conversations", headers={"Origin": "https://ops.example.com",
                                                           "Access-Control-Request-Method": "POST",
                                                           "Access-Control-Request-Headers": "x-console"})
    assert pre.headers.get("access-control-allow-origin") == "https://ops.example.com"
    assert "access-control-allow-credentials" not in pre.headers
    assert "access-control-allow-origin" not in c.get("/health", headers={"Origin": "https://evil.example.com"}).headers


# ------------------------------------------------------------------ security headers

def test_security_headers_on_every_response():
    c = _client()
    for r in (c.get("/health"), c.get("/api/console/conversations"), c.get("/api/console/conversations", headers=_basic())):
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["referrer-policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert "strict-transport-security" not in r.headers  # plain http
        assert "microphone=(self)" in r.headers["permissions-policy"]  # F-06 browser voice (R-00c F12)
        assert "microphone=()" not in r.headers["permissions-policy"]
    https = TestClient(create_app(_cfg()), base_url="https://testserver")
    assert https.get("/health").headers["strict-transport-security"].startswith("max-age=")


def test_api_responses_are_not_cached():
    c = _client()
    assert c.get("/api/console/conversations", headers=_basic()).headers["cache-control"] == "no-store"
    assert "no-store" not in c.get("/health").headers.get("cache-control", "")


# ------------------------------------------------------------------ AC6: webhook secret

def _ndr(awb=None):
    return {"ndr_id": f"NDR-{uuid.uuid4().hex[:8]}", "awb": awb or f"DLVWH{uuid.uuid4().hex[:8].upper()}",
            "brand": "Wakefit", "reason_code": "CUSTOMER_NOT_REACHABLE", "courier_remark": "", "attempt_no": 1,
            "attempted_at": "2026-12-21T08:40:42.054Z", "payment_mode": "COD", "cod_amount": 399,
            "customer": {"name": "N", "phone": "9876543210", "preferred_language": "en"},
            "address": {"line1": "L1", "city": "Mumbai", "pincode": "400001"}, "items": []}


def _shipments(awb):
    with session_scope() as s:
        return s.exec(select(Shipment).where(Shipment.awb == awb)).all()


def test_webhook_secret_path_accepts():
    c = _client(webhook_secret=WEBHOOK_SECRET)
    ev = _ndr()
    r = c.post(f"/api/webhooks/tms/{WEBHOOK_SECRET}/ndr", json={"event": "ndr.created", "data": ev})
    assert r.status_code == 200 and r.json() == {"ok": True, "awb": ev["awb"], "new": True}
    sh = _shipments(ev["awb"])
    assert len(sh) == 1 and sh[0].tenant == key_fingerprint("default")
    again = c.post(f"/api/webhooks/tms/{WEBHOOK_SECRET}/ndr", json=ev)
    assert again.json()["new"] is False and len(_shipments(ev["awb"])) == 1


def test_webhook_secret_header_accepts():
    c = _client(webhook_secret=WEBHOOK_SECRET)
    ev = _ndr()
    r = c.post("/api/webhooks/tms/ndr", json=ev, headers={"X-Webhook-Secret": WEBHOOK_SECRET})
    assert r.status_code == 200 and r.json()["awb"] == ev["awb"]


@pytest.mark.parametrize("how", ["no header", "wrong header", "wrong path", "prefix of secret", "case changed"])
def test_webhook_wrong_or_missing_secret_is_404(how):
    c = _client(webhook_secret=WEBHOOK_SECRET)
    ev = _ndr()
    if how == "no header":
        r = c.post("/api/webhooks/tms/ndr", json=ev)
    elif how == "wrong header":
        r = c.post("/api/webhooks/tms/ndr", json=ev, headers={"X-Webhook-Secret": "nope" * 8})
    elif how == "wrong path":
        r = c.post("/api/webhooks/tms/" + "n" * 43 + "/ndr", json=ev)
    elif how == "prefix of secret":
        r = c.post(f"/api/webhooks/tms/{WEBHOOK_SECRET[:-1]}/ndr", json=ev)
    else:
        r = c.post(f"/api/webhooks/tms/{WEBHOOK_SECRET.upper()}/ndr", json=ev)
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
    assert _shipments(ev["awb"]) == []


def test_webhook_checks_the_secret_before_reading_the_body():
    c = _client(webhook_secret=WEBHOOK_SECRET)
    r = c.post("/api/webhooks/tms/ndr", content=b"{not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 404  # not a 422 that would reveal the route
    r = c.post(f"/api/webhooks/tms/{WEBHOOK_SECRET}/ndr", content=b"{not json 9876543210",
               headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and r.json() == {"detail": "invalid_payload"}  # input never echoed
    r = c.post(f"/api/webhooks/tms/{WEBHOOK_SECRET}/ndr", json=[1, 2])
    assert r.status_code == 422
    r = c.post(f"/api/webhooks/tms/{WEBHOOK_SECRET}/ndr", content=b"x" * (300 * 1024))
    assert r.status_code == 413


@pytest.mark.parametrize("change", [
    None, {"awb": None}, {"awb": " "}, {"ndr_id": 7}, {"attempted_at": None}, {"attempted_at": "yesterday 9876543210"},
    {"attempt_no": "two"}, {"customer": "9876543210"}, {"cod_amount": "lots"}])
def test_webhook_event_that_is_not_an_ndr_is_422(change):
    c = _client(webhook_secret=WEBHOOK_SECRET)
    body = {} if change is None else {**_ndr(), **change}
    for sent in (body, {"event": "ndr.created", "data": body}):
        r = c.post(f"/api/webhooks/tms/{WEBHOOK_SECRET}/ndr", json=sent)
        assert r.status_code == 422 and r.json() == {"detail": "invalid_payload"}


def test_webhook_that_loses_the_insert_race_still_answers_200(monkeypatch):
    """The demo or a second delivery commits the same AWB between our lookup and our insert."""
    from sqlalchemy.exc import IntegrityError

    from app.api import webhooks

    c = _client(webhook_secret=WEBHOOK_SECRET)
    ev, real, calls = _ndr(), webhooks.upsert_ndr, []

    def racing(session, tenant, raw, source):
        calls.append(source)
        if len(calls) == 1:
            with session_scope() as other:
                real(other, tenant, raw, source="demo")
            raise IntegrityError("insert", {}, Exception("unique"))
        return real(session, tenant, raw, source=source)

    monkeypatch.setattr(webhooks, "upsert_ndr", racing)
    r = c.post(f"/api/webhooks/tms/{WEBHOOK_SECRET}/ndr", json=ev)
    assert r.status_code == 200 and r.json()["new"] is False and len(_shipments(ev["awb"])) == 1


def test_webhook_store_failure_is_500_with_error_id_and_no_payload_in_logs(caplog, monkeypatch):
    c = _client(webhook_secret=WEBHOOK_SECRET)

    def boom(session, tenant, raw, source):
        raise RuntimeError(f"cannot store {raw['customer']['phone']}")

    monkeypatch.setattr(webhooks, "upsert_ndr", boom)
    with caplog.at_level(logging.INFO):
        r = c.post(f"/api/webhooks/tms/{WEBHOOK_SECRET}/ndr", json=_ndr())
    assert r.status_code == 500 and r.json()["detail"] == "internal_error"
    assert re.fullmatch(r"[a-f][0-9a-f]{11}", r.json()["error_id"])
    assert "9876543210" not in caplog.text and WEBHOOK_SECRET not in caplog.text


def test_webhook_secret_is_redacted_from_access_log_lines():
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d', (
        "1.2.3.4:5", "POST", f"/api/webhooks/tms/{WEBHOOK_SECRET}/ndr", "1.1", 200), None)
    webhooks.WebhookSecretRedactor().filter(rec)
    line = rec.getMessage()
    assert WEBHOOK_SECRET not in line and "/api/webhooks/tms/[REDACTED]/ndr" in line
    rec2 = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "%s", ("/api/webhooks/tms/ndr",), None)
    webhooks.WebhookSecretRedactor().filter(rec2)
    assert rec2.getMessage() == "/api/webhooks/tms/ndr"


def test_webhook_redactor_is_installed_on_handlers():
    h = logging.StreamHandler(io.StringIO())
    root = logging.getLogger()
    root.addHandler(h)
    try:
        webhooks.install_secret_redaction()
        assert any(isinstance(f, webhooks.WebhookSecretRedactor) for f in h.filters)
    finally:
        root.removeHandler(h)


# ------------------------------------------------------------------ AC1: handler-level PII filter

@pytest.fixture
def handler_output():
    """A real StreamHandler on the root logger with the filters installed the app's way; yields
    the stream. Levels opened to DEBUG for the test."""
    stream = io.StringIO()
    h = logging.StreamHandler(stream)
    h.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    old = root.level
    root.addHandler(h)
    root.setLevel(logging.DEBUG)
    install_log_filter()
    webhooks.install_secret_redaction()
    try:
        yield stream
    finally:
        root.removeHandler(h)
        root.setLevel(old)


def test_child_logger_record_is_masked_in_handler_output(handler_output):
    logging.getLogger("tms").warning("customer 9876543210 at pincode 560038 called")
    logging.getLogger("app.agent.x").info("phone=%s pin=%s", "+91 98765 43210", "411045")
    out = handler_output.getvalue()
    assert "9876543210" not in out and "560038" not in out and "98765 43210" not in out and "411045" not in out
    assert "[PHONE]" in out and "[NUM]" in out


def test_filter_is_on_root_and_uvicorn_handlers():
    from app.safety.pii import PiiLogFilter

    handlers = []
    for name in ("", "uvicorn", "uvicorn.access"):
        lg = logging.getLogger(name) if name else logging.getLogger()
        h = logging.StreamHandler(io.StringIO())
        lg.addHandler(h)
        handlers.append((lg, h))
    try:
        install_log_filter()
        for _, h in handlers:
            assert any(isinstance(f, PiiLogFilter) for f in h.filters)
    finally:
        for lg, h in handlers:
            lg.removeHandler(h)


# ------------------------------------------------------------------ error ids

def test_error_id_format_and_uniqueness():
    ids = [new_error_id() for _ in range(20000)]
    assert all(re.fullmatch(r"[a-f][0-9a-f]{11}", i) for i in ids)
    assert len(set(ids)) == len(ids)


def test_error_id_survives_the_real_log_filter(handler_output, monkeypatch):
    import app.errlog as errlog

    monkeypatch.setattr(errlog.secrets, "token_hex", lambda n: "528179246810")  # all digits: the old failure
    forced = new_error_id()
    assert re.fullmatch(r"[a-f]52817924681", forced)
    monkeypatch.undo()
    ids = [forced] + [new_error_id() for _ in range(2000)]
    log = logging.getLogger("app.writeback.outbox")
    for eid in ids:
        log.error("writeback unexpected error error_id=%s action=%s", eid, "reattempt")
    out = handler_output.getvalue()
    for eid in ids:
        assert f"error_id={eid} " in out, eid
    assert "[NUM]" not in out


# ------------------------------------------------------------------ AC3: reminder tick

def test_reminder_tick_is_scheduled_at_the_configured_interval():
    from apscheduler.schedulers.background import BackgroundScheduler

    sched = BackgroundScheduler()
    register_jobs(sched, _cfg(enable_eval_hooks=True, tick_interval_s=37))
    job = sched.get_job("tick")
    assert job is not None and job.trigger.interval.total_seconds() == 37


# ------------------------------------------------------------------ AC2: a full hook conversation

ADDRESS_TURNS = ("The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038",
                 "Yes, correct")


def test_full_hook_conversation_leaves_no_secrets_or_pii_in_handler_output(mock_tms, monkeypatch, handler_output):
    import app.agent.orchestrator as real

    srv, http = mock_tms
    api = make_hooks(monkeypatch, lambda k: TmsClient(k, http=http, limiter=RateLimiter(10**6), sleep=lambda s: None),
                     orchestrator=real)
    key = http.post("/v1/sandbox/tenants", json={"name": "sec-logs"}).json()["api_key"]
    awb = new_sandbox_awb(http, key, reason="ADDRESS_ISSUE")
    before = http.get(f"/v1/_debug/shipments/{awb}", params={"api_key": key}).json()
    r = api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
    assert r.status_code == 200
    cid = r.json()["conversation_id"]
    for text in ADDRESS_TURNS:
        r = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
        assert r.status_code == 200
    after = http.get(f"/v1/_debug/shipments/{awb}", params={"api_key": key}).json()
    assert "Shanti" in str(after) and "560038" in str(after)  # the address really went through the write path
    out = handler_output.getvalue()
    assert "eval" in out  # the hook log lines are in the captured output
    phone = str(before.get("customer", {}).get("phone") or "")
    secrets_ = [key, "Shanti", "SBI ATM", "560038", "Flat 302", "Sector 21", ADDRESS_TURNS[0]]
    if phone and len(phone) >= 10:
        secrets_.append(phone)
    for s in secrets_:
        assert s not in out, s


# ------------------------------------------------------------------ AC8: no logger takes message text / address

LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}
FORBIDDEN = {"text", "line1", "landmark", "address_line1", "address_landmark", "customer_phone", "phone", "body",
             "tms_api_key", "api_key", "password", "console_password", "webhook_secret"}


def _logger_receiver(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id in {"log", "logger", "logging", "_log", "_logger", "LOG"}
    if isinstance(node, ast.Attribute):
        return node.attr in {"log", "logger", "_log", "_logger"}
    if isinstance(node, ast.Call):  # logging.getLogger(...).info(...)
        return isinstance(node.func, ast.Attribute) and node.func.attr == "getLogger"
    return False


def _names_in(node: ast.AST):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in {"len", "type", "bool"}:
            continue
        if isinstance(sub, ast.Name):
            yield sub.id
        elif isinstance(sub, ast.Attribute):
            yield sub.attr


def _safe_args(call: ast.Call):
    """Arguments minus those wrapped in len()/type()/bool(), which carry no content."""
    for a in list(call.args) + [k.value for k in call.keywords]:
        if isinstance(a, ast.Call) and isinstance(a.func, ast.Name) and a.func.id in {"len", "type", "bool"}:
            continue
        yield a


def test_no_logger_call_takes_message_text_address_or_secrets():
    hits, calls = [], 0
    for path in sorted(APP_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in LOG_METHODS and _logger_receiver(node.func.value)):
                continue
            calls += 1
            for arg in _safe_args(node):
                bad = {n for n in _names_in(arg) if n in FORBIDDEN}
                if bad:
                    hits.append(f"{path.relative_to(APP_DIR)}:{node.lineno} {sorted(bad)}")
    assert calls >= 30, calls  # the scan really sees the app's logger calls
    assert not hits, "logger calls taking PII/secrets:\n" + "\n".join(hits)


def test_the_grep_check_catches_a_violation(tmp_path):
    """The AST check itself works: it flags a planted call."""
    src = "import logging\nlog = logging.getLogger('x')\ndef f(msg, addr):\n    log.info('got %s', msg.text)\n    log.info('n=%d', len(msg.text))\n"
    tree = ast.parse(src)
    flagged = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in LOG_METHODS \
                and _logger_receiver(node.func.value):
            if any(n in FORBIDDEN for a in _safe_args(node) for n in _names_in(a)):
                flagged.append(node.lineno)
    assert flagged == [4]


# ------------------------------------------------------------------ /health

def test_health_reports_the_commit(monkeypatch):
    """R-00c F9: Render's RENDER_GIT_COMMIT, 7 characters; "unknown" without it."""
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    assert _client().get("/health").json()["commit"] == "unknown"
    monkeypatch.setenv("RENDER_GIT_COMMIT", "eeb1273fd76414595eb045cbf11b4506087f9e25")
    assert _client().get("/health").json()["commit"] == "eeb1273"
    monkeypatch.setenv("RENDER_GIT_COMMIT", "  ")
    assert _client().get("/health").json()["commit"] == "unknown"


def test_health_commit_never_reads_git(monkeypatch):
    import builtins

    import app.main as m

    real_open = builtins.open

    def guarded(file, *a, **k):
        assert ".git" not in str(file), file
        return real_open(file, *a, **k)

    monkeypatch.setattr(builtins, "open", guarded)
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    assert m.build_commit() == "unknown"


def test_health_reports_console_auth_and_webhook():
    body = _client().get("/health").json()
    assert body["console_auth"] is True and body["webhook"] is False
    body = _client(webhook_secret=WEBHOOK_SECRET).get("/health").json()
    assert body["webhook"] is True
    assert WEBHOOK_SECRET not in str(body) and PASSWORD not in str(body)

