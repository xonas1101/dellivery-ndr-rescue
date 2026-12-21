"""Resilient client for the Dellivery TMS.

- Sliding-window rate limiter shared by every client using the same key
  (the TMS allows 30 requests/min per key; we stay a little under).
- Retries 5xx, 429 and network errors with exponential backoff + full jitter,
  honouring Retry-After.
- 4xx (except 408/429) are not retried: they are real answers.
- Writes always carry an Idempotency-Key, and the same key is reused on every
  retry, so a write whose response was lost is deduplicated by the TMS.
"""
from __future__ import annotations

import hashlib
import logging
import random
import threading
import time
from collections import deque
from typing import Callable, Iterator

import httpx

from app.config import get_settings
from app.tms import adapter

log = logging.getLogger("tms")

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


class TmsError(Exception):
    def __init__(self, message: str, status: int | None = None, body: dict | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.body = body or {}
        self.retryable = retryable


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

    def penalise(self, seconds: float) -> None:
        """After a 429, push the window forward so we don't hammer the TMS."""
        with self.lock:
            now = self.clock()
            self.calls.extend([now + seconds - self.per_s] * max(0, self.max_calls - len(self.calls)))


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
        self.stats = {"requests": 0, "retries": 0, "rate_limited": 0}

    # ------------------------------------------------------------ core

    def _backoff(self, attempt: int) -> float:
        cap = min(self.max_backoff_s, self.base_backoff_s * (2 ** attempt))
        return random.uniform(0, cap)

    def request(self, method: str, path: str, *, params: dict | None = None, json: dict | None = None, idempotency_key: str | None = None) -> dict:
        headers = {adapter.AUTH_HEADER: self.api_key}
        if idempotency_key:
            headers[adapter.IDEMPOTENCY_HEADER] = idempotency_key
        last_err: TmsError | None = None
        for attempt in range(self.max_retries + 1):
            self.limiter.acquire()
            self.stats["requests"] += 1
            try:
                resp = self.http.request(method, path, params=params, json=json, headers=headers)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last_err = TmsError(f"network error: {type(e).__name__}", retryable=True)
                log.warning("tms %s %s network error attempt=%d", method, path, attempt)
            else:
                if resp.status_code < 400:
                    return resp.json() if resp.content else {}
                body = _safe_json(resp)
                if resp.status_code not in RETRYABLE_STATUS:
                    raise TmsError(f"TMS {resp.status_code}", status=resp.status_code, body=body, retryable=False)
                last_err = TmsError(f"TMS {resp.status_code}", status=resp.status_code, body=body, retryable=True)
                if resp.status_code == 429:
                    self.stats["rate_limited"] += 1
                    retry_after = _retry_after(resp)
                    log.warning("tms 429 retry_after=%.1fs", retry_after)
                    if attempt < self.max_retries:
                        self.stats["retries"] += 1
                        self.sleep(retry_after)
                    continue
                log.warning("tms %s %s -> %d attempt=%d", method, path, resp.status_code, attempt)
            if attempt < self.max_retries:
                self.stats["retries"] += 1
                self.sleep(self._backoff(attempt))
        assert last_err is not None
        raise last_err

    # ------------------------------------------------------------ reads

    def iter_ndr_events(self, page_size: int = adapter.PAGE_SIZE, start_page: int = 1, max_pages: int | None = None) -> Iterator[dict]:
        page: int | None = start_page
        seen = 0
        while page is not None:
            path, params = adapter.ndr_page(page, page_size)
            items, nxt = adapter.parse_ndr_page(self.request("GET", path, params=params))
            yield from items
            seen += 1
            if max_pages is not None and seen >= max_pages:
                return
            page = nxt

    def get_shipment(self, awb: str) -> dict:
        return self.request("GET", adapter.shipment_path(awb))

    def get_ndr(self, awb: str) -> dict:
        """NDR for one AWB: from the shipment if the TMS embeds it, else scan the feed."""
        try:
            ndr = adapter.ndr_from_shipment(self.get_shipment(awb))
            if ndr:
                return ndr
        except TmsError as e:
            if e.status != 404:
                raise
        for ev in self.iter_ndr_events():
            if ev.get("awb") == awb:
                return ev
        raise TmsError(f"NDR for {awb} not found", status=404)

    def pincode_serviceable(self, pincode: str) -> bool:
        return adapter.parse_serviceable(self.request("GET", adapter.pincode_path(pincode)))

    # ------------------------------------------------------------ writes

    def write(self, action: str, awb: str, payload: dict, idempotency_key: str) -> dict:
        method, path, body = adapter.write_request(action, awb, payload)
        return self.request(method, path, json=body, idempotency_key=idempotency_key)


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
