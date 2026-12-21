"""Resilient client for the Dellivery TMS. Transport only: paths, headers and fields live in adapter.py.

- Sliding-window rate limiter shared by every client using the same key
  (the TMS allows 30 requests/min per key; we stay a little under).
- Retries 5xx, 408, 429 and network errors with exponential backoff + full jitter,
  honouring Retry-After.
- Other 4xx are not retried: they are real answers. The raised TmsError says whether an
  earlier attempt in the same call was lost (`uncertain`), because a 4xx that follows a
  lost write may be the TMS refusing the *replay* of a write that landed (R-00 F1a).
- Writes always carry an Idempotency-Key, and the same key is reused on every
  retry, so a write whose response was lost is deduplicated by the TMS.
- Logs use path templates only (no pincode, AWB, key or body).
"""
from __future__ import annotations

import hashlib
import logging
import random
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Iterator

import httpx

from app.config import get_settings
from app.tms import adapter

log = logging.getLogger("tms")
# httpx/httpcore log full request URLs (AWB, pincode) at INFO; keep them quiet (R-02 R2-02).
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


class TmsError(Exception):
    def __init__(
        self,
        message: str,
        status: int | None = None,
        body: dict | None = None,
        retryable: bool = False,
        attempts: int = 0,
        uncertain: bool = False,
    ):
        super().__init__(message)
        self.status = status
        self.body = body or {}
        self.retryable = retryable
        self.attempts = attempts  # HTTP attempts made in this call
        self.uncertain = uncertain  # an earlier attempt in this call was lost (network error, 408 or 5xx)
        err = adapter.parse_error(self.body)
        self.code = err["code"]
        self.tms_message = err["message"]


@dataclass
class TmsResponse:
    status: int
    body: dict
    headers: dict[str, str]
    attempts: int  # HTTP attempts made in this call
    uncertain: bool  # an earlier attempt in this call was lost (network error, 408 or 5xx)

    @property
    def replayed(self) -> bool:
        return adapter.is_replay(self.headers)


class RateLimiter:
    """Never more than `max_calls` in any `per_s` window."""

    def __init__(self, max_calls: int, per_s: float = 60.0, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.max_calls = max_calls
        self.per_s = per_s
        self.clock = clock
        self.sleep = sleep
        self.calls: deque[float] = deque()
        self.lock = threading.Lock()

    def acquire(self) -> float:
        """Blocks until a call is allowed. Returns seconds waited."""
        waited = 0.0
        while True:
            with self.lock:
                now = self.clock()
                while self.calls and now - self.calls[0] >= self.per_s:
                    self.calls.popleft()
                if len(self.calls) < self.max_calls:
                    self.calls.append(now)
                    return waited
                wait = self.per_s - (now - self.calls[0]) + 0.01
            self.sleep(wait)
            waited += wait


_LIMITERS: dict[str, RateLimiter] = {}
_LIMITERS_LOCK = threading.Lock()


def limiter_for(api_key: str, max_calls: int) -> RateLimiter:
    k = key_fingerprint(api_key)
    with _LIMITERS_LOCK:
        if k not in _LIMITERS:
            _LIMITERS[k] = RateLimiter(max_calls)
        return _LIMITERS[k]


def key_fingerprint(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()[:12]


class TmsClient:
    def __init__(
        self,
        api_key: str,
        base_url: str | None = None,
        http: httpx.Client | None = None,
        limiter: RateLimiter | None = None,
        max_retries: int | None = None,
        sleep: Callable[[float], None] = time.sleep,
        base_backoff_s: float = 0.5,
        max_backoff_s: float = 8.0,
    ):
        s = get_settings()
        self.api_key = api_key
        self.tenant = key_fingerprint(api_key)
        self.http = http or httpx.Client(base_url=base_url or s.tms_base_url, timeout=s.tms_timeout_s)
        # Stay 2 under the documented limit to absorb clock skew.
        self.limiter = limiter or limiter_for(api_key, max(1, s.tms_rate_limit_per_min - 2))
        self.max_retries = s.tms_max_retries if max_retries is None else max_retries
        self.sleep = sleep
        self.base_backoff_s = base_backoff_s
        self.max_backoff_s = max_backoff_s
        self.stats = {"requests": 0, "retries": 0, "rate_limited": 0, "replays": 0}

    # ------------------------------------------------------------ core

    def _backoff(self, attempt: int) -> float:
        cap = min(self.max_backoff_s, self.base_backoff_s * (2 ** attempt))
        return random.uniform(0, cap)

    def send(self, method: str, path: str, *, params: dict | None = None, json: dict | None = None, idempotency_key: str | None = None) -> TmsResponse:
        headers = adapter.auth_headers(self.api_key)
        if idempotency_key:
            headers[adapter.IDEMPOTENCY_HEADER] = idempotency_key
        route = adapter.log_path(path)
        last_err: TmsError | None = None
        uncertain = False  # set once an attempt is lost: the TMS may have acted on it
        attempts = 0
        for attempt in range(self.max_retries + 1):
            self.limiter.acquire()
            self.stats["requests"] += 1
            attempts += 1
            try:
                resp = self.http.request(method, path, params=params, json=json, headers=headers)
            except httpx.RequestError as e:  # timeouts, transport, decoding, redirects: outcome unknown
                last_err = TmsError(f"network error: {type(e).__name__}", retryable=True, attempts=attempts, uncertain=True)
                log.warning("tms %s %s network error %s attempt=%d", method, route, type(e).__name__, attempt)
                uncertain = True
            else:
                if 300 <= resp.status_code < 400:
                    # Not a TMS answer we understand, and the write may have happened: never success.
                    log.error("tms %s %s unexpected redirect %d", method, route, resp.status_code)
                    raise TmsError(f"TMS {resp.status_code} unexpected redirect", status=resp.status_code, retryable=False, attempts=attempts, uncertain=True)
                if resp.status_code < 300:
                    out = TmsResponse(resp.status_code, _safe_json(resp) if resp.content else {}, dict(resp.headers), attempts, uncertain)
                    if out.replayed:
                        self.stats["replays"] += 1
                    return out
                body = _safe_json(resp)
                code = adapter.parse_error(body)["code"]
                if resp.status_code not in RETRYABLE_STATUS:
                    raise TmsError(f"TMS {resp.status_code} {code or ''}".strip(), status=resp.status_code, body=body, retryable=False, attempts=attempts, uncertain=uncertain)
                last_err = TmsError(f"TMS {resp.status_code} {code or ''}".strip(), status=resp.status_code, body=body, retryable=True, attempts=attempts, uncertain=True)
                if resp.status_code == 429:
                    # Rejected before processing: this attempt did not act, so it adds no uncertainty.
                    last_err.uncertain = uncertain
                    self.stats["rate_limited"] += 1
                    retry_after = _retry_after(resp)
                    log.warning("tms %s %s 429 retry_after=%.1fs", method, route, retry_after)
                    if attempt < self.max_retries:
                        self.stats["retries"] += 1
                        self.sleep(retry_after)
                    continue
                uncertain = True
                log.warning("tms %s %s -> %d attempt=%d", method, route, resp.status_code, attempt)
            if attempt < self.max_retries:
                self.stats["retries"] += 1
                self.sleep(self._backoff(attempt))
        assert last_err is not None
        log.warning("tms %s %s gave up after %d attempts status=%s code=%s", method, route, attempts, last_err.status, last_err.code)
        raise last_err

    def request(self, method: str, path: str, *, params: dict | None = None, json: dict | None = None, idempotency_key: str | None = None) -> dict:
        return self.send(method, path, params=params, json=json, idempotency_key=idempotency_key).body

    # ------------------------------------------------------------ reads

    def get_ndr_page(self, page: int = 1, per_page: int = adapter.PAGE_SIZE, status: str | None = "open") -> dict[str, Any]:
        """One page of the feed: {"items", "page", "per_page", "total", "next_page"}."""
        path, params = adapter.ndr_page(page, per_page, status)
        body = self.request("GET", path, params=params)
        items, _ = _parsed(adapter.parse_ndr_page, body)
        return {"items": items, **adapter.page_meta(body)}

    def iter_ndr_pages(self, per_page: int = adapter.PAGE_SIZE, start_page: int = 1, max_pages: int | None = None, status: str | None = "open") -> Iterator[list[dict]]:
        page: int | None = start_page
        seen = 0
        while page is not None:
            got = self.get_ndr_page(page, per_page, status)
            yield got["items"]
            seen += 1
            if max_pages is not None and seen >= max_pages:
                return
            page = got["next_page"]

    def iter_ndr_events(self, **kwargs) -> Iterator[dict]:
        for items in self.iter_ndr_pages(**kwargs):
            yield from items

    def get_shipment(self, awb: str) -> dict:
        return _parsed(adapter.check_shipment, self.request("GET", adapter.shipment_path(awb)), awb)

    def get_ndr(self, awb: str) -> dict:
        """The NDR for one AWB in a single request (`?awb=`). The item carries `status` open|closed."""
        path, params = adapter.ndr_by_awb(awb)
        item = _parsed(adapter.parse_ndr_by_awb, self.request("GET", path, params=params), awb)
        if item is None:
            raise TmsError("NDR not found", status=404, retryable=False, attempts=1)
        return item

    def get_pincode(self, pincode: str) -> dict:
        """{"pincode", "valid", "serviceable"}."""
        return _parsed(adapter.parse_pincode, self.request("GET", adapter.pincode_path(pincode)))

    def pincode_serviceable(self, pincode: str) -> bool:
        return _parsed(adapter.parse_serviceable, self.request("GET", adapter.pincode_path(pincode)))

    # ------------------------------------------------------------ writes
    # Shipment writes are called only by app.writeback.outbox.execute.

    def write(self, action: str, awb: str, payload: dict, idempotency_key: str) -> TmsResponse:
        method, path, body = adapter.write_request(action, awb, payload)
        return self.send(method, path, json=body, idempotency_key=idempotency_key)

    def create_sandbox_ndr(self, reason_code: str, language: str, customer_name: str) -> dict:
        """Sandbox only (tests, harness, live smoke): a fresh NDR. One key per call, reused on retries."""
        method, path, body = adapter.sandbox_ndr_request(reason_code, language, customer_name)
        return self.request(method, path, json=body, idempotency_key=str(uuid.uuid4()))


def _parsed(fn: Callable, *args: Any) -> Any:
    """Run an adapter parser; a body of the wrong shape is an uncertain failure, never defaults."""
    try:
        return fn(*args)
    except adapter.ShapeError as e:
        log.warning("tms %s", e)
        raise TmsError(str(e), retryable=True, attempts=1, uncertain=True) from None


def _safe_json(resp: httpx.Response) -> dict:
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {"data": data}
    except Exception:
        return {"raw": resp.text[:200]}


def _retry_after(resp: httpx.Response) -> float:
    v = resp.headers.get("Retry-After")
    try:
        return max(0.5, min(float(v), 65.0)) if v else 2.0
    except ValueError:
        return 2.0
