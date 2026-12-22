"""Console identity and the HTTP safety middleware (CONTRACTS C6.0, B-08).

`ConsoleAuthMiddleware` is one deny-by-default **pure ASGI** middleware (never
`BaseHTTPMiddleware`, which buffers streaming bodies and would hold back the SSE stream). Every
request needs valid HTTP Basic credentials except the allow-list in `is_open`: `GET|HEAD /health`,
everything under `/api/eval/` (the organisers call the hooks with no credentials; the routes are
404 unless ENABLE_EVAL_HOOKS) and, only while the webhook router is mounted, everything under
`/api/webhooks/tms/` (it checks its own secret). Unknown paths, the static console, the API docs
and `/api/console/*` are all covered. On success the user name goes to
`request.state.console_user`, which `console_user` (the routes' dependency) reads.

Fail closed: with `CONSOLE_USER` empty, or `CONSOLE_PASSWORD` empty or shorter than
`CONSOLE_PASSWORD_MIN`, every protected path answers 503 `console_auth_not_configured`.

`SecurityHeadersMiddleware` (also pure ASGI) adds conservative security headers to every
response the app sends, the auth rejections included.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import math
import posixpath
import secrets
import threading
import time
from collections import deque

from fastapi import HTTPException, Request

log = logging.getLogger(__name__)

WWW_AUTHENTICATE = 'Basic realm="dellivery-console", charset="UTF-8"'
CONSOLE_PASSWORD_MIN = 12
MAX_AUTH_HEADER = 2048  # longer Authorization values are rejected without decoding
MAX_TRACKED_IPS = 10_000  # bound on the failure limiter's memory

OPEN_PATHS = frozenset({"/health"})  # GET / HEAD only
OPEN_PATH_METHODS = frozenset({"GET", "HEAD"})
EVAL_PREFIX = "/api/eval/"
WEBHOOK_PREFIX = "/api/webhooks/tms/"


def console_user(request: Request) -> str:
    """The authenticated ops user name (an ops label, never customer PII). 401 if missing."""
    user = getattr(request.state, "console_user", None)
    if not isinstance(user, str) or not user:
        raise HTTPException(status_code=401, detail="unauthorized", headers={"WWW-Authenticate": WWW_AUTHENTICATE})
    return user


def auth_configured(cfg) -> bool:
    """C6.0: both set, and the password at least CONSOLE_PASSWORD_MIN characters."""
    return bool(cfg.console_user) and len(cfg.console_password or "") >= CONSOLE_PASSWORD_MIN


def _canonical(path: str) -> bool:
    """True when `path` has no `.`/`..` segments, empty segments or backslashes. Only a canonical
    path can be allow-listed, so `/api/eval/../../index.html` never reaches a static mount open."""
    if "\\" in path or "//" in path or "\x00" in path:
        return False
    trimmed = path[:-1] if path.endswith("/") and len(path) > 1 else path
    return posixpath.normpath(trimmed) == trimmed


def is_open(path: str, method: str, *, webhook_mounted: bool) -> bool:
    """The allow-list (C6.0). Everything else needs console credentials."""
    if not _canonical(path):
        return False
    if path in OPEN_PATHS:
        return method in OPEN_PATH_METHODS
    if path.startswith(EVAL_PREFIX):
        return True
    if webhook_mounted and path.startswith(WEBHOOK_PREFIX):
        return True
    return False


def _digest(s: str) -> bytes:
    return hashlib.sha256(s.encode("utf-8")).digest()


def credentials_match(cfg, user: str, password: str) -> bool:
    """Constant-time compare of both parts (hashed first, so lengths don't leak either)."""
    ok_user = secrets.compare_digest(_digest(user), _digest(cfg.console_user))
    ok_pass = secrets.compare_digest(_digest(password), _digest(cfg.console_password))
    return bool(ok_user & ok_pass)


def parse_basic(value: bytes | None) -> tuple[str, str] | None:
    """(user, password) from an `Authorization: Basic ...` value, or None when absent/malformed."""
    if not value or len(value) > MAX_AUTH_HEADER:
        return None
    try:
        scheme, _, token = value.decode("latin-1").strip().partition(" ")
        if scheme.lower() != "basic" or not token:
            return None
        decoded = base64.b64decode(token.strip(), validate=True).decode("utf-8")
    except (UnicodeDecodeError, binascii.Error, ValueError):
        return None
    user, sep, password = decoded.partition(":")
    if not sep:
        return None
    return user, password


def _forwarded_entries(scope) -> list[str]:
    values = [v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"x-forwarded-for"]
    return [e.strip() for e in ",".join(values).split(",") if e.strip()]


def forwarded_shape(scope, trusted_hops: int) -> tuple[int, bool] | None:
    """R-05 M2 diagnostic: (number of `X-Forwarded-For` entries, whether the entry
    `AUTH_TRUSTED_PROXY_HOPS` picks equals any other entry). None without the header. Never
    returns an address, so it is safe to log."""
    entries = _forwarded_entries(scope)
    if not entries:
        return None
    if trusted_hops <= 0 or len(entries) < trusted_hops:
        return len(entries), False
    i = len(entries) - trusted_hops
    return len(entries), any(e == entries[i] for j, e in enumerate(entries) if j != i)


def client_ip(scope, trusted_hops: int) -> str:
    """The address the auth-failure limiter counts against.

    0 hops: the socket peer as the ASGI server reports it. N >= 1: the N-th `X-Forwarded-For`
    entry from the right, i.e. the address our N-th trusted proxy saw connecting. Entries left of
    it are chosen by the client and never trusted. With fewer entries than hops (a request that
    did not come through the proxy), the socket peer.
    """
    peer = (scope.get("client") or ("unknown", 0))[0] or "unknown"
    if trusted_hops <= 0:
        return peer
    entries = _forwarded_entries(scope)
    if len(entries) >= trusted_hops:
        return entries[-trusted_hops][:64]
    return peer


class AuthFailureLimiter:
    """At most `max_failures` failed credential checks per IP per `window_s` (in memory, per
    process, D2). Thread-safe; memory bounded by MAX_TRACKED_IPS."""

    def __init__(self, max_failures: int, window_s: float, clock=time.monotonic):
        self.max_failures = max_failures
        self.window_s = window_s
        self.clock = clock
        self._fails: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _prune(self, q: deque, now: float) -> None:
        while q and now - q[0] >= self.window_s:
            q.popleft()

    def retry_after(self, ip: str) -> int:
        """Seconds until `ip` may try again; 0 when it is not blocked."""
        if self.max_failures <= 0:
            return 0
        with self._lock:
            q = self._fails.get(ip)
            if not q:
                return 0
            now = self.clock()
            self._prune(q, now)
            if len(q) < self.max_failures:
                if not q:
                    self._fails.pop(ip, None)
                return 0
            return max(1, math.ceil(self.window_s - (now - q[0])))

    def record(self, ip: str) -> None:
        with self._lock:
            now = self.clock()
            if ip not in self._fails and len(self._fails) >= MAX_TRACKED_IPS:
                for k in [k for k, q in self._fails.items() if not q or now - q[-1] >= self.window_s]:
                    del self._fails[k]
                if len(self._fails) >= MAX_TRACKED_IPS:  # still full: forget the oldest entry
                    del self._fails[next(iter(self._fails))]
            q = self._fails.setdefault(ip, deque())
            self._prune(q, now)
            q.append(now)


async def _send_json(send, status: int, detail: str, headers: list[tuple[bytes, bytes]] = ()) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"), *headers]})
    await send({"type": "http.response.body", "body": body})


class ConsoleAuthMiddleware:
    """Deny-by-default HTTP Basic auth for everything outside the allow-list (C6.0)."""

    def __init__(self, app, settings, webhook_mounted: bool = False, clock=time.monotonic):
        self.app = app
        self.settings = settings
        self.webhook_mounted = webhook_mounted
        self.limiter = AuthFailureLimiter(settings.auth_fail_max, settings.auth_fail_window_s, clock=clock)
        self._xff_logged = False  # R-05 M2: the one-time X-Forwarded-For shape log

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        method = scope.get("method", "GET") if kind == "http" else "GET"
        if not self._xff_logged:
            self._log_forwarded_shape(scope)
        state = scope.setdefault("state", {})
        state.pop("console_user", None)  # only this middleware ever sets it
        if is_open(scope.get("path", ""), method, webhook_mounted=self.webhook_mounted):
            return await self.app(scope, receive, send)
        status, detail, extra = self._check(scope)
        if status is None:
            state["console_user"] = detail
            return await self.app(scope, receive, send)
        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await _send_json(send, status, detail, extra)

    def _log_forwarded_shape(self, scope) -> None:
        """R-05 M2: once per process, on the first request carrying `X-Forwarded-For`, log at INFO
        how many entries it had and whether the entry AUTH_TRUSTED_PROXY_HOPS picks is repeated
        elsewhere in it. Counts and a boolean only: never an address (docs/DEPLOY.md)."""
        try:
            shape = forwarded_shape(scope, self.settings.auth_trusted_proxy_hops)
        except Exception:  # noqa: BLE001  (a diagnostic must never fail a request)
            self._xff_logged = True
            return
        if shape is None:
            return
        self._xff_logged = True
        entries, dup = shape
        log.info("auth xff_shape entries=%d trusted_hops=%d chosen_equals_other=%s",
                 entries, self.settings.auth_trusted_proxy_hops, dup)

    def _check(self, scope):
        """(None, user, []) when authenticated, else (status, detail, extra headers).

        R-05 M2: a correct credential is let through even while its IP is over the failure limit,
        so a shared proxy hop can never lock the ops user out; passwords are at least
        CONSOLE_PASSWORD_MIN characters, so guessing stays infeasible. A blocked IP gets 429 for
        anything else (no credentials or wrong ones), and those are not counted again."""
        cfg = self.settings
        if not auth_configured(cfg):
            return 503, "console_auth_not_configured", []
        header = None
        for k, v in scope.get("headers", []):
            if k == b"authorization":
                header = v
                break
        creds = parse_basic(header) if header is not None else None
        if creds is not None and credentials_match(cfg, *creds):
            return None, creds[0], []
        ip = client_ip(scope, cfg.auth_trusted_proxy_hops)
        wait = self.limiter.retry_after(ip)
        if wait:
            return 429, "too_many_auth_failures", [(b"retry-after", str(wait).encode())]
        unauthorized = (401, "unauthorized", [(b"www-authenticate", WWW_AUTHENTICATE.encode())])
        if header is None:
            # No credentials at all: the browser's first request before its login prompt. Not a
            # guess, so it is not counted (a page load must not use up the ops user's budget).
            return unauthorized
        self.limiter.record(ip)
        return unauthorized


SECURITY_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    # Restricts framing, <base> and plugins only: no script-src, so the static export's inline
    # scripts keep working.
    (b"content-security-policy", b"frame-ancestors 'none'; base-uri 'self'; object-src 'none'"),
    # The microphone stays allowed for our own origin: the browser voice (F-06) uses it. Never
    # `microphone=()` (R-00c F12).
    (b"permissions-policy", b"microphone=(self), camera=(), geolocation=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
)
HSTS = (b"strict-transport-security", b"max-age=31536000")


class SecurityHeadersMiddleware:
    """Adds SECURITY_HEADERS (and HSTS over https) to every HTTP response, without overriding a
    header the route set; `/api/*` responses without a Cache-Control get `no-store`. Pure ASGI:
    the response body passes through untouched (streams are never buffered)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        https = scope.get("scheme") == "https"
        api = scope.get("path", "").startswith("/api/")

        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in headers}
                extra = list(SECURITY_HEADERS) + ([HSTS] if https else [])
                if api:
                    extra.append((b"cache-control", b"no-store"))
                headers.extend((k, v) for k, v in extra if k not in present)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, wrapped)
