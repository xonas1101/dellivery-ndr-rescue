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
- D10 (CONTRACTS C2.3): every call runs inside a `Deadline`. Limiter waits, attempts,
  backoff and Retry-After waits never pass it; each attempt's httpx timeout is capped by
  the time left; running out raises TmsError(deadline_exceeded=True). Writes keep
  READBACK_RESERVE_S for the caller's read-back.
- `get_client(key)` caches one client per key fingerprint (its own limiter);
  `set_client_builder` is the test seam.
- Headroom (B-05, CONTRACTS C2.3): reads may use only `max_calls - TMS_WRITE_HEADROOM` slots of
  the per-key window, so writes and the write path's own reads (pre-check, read-back) always
  find a slot. Optional reads (polling, the start route's best-effort shipment read) are
  non-blocking (`wait=False`) and keep TMS_OPTIONAL_HEADROOM slots free.
- Conditional headroom (R-04 N2b, CONTRACTS v1.3.1): a call made with
  `conditional_headroom=True` (the eval start's `get_ndr`) keeps its headroom only while a
  write-path call (headroom 0) is waiting on the key's limiter; otherwise it may use the whole window.
- Shared 429 pause (R-04 N2a): a 429 pauses the key's limiter until its Retry-After (capped at
  RATE_LIMIT_PAUSE_MAX_S), so every thread using the key stops sending, not only the one that got it.
- Pincode serviceability answers are cached per client (per key) for PINCODE_CACHE_TTL_S.
- Health counters (B-13, CONTRACTS C6.9): `TmsClient.stats`, read through `health_snapshot()`.
  Numbers, a time and an HTTP status only; nothing in the client reads them back.
"""
from __future__ import annotations

import hashlib
import logging
import random
import threading
import time
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator

import httpx

from app.config import get_settings
from app.tms import adapter

log = logging.getLogger("tms")
# httpx/httpcore log full request URLs (AWB, pincode) at INFO; keep them quiet (R-02 R2-02).
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
# Longest pause a single 429 imposes on the key's shared limiter (R-04 N2a).
RATE_LIMIT_PAUSE_MAX_S = 60.0
STATS_SINCE = datetime.now(timezone.utc)  # counters start with the process (C6.9 `since`)
RETIRED_STATS_MAX = 20  # rejected keys whose counters stay listed


class TmsError(Exception):
    def __init__(
        self,
        message: str,
        status: int | None = None,
        body: dict | None = None,
        retryable: bool = False,
        attempts: int = 0,
        uncertain: bool = False,
        deadline_exceeded: bool = False,
        shape: bool = False,
        budget_skipped: bool = False,
    ):
        super().__init__(message)
        self.status = status
        self.body = body or {}
        self.retryable = retryable
        self.attempts = attempts  # HTTP attempts made in this call
        self.uncertain = uncertain  # an earlier attempt in this call was lost (network error, 408 or 5xx)
        self.deadline_exceeded = deadline_exceeded  # stopped because the call's Deadline ran out (D10)
        self.shape = shape  # a 2xx whose body is not the documented shape (adapter.ShapeError)
        self.budget_skipped = budget_skipped  # wait=False and no slot outside the headroom: nothing sent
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


class Deadline:
    """A point in time `seconds` from now on the monotonic clock (D10, CONTRACTS C2.3)."""

    def __init__(self, seconds: float, clock: Callable[[], float] = time.monotonic):
        self.seconds = float(seconds)
        self.clock = clock
        self.at = clock() + self.seconds

    def remaining(self) -> float:
        return min(self.seconds, max(0.0, self.at - self.clock()))

    @property
    def expired(self) -> bool:
        return self.remaining() <= 0.0


def _deadline_error(message: str, *, attempts: int = 0, uncertain: bool = False, last: TmsError | None = None) -> TmsError:
    return TmsError(
        message,
        status=last.status if last else None,
        body=last.body if last else None,
        retryable=True,
        attempts=attempts,
        uncertain=uncertain,
        deadline_exceeded=True,
    )


class RateLimiter:
    """Never more than `max_calls` in any `per_s` window.

    - `pause(seconds)`: after a 429, no slot is given to anyone until the pause ends (N2a).
    - `write_waiters`: callers with headroom 0 (writes and the write path's reads) currently
      waiting for a slot. A `conditional` acquire keeps its headroom only while it is > 0 (N2b)."""

    def __init__(self, max_calls: int, per_s: float = 60.0, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.max_calls = max_calls
        self.per_s = per_s
        self.clock = clock
        self.sleep = sleep
        self.calls: deque[float] = deque()
        self.lock = threading.Lock()
        self.paused_until = 0.0  # limiter clock; no slot before this (a 429's Retry-After)
        self.write_waiters = 0

    def pause(self, seconds: float) -> None:
        """Give no slot to anyone for `seconds` (capped at RATE_LIMIT_PAUSE_MAX_S). A pause never shortens one in force."""
        seconds = max(0.0, min(float(seconds), RATE_LIMIT_PAUSE_MAX_S))
        with self.lock:
            self.paused_until = max(self.paused_until, self.clock() + seconds)

    def _limit(self, headroom: int) -> int:
        # A headroom never blocks a caller outright: at least one slot stays usable.
        return self.max_calls - max(0, min(int(headroom), self.max_calls - 1))

    def _admit(self, headroom: int, conditional: bool = False) -> float:
        """Take a slot if one is free outside `headroom` (returns 0), else the seconds until one is.
        `conditional`: the headroom applies only while a write-path caller is waiting.
        Caller holds self.lock."""
        now = self.clock()
        if now < self.paused_until:
            return self.paused_until - now
        if conditional and self.write_waiters == 0:
            headroom = 0
        while self.calls and now - self.calls[0] >= self.per_s:
            self.calls.popleft()
        limit = self._limit(headroom)
        if len(self.calls) < limit:
            self.calls.append(now)
            return 0.0
        return self.per_s - (now - self.calls[len(self.calls) - limit]) + 0.01

    def acquire(self, timeout: float | None = None, headroom: int = 0, *, conditional: bool = False) -> float:
        """Blocks until a call is allowed while keeping `headroom` slots of the window free.
        Returns seconds waited.

        With `timeout`, a slot that will not free up within it raises
        TmsError(deadline_exceeded=True) at once, without waiting and without a request.
        A caller with headroom 0 counts in `write_waiters` while it sleeps (N2b)."""
        waited = 0.0
        counted = False
        try:
            while True:
                with self.lock:
                    wait = self._admit(headroom, conditional)
                    if wait == 0.0:
                        return waited
                    if timeout is not None and waited + wait > timeout:
                        raise _deadline_error("rate-limit wait exceeds deadline")
                    if headroom == 0 and not conditional and not counted:
                        self.write_waiters += 1
                        counted = True
                self.sleep(wait)
                waited += wait
        finally:
            if counted:
                with self.lock:
                    self.write_waiters -= 1

    def try_acquire(self, headroom: int = 0) -> bool:
        """Non-blocking: take a slot only if `headroom` slots stay free afterwards."""
        with self.lock:
            return self._admit(headroom) == 0.0

    def free(self) -> int:
        """Slots free in the current window."""
        with self.lock:
            now = self.clock()
            while self.calls and now - self.calls[0] >= self.per_s:
                self.calls.popleft()
            return self.max_calls - len(self.calls)

    def snapshot(self) -> dict[str, Any]:
        """C6.9 `limiter`, read-only: takes no slot and changes nothing."""
        with self.lock:
            now = self.clock()
            used = sum(1 for t in self.calls if now - t < self.per_s)
            pause = self.paused_until - now
            waiters = self.write_waiters
        return {"capacity": self.max_calls, "free": max(0, self.max_calls - used),
                "paused_until": datetime.now(timezone.utc) + timedelta(seconds=pause) if pause > 0 else None,
                "write_waiters": waiters}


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
        clock: Callable[[], float] = time.monotonic,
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
        self.stats: dict[str, Any] = {
            "requests": 0, "retries": 0, "rate_limited": 0, "server_errors": 0, "network_errors": 0, "replays": 0,
            "budget_skips": 0, "pincode_cache_hits": 0, "last_error_at": None, "last_error_status": None}
        self._stats_lock = threading.Lock()  # a leaf lock: nothing else is taken or waited for under it
        self.clock = clock
        self._pincodes: dict[str, tuple[float, dict]] = {}  # pincode -> (expires at, parsed answer)
        self._pincodes_lock = threading.Lock()

    # ------------------------------------------------------------ stats (C6.9)

    def _count(self, name: str) -> None:
        with self._stats_lock:
            self.stats[name] += 1

    def _note_error(self, status: int | None, counter: str | None = None) -> None:
        """A failed HTTP request: `status` None means no answer (network error)."""
        with self._stats_lock:
            if counter:
                self.stats[counter] += 1
            self.stats["last_error_at"] = datetime.now(timezone.utc)
            self.stats["last_error_status"] = status

    # ------------------------------------------------------------ core

    def _backoff(self, attempt: int) -> float:
        cap = min(self.max_backoff_s, self.base_backoff_s * (2 ** attempt))
        return random.uniform(0, cap)

    def send(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json: dict | None = None,
        idempotency_key: str | None = None,
        deadline: Deadline | None = None,
        attempt_timeout_s: float | None = None,
        reserve_s: float = 0.0,
        headroom: int | None = None,
        wait: bool = True,
        max_retries: int | None = None,
        between_attempts: Callable[[int], None] | None = None,
        conditional_headroom: bool = False,
    ) -> TmsResponse:
        """One logical call, with retries, inside `deadline` (default: TMS_READ_DEADLINE_S).

        Attempts, limiter waits, backoff and Retry-After waits all stop `reserve_s` before the
        deadline; each attempt's httpx timeout is min(attempt cap, time left). When time runs
        out the call raises TmsError(deadline_exceeded=True) instead of waiting past it.

        - `headroom`: limiter slots this call must leave free (None: TMS_WRITE_HEADROOM, the
          read default; writes pass 0). With `wait=False` a call that finds no such slot raises
          TmsError(budget_skipped=True) at once and sends nothing.
        - `conditional_headroom`: keep `headroom` only while a write-path call waits on this
          key's limiter, else use the whole window (R-04 N2b; the eval start's `get_ndr`).
        - A 429 pauses the key's shared limiter for its Retry-After (capped at
          RATE_LIMIT_PAUSE_MAX_S); the retry then waits for the pause through the limiter (N2a).
        - `between_attempts(attempts)`: called after an attempt whose outcome is unknown (network
          error, 408, 5xx) and before the next one. It may raise to end the call (the outbox
          uses it to read the shipment back before re-sending a write)."""
        s = get_settings()
        if deadline is None:
            deadline = Deadline(s.tms_read_deadline_s)
        if headroom is None:
            headroom = s.tms_write_headroom
        retries = self.max_retries if max_retries is None else max_retries
        cap = attempt_timeout_s if attempt_timeout_s is not None else s.tms_timeout_s
        headers = adapter.auth_headers(self.api_key)
        if idempotency_key:
            headers[adapter.IDEMPOTENCY_HEADER] = idempotency_key
        route = adapter.log_path(path)
        last_err: TmsError | None = None
        uncertain = False  # set once an attempt is lost: the TMS may have acted on it
        attempts = 0

        def out_of_time() -> TmsError:
            log.warning("tms %s %s deadline exceeded after %d attempts", method, route, attempts)
            return _deadline_error(f"deadline exceeded after {attempts} attempts", attempts=attempts, uncertain=uncertain, last=last_err)

        def wait_or_stop(seconds: float) -> None:
            # Never sleep past the time left: a wait that would reach it ends the call now.
            if seconds >= deadline.remaining() - reserve_s:
                raise out_of_time()
            self._count("retries")
            self.sleep(seconds)

        for attempt in range(retries + 1):
            avail = deadline.remaining() - reserve_s
            if avail <= 0:
                raise out_of_time()
            if not wait:
                if not self.limiter.try_acquire(headroom):
                    self._count("budget_skips")
                    log.info("tms %s %s skipped: rate budget kept for agent traffic", method, route)
                    raise TmsError("rate budget kept for agent traffic", retryable=True, attempts=attempts,
                                   uncertain=uncertain, budget_skipped=True)
            else:
                try:
                    self.limiter.acquire(timeout=avail, headroom=headroom, conditional=conditional_headroom)
                except TmsError as e:
                    if not e.deadline_exceeded:
                        raise
                    raise out_of_time() from None
            r = min(cap, deadline.remaining() - reserve_s)
            if r <= 0:
                raise out_of_time()
            timeout = httpx.Timeout(connect=min(2.0, r), read=r, write=r, pool=r)
            self._count("requests")
            attempts += 1
            try:
                # build_request + send: the per-attempt timeout travels on the request itself.
                req = self.http.build_request(method, path, params=params, json=json, headers=headers, timeout=timeout)
                resp = self.http.send(req)
            except httpx.RequestError as e:  # timeouts, transport, decoding, redirects: outcome unknown
                last_err = TmsError(f"network error: {type(e).__name__}", retryable=True, attempts=attempts, uncertain=True)
                self._note_error(None, "network_errors")
                log.warning("tms %s %s network error %s attempt=%d", method, route, type(e).__name__, attempt)
                uncertain = True
            else:
                if resp.status_code >= 500:
                    self._note_error(resp.status_code, "server_errors")
                elif resp.status_code in (401, 403, 408, 429) or 300 <= resp.status_code < 400:
                    self._note_error(resp.status_code)  # other 4xx are real answers, not health problems
                if resp.status_code in (401, 403):
                    _evict(self)  # a key the TMS rejects is not kept in the client cache (C2.2)
                if 300 <= resp.status_code < 400:
                    # Not a TMS answer we understand, and the write may have happened: never success.
                    log.error("tms %s %s unexpected redirect %d", method, route, resp.status_code)
                    raise TmsError(f"TMS {resp.status_code} unexpected redirect", status=resp.status_code, retryable=False, attempts=attempts, uncertain=True)
                if resp.status_code < 300:
                    out = TmsResponse(resp.status_code, _safe_json(resp) if resp.content else {}, dict(resp.headers), attempts, uncertain)
                    if out.replayed:
                        self._count("replays")
                    return out
                body = _safe_json(resp)
                code = adapter.parse_error(body)["code"]
                if resp.status_code not in RETRYABLE_STATUS:
                    raise TmsError(f"TMS {resp.status_code} {code or ''}".strip(), status=resp.status_code, body=body, retryable=False, attempts=attempts, uncertain=uncertain)
                last_err = TmsError(f"TMS {resp.status_code} {code or ''}".strip(), status=resp.status_code, body=body, retryable=True, attempts=attempts, uncertain=True)
                if resp.status_code == 429:
                    # Rejected before processing: this attempt did not act, so it adds no uncertainty.
                    last_err.uncertain = uncertain
                    self._count("rate_limited")
                    retry_after = _retry_after(resp)
                    log.warning("tms %s %s 429 retry_after=%.1fs", method, route, retry_after)
                    # N2a: the whole key waits, not only this thread. The next attempt waits for
                    # the pause in the limiter (which stops at the deadline, sending nothing).
                    self.limiter.pause(retry_after)
                    if attempt < retries:
                        if retry_after >= deadline.remaining() - reserve_s:
                            raise out_of_time()
                        self._count("retries")
                    continue
                uncertain = True
                log.warning("tms %s %s -> %d attempt=%d", method, route, resp.status_code, attempt)
            if attempt < retries:
                if between_attempts is not None:
                    between_attempts(attempts)  # may raise (e.g. the write is visible on read-back)
                wait_or_stop(self._backoff(attempt))
        assert last_err is not None
        log.warning("tms %s %s gave up after %d attempts status=%s code=%s", method, route, attempts, last_err.status, last_err.code)
        raise last_err

    def request(self, method: str, path: str, *, params: dict | None = None, json: dict | None = None, idempotency_key: str | None = None,
                deadline: Deadline | None = None, **kw: Any) -> dict:
        return self.send(method, path, params=params, json=json, idempotency_key=idempotency_key, deadline=deadline, **kw).body

    # ------------------------------------------------------------ reads

    # Every read takes `deadline` (CONTRACTS C2.3); None means Deadline(TMS_READ_DEADLINE_S) for that call.

    def get_ndr_page(self, page: int = 1, per_page: int = adapter.PAGE_SIZE, status: str | None = "open", deadline: Deadline | None = None,
                     *, headroom: int | None = None, wait: bool = True) -> dict[str, Any]:
        """One page of the feed: {"items", "page", "per_page", "total", "next_page"}."""
        path, params = adapter.ndr_page(page, per_page, status)
        body = self.request("GET", path, params=params, deadline=deadline, headroom=headroom, wait=wait)
        items, _ = _parsed(adapter.parse_ndr_page, body)
        return {"items": items, **adapter.page_meta(body)}

    def iter_ndr_pages(self, per_page: int = adapter.PAGE_SIZE, start_page: int = 1, max_pages: int | None = None, status: str | None = "open") -> Iterator[list[dict]]:
        page: int | None = start_page
        seen = 0
        while page is not None:
            got = self.get_ndr_page(page, per_page, status)  # each page gets its own read deadline
            yield got["items"]
            seen += 1
            if max_pages is not None and seen >= max_pages:
                return
            page = got["next_page"]

    def iter_ndr_events(self, **kwargs) -> Iterator[dict]:
        for items in self.iter_ndr_pages(**kwargs):
            yield from items

    def get_shipment(self, awb: str, deadline: Deadline | None = None, *, headroom: int | None = None, wait: bool = True,
                     max_retries: int | None = None) -> dict:
        body = self.request("GET", adapter.shipment_path(awb), deadline=deadline, headroom=headroom, wait=wait, max_retries=max_retries)
        return _parsed(adapter.check_shipment, body, awb)

    def get_ndr(self, awb: str, deadline: Deadline | None = None, *, headroom: int | None = None,
                conditional_headroom: bool = False) -> dict:
        """The NDR for one AWB in a single request (`?awb=`). The item carries `status` open|closed.
        `conditional_headroom=True`: the headroom applies only while a write-path call waits (N2b)."""
        path, params = adapter.ndr_by_awb(awb)
        body = self.request("GET", path, params=params, deadline=deadline, headroom=headroom, conditional_headroom=conditional_headroom)
        item = _parsed(adapter.parse_ndr_by_awb, body, awb)
        if item is None:
            raise TmsError("NDR not found", status=404, retryable=False, attempts=1)
        return item

    def get_pincode(self, pincode: str, deadline: Deadline | None = None) -> dict:
        """{"pincode", "valid", "serviceable"}. A parsed answer is cached for PINCODE_CACHE_TTL_S
        (per client, so per key); failures are never cached."""
        ttl = get_settings().pincode_cache_ttl_s
        k = str(pincode).strip()
        with self._pincodes_lock:
            hit = self._pincodes.get(k)
            if hit and hit[0] > self.clock():
                self._count("pincode_cache_hits")
                return dict(hit[1])
        info = _parsed(adapter.parse_pincode, self.request("GET", adapter.pincode_path(pincode), deadline=deadline))
        if ttl > 0:
            with self._pincodes_lock:
                self._pincodes[k] = (self.clock() + ttl, dict(info))
        return info

    def pincode_serviceable(self, pincode: str, deadline: Deadline | None = None) -> bool:
        """Serviceable only if the TMS says the pincode is both valid and serviceable (cached)."""
        p = self.get_pincode(pincode, deadline=deadline)
        return bool(p["valid"] and p["serviceable"])

    # ------------------------------------------------------------ writes
    # Shipment writes are called only by app.writeback.outbox.execute.

    def write(self, action: str, awb: str, payload: dict, idempotency_key: str, deadline: Deadline | None = None,
              between_attempts: Callable[[int], None] | None = None) -> TmsResponse:
        """The D10 write loop (C2.3): attempts of at most TMS_WRITE_ATTEMPT_TIMEOUT_S, none started
        once less than READBACK_RESERVE_S remains, so the caller can always read back. Writes use
        the whole limiter window (headroom 0)."""
        s = get_settings()
        method, path, body = adapter.write_request(action, awb, payload)
        return self.send(
            method, path, json=body, idempotency_key=idempotency_key,
            deadline=deadline or Deadline(s.write_deadline_s),
            attempt_timeout_s=s.tms_write_attempt_timeout_s,
            reserve_s=s.readback_reserve_s,
            headroom=0,
            between_attempts=between_attempts,
        )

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
        raise TmsError(str(e), retryable=True, attempts=1, uncertain=True, shape=True) from None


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


# ---------------------------------------------------------------- client factory (CONTRACTS C2.2)

_CLIENTS: dict[str, TmsClient] = {}
_CLIENTS_LOCK = threading.Lock()
# Counters of evicted clients (no key and no client object is kept): tenant -> (stats, lock, limiter).
_RETIRED: OrderedDict[str, tuple[dict, threading.Lock, RateLimiter]] = OrderedDict()


def _default_builder(api_key: str) -> TmsClient:
    return TmsClient(api_key)


_builder: Callable[[str], TmsClient] = _default_builder


def get_client(api_key: str) -> TmsClient:
    """One client per key fingerprint, cached for the life of the process; thread-safe.
    Its limiter is limiter_for(api_key, ...), shared by everything using that key."""
    fp = key_fingerprint(api_key)
    with _CLIENTS_LOCK:
        c = _CLIENTS.get(fp)
        if c is None:
            c = _CLIENTS[fp] = _builder(api_key)
            old = _RETIRED.pop(fp, None)
            if old is not None:
                c.stats, c._stats_lock = old[0], old[1]  # the tenant's counters go on (C6.9)
        return c


def _evict(client: TmsClient) -> None:
    """Drop a client whose key the TMS rejected (401/403), if it is the cached one."""
    with _CLIENTS_LOCK:
        if _CLIENTS.get(client.tenant) is client:
            del _CLIENTS[client.tenant]
            _RETIRED[client.tenant] = (client.stats, client._stats_lock, client.limiter)
            while len(_RETIRED) > RETIRED_STATS_MAX:
                _RETIRED.popitem(last=False)


def health_snapshot() -> dict[str, dict[str, Any]]:
    """C6.9: tenant fingerprint -> counters and limiter state, for every cached client and the most
    recently rejected keys. Read-only; never a key."""
    with _CLIENTS_LOCK:
        rows = {fp: (stats, lock, limiter) for fp, (stats, lock, limiter) in _RETIRED.items()}
        rows.update({fp: (c.stats, c._stats_lock, c.limiter) for fp, c in _CLIENTS.items()})
    out: dict[str, dict[str, Any]] = {}
    for fp, (stats, lock, limiter) in rows.items():
        with lock:
            copy = dict(stats)
        out[fp] = {**copy, "limiter": limiter.snapshot()}
    return out


def client_for_conversation(conversation: Any) -> TmsClient:
    """The conversation's tenant client: its own key for channel "eval", else TMS_API_KEY."""
    key = conversation.tms_api_key if conversation.channel == "eval" else get_settings().tms_api_key
    if not key:
        raise ValueError("no TMS key for this conversation")
    return get_client(key)


def set_client_builder(builder: Callable[[str], TmsClient] | None) -> None:
    """Test seam: replace how get_client builds a client (None restores TmsClient(api_key)); clears the cache."""
    global _builder
    with _CLIENTS_LOCK:
        _builder = builder or _default_builder
        _CLIENTS.clear()
        _RETIRED.clear()
