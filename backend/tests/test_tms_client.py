"""Unit tests for retry, rate limiting, pagination, auth and logging, using a scripted transport."""
import io
import logging
import threading
import time

import httpx
import pytest

from app.tms.client import Deadline, RateLimiter, TmsClient, TmsError

SHIP = {"awb": "AWB1", "status": "NDR", "next_attempt": None, "opted_out": False, "timeline": []}
NDR_ITEM = {"ndr_id": "N1", "awb": "AWB1", "attempt_no": 1, "attempted_at": "2026-12-21T08:40:42.054Z", "status": "open"}


def make_client(responses, sleeps=None, max_retries=4):
    """responses: list of httpx.Response or Exception, served in order."""
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    http = httpx.Client(base_url="http://tms.test", transport=httpx.MockTransport(handler))
    sleeps = sleeps if sleeps is not None else []
    c = TmsClient("sk_test_unit", http=http, limiter=RateLimiter(10000), max_retries=max_retries, sleep=sleeps.append)
    return c, seen, sleeps


def err(status, code="X", message="m", headers=None):
    return httpx.Response(status, json={"error": {"code": code, "message": message}}, headers=headers)


def test_retries_5xx_then_succeeds_with_same_idempotency_key():
    c, seen, sleeps = make_client([err(500), err(503), httpx.Response(200, json={"ok": True})])
    out = c.write("reattempt", "AWB1", {"date": "2026-12-22", "slot": "morning"}, idempotency_key="k-123")
    assert out.body == {"ok": True}
    assert out.attempts == 3 and out.uncertain is True and out.replayed is False
    assert len(seen) == 3
    assert {r.headers["Idempotency-Key"] for r in seen} == {"k-123"}
    assert len(sleeps) == 2  # backed off between attempts


def test_auth_header_is_bearer():
    c, seen, _ = make_client([
        httpx.Response(200, json=SHIP),
        httpx.Response(200, json={"data": [NDR_ITEM], "page": 1, "per_page": 1, "total": 1, "next_page": None}),
        httpx.Response(200, json={"pincode": "400013", "valid": True, "serviceable": True}),
        httpx.Response(200, json={"awb": "AWB1"}),
    ])
    c.get_shipment("AWB1")
    c.get_ndr("AWB1")
    c.pincode_serviceable("400013")
    c.write("rto", "AWB1", {"reason": "r"}, idempotency_key="k")
    assert len(seen) == 4
    for r in seen:
        assert r.headers["Authorization"] == "Bearer sk_test_unit"
        assert "X-API-Key" not in r.headers


def test_get_ndr_single_request():
    c, seen, _ = make_client([httpx.Response(200, json={"data": [NDR_ITEM], "page": 1, "per_page": 1, "total": 1, "next_page": None})])
    assert c.get_ndr("AWB1")["ndr_id"] == "N1"
    assert len(seen) == 1
    assert seen[0].url.path == "/v1/ndr" and seen[0].url.params["awb"] == "AWB1"


def test_get_ndr_missing_raises_404_without_more_requests():
    c, seen, _ = make_client([httpx.Response(200, json={"data": [], "page": 1, "per_page": 1, "total": 0, "next_page": None})])
    with pytest.raises(TmsError) as e:
        c.get_ndr("NOPE")
    assert e.value.status == 404 and len(seen) == 1

    c, seen, _ = make_client([err(404, "NOT_FOUND", "No such shipment")])
    with pytest.raises(TmsError) as e:
        c.get_ndr("NOPE")
    assert e.value.status == 404 and e.value.code == "NOT_FOUND" and len(seen) == 1


class _Clock:
    """Fake monotonic clock; `sleep` advances it and records the wait."""

    def __init__(self):
        self.t = 1000.0
        self.slept = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def test_429_honours_retry_after():
    """R-04 N2a: the 429 pauses the key's limiter for Retry-After; the retry waits for it there."""
    c, seen, sleeps = make_client([err(429, "RATE_LIMITED", headers={"Retry-After": "7"}), httpx.Response(200, json=SHIP)])
    clock = _Clock()
    c.limiter = RateLimiter(10000, clock=clock, sleep=clock.sleep)
    c.get_shipment("AWB1")
    assert sum(sleeps) + sum(clock.slept) == pytest.approx(7.0, abs=0.05)
    assert len(seen) == 2 and c.stats["rate_limited"] == 1 and c.stats["retries"] == 1


def test_429_pause_blocks_other_users_of_the_key():
    """R-04 N2a: after one caller's 429, another thread on the same key's limiter waits for the
    Retry-After (or, non-blocking, is skipped) instead of hitting the TMS again."""
    clock = _Clock()
    lim = RateLimiter(10000, clock=clock, sleep=clock.sleep)
    c, seen, _ = make_client([err(429, "RATE_LIMITED", headers={"Retry-After": "30"})], max_retries=0)
    c.limiter = lim
    with pytest.raises(TmsError) as e:
        c.get_shipment("AWB1")
    assert e.value.status == 429 and len(seen) == 1
    assert lim.paused_until == pytest.approx(clock.t + 30)
    # A second client (another thread/caller) on the same limiter: no slot during the pause.
    other, seen2, _ = make_client([httpx.Response(200, json=SHIP)])
    other.limiter = lim
    assert lim.try_acquire() is False
    with pytest.raises(TmsError) as e2:
        other.get_shipment("AWB1", deadline=Deadline(5, clock=clock))  # pause (30 s) > deadline: nothing sent
    assert e2.value.deadline_exceeded and seen2 == []
    with pytest.raises(TmsError) as e3:
        other.get_shipment("AWB1", wait=False, headroom=0)
    assert e3.value.budget_skipped and seen2 == []
    # A caller that can wait waits out the pause through the limiter, then sends.
    t0 = clock.t
    assert other.get_shipment("AWB1", deadline=Deadline(60, clock=clock))["awb"] == "AWB1"
    assert clock.t - t0 == pytest.approx(30, abs=0.05) and len(seen2) == 1


def test_429_pause_is_capped_and_never_shortened():
    clock = _Clock()
    lim = RateLimiter(10, clock=clock, sleep=clock.sleep)
    lim.pause(65)
    assert lim.paused_until == pytest.approx(clock.t + 60)  # RATE_LIMIT_PAUSE_MAX_S
    lim.pause(5)
    assert lim.paused_until == pytest.approx(clock.t + 60)


def test_429_pause_blocks_a_real_concurrent_thread():
    """The pause holds back a thread that is already waiting in acquire()."""
    lim = RateLimiter(10000)
    lim.pause(0.4)
    got = {}

    def worker():
        t0 = time.monotonic()
        lim.acquire(timeout=5)
        got["waited"] = time.monotonic() - t0

    th = threading.Thread(target=worker)
    th.start()
    th.join(5)
    assert got["waited"] >= 0.35


def test_conditional_headroom_uses_the_full_window_without_waiting_writes():
    """R-04 N2b: a conditional read (the start's get_ndr) may take every slot while no
    write-path call is waiting; a plain read keeps the headroom."""
    clock = _Clock()
    lim = RateLimiter(10, clock=clock, sleep=clock.sleep)
    for _ in range(10):
        assert lim.acquire(timeout=0, headroom=8, conditional=True) == 0.0
    clock.t += 61
    for _ in range(2):
        lim.acquire(timeout=0, headroom=8)
    with pytest.raises(TmsError):
        lim.acquire(timeout=0, headroom=8)  # unconditional: the 8 slots stay free
    assert lim.acquire(timeout=0, headroom=8, conditional=True) == 0.0


def test_conditional_headroom_applies_while_a_write_waits():
    lim = RateLimiter(10)
    for _ in range(2):
        lim.acquire(timeout=0)
    lim.write_waiters = 1  # a write-path call is queued on the key
    with pytest.raises(TmsError):
        lim.acquire(timeout=0, headroom=8, conditional=True)
    lim.write_waiters = 0
    assert lim.acquire(timeout=0, headroom=8, conditional=True) == 0.0


def test_write_waiters_counts_headroom_zero_callers_while_they_sleep():
    """Only headroom-0 (write-path) callers that actually wait are counted, and only while waiting."""
    clock = _Clock()
    seen = []

    def sleep(s):
        seen.append(lim.write_waiters)
        clock.sleep(s)

    lim = RateLimiter(1, clock=clock, sleep=sleep)
    lim.acquire(timeout=0)
    lim.acquire(timeout=120)  # headroom 0: waits one window
    assert seen == [1] and lim.write_waiters == 0
    seen.clear()
    lim.acquire(timeout=120, headroom=8, conditional=True)  # conditional read: not a write waiter
    assert seen == [0] and lim.write_waiters == 0
    with pytest.raises(TmsError):
        lim.acquire(timeout=0.001)  # gives up without waiting: never counted
    assert lim.write_waiters == 0


def test_get_ndr_passes_conditional_headroom():
    c, seen, _ = make_client([httpx.Response(200, json={"data": [NDR_ITEM], "page": 1, "per_page": 1, "total": 1, "next_page": None})])
    calls = []
    real = c.limiter.acquire

    def spy(timeout=None, headroom=0, *, conditional=False):
        calls.append((headroom, conditional))
        return real(timeout=timeout, headroom=headroom, conditional=conditional)

    c.limiter.acquire = spy
    c.get_ndr("AWB1", conditional_headroom=True)
    assert calls == [(8, True)]


def test_4xx_is_not_retried_and_error_body_is_parsed():
    c, seen, _ = make_client([err(422, "PINCODE_NOT_SERVICEABLE", "nope")])
    with pytest.raises(TmsError) as e:
        c.write("address", "AWB1", {"line1": "x", "pincode": "999999"}, idempotency_key="k")
    assert e.value.status == 422 and not e.value.retryable
    assert e.value.code == "PINCODE_NOT_SERVICEABLE" and e.value.tms_message == "nope"
    assert e.value.attempts == 1 and e.value.uncertain is False
    assert len(seen) == 1


def test_4xx_after_lost_attempt_is_marked_uncertain():
    c, seen, _ = make_client([httpx.ReadTimeout("lost"), err(409, "CONFLICT")])
    with pytest.raises(TmsError) as e:
        c.write("reattempt", "AWB1", {"date": "2026-12-22", "slot": "morning"}, idempotency_key="k")
    assert e.value.status == 409 and e.value.uncertain is True and e.value.attempts == 2


def test_replay_header_is_success():
    c, seen, _ = make_client([err(500), httpx.Response(200, json={"awb": "AWB1"}, headers={"idempotent-replay": "true"})])
    out = c.write("reattempt", "AWB1", {"date": "2026-12-22", "slot": "morning"}, idempotency_key="k")
    assert out.status == 200 and out.replayed is True and out.body == {"awb": "AWB1"}


def test_network_errors_are_retried():
    c, seen, _ = make_client([httpx.ConnectTimeout("boom"), httpx.ReadTimeout("boom"), httpx.Response(200, json={"pincode": "560038", "valid": True, "serviceable": True})])
    assert c.pincode_serviceable("560038") is True
    assert len(seen) == 3


def test_pincode_needs_valid_and_serviceable():
    c, _, _ = make_client([httpx.Response(200, json={"pincode": "000000", "valid": False, "serviceable": True})])
    assert c.pincode_serviceable("000000") is False
    c, _, _ = make_client([httpx.Response(200, json={"pincode": "744101", "valid": True, "serviceable": False})])
    assert c.get_pincode("744101") == {"pincode": "744101", "valid": True, "serviceable": False}


def test_gives_up_after_max_retries():
    c, seen, _ = make_client([err(500)] * 3, max_retries=2)
    with pytest.raises(TmsError) as e:
        c.get_shipment("AWB1")
    assert e.value.retryable and len(seen) == 3 and e.value.attempts == 3


def test_pagination_follows_next_page_with_status_and_per_page():
    pages = [
        httpx.Response(200, json={"data": [{"awb": "A"}, {"awb": "B"}], "page": 1, "per_page": 50, "total": 4, "next_page": 2}),
        httpx.Response(200, json={"data": [{"awb": "C"}], "page": 2, "per_page": 50, "total": 4, "next_page": 3}),
        httpx.Response(200, json={"data": [{"awb": "D"}], "page": 3, "per_page": 50, "total": 4, "next_page": None}),
    ]
    c, seen, _ = make_client(pages)
    assert [e["awb"] for e in c.iter_ndr_events()] == ["A", "B", "C", "D"]
    assert [r.url.params["page"] for r in seen] == ["1", "2", "3"]
    assert all(r.url.path == "/v1/ndr" and r.url.params["status"] == "open" and r.url.params["per_page"] == "50" for r in seen)


def test_get_ndr_page_returns_meta():
    c, _, _ = make_client([httpx.Response(200, json={"data": [{"awb": "A"}], "page": 41, "per_page": 50, "total": 2004, "next_page": None})])
    page = c.get_ndr_page(41)
    assert page["items"] == [{"awb": "A"}] and page["total"] == 2004 and page["next_page"] is None


def test_create_sandbox_ndr_reuses_one_idempotency_key_across_retries():
    created = {"ndr_id": "N", "awb": "A"}
    c, seen, _ = make_client([err(500), httpx.Response(201, json=created)])
    assert c.create_sandbox_ndr("CUSTOMER_NOT_REACHABLE", "hinglish", "Asha") == created
    assert seen[0].url.path == "/v1/sandbox/ndr"
    assert seen[0].headers["Idempotency-Key"] == seen[1].headers["Idempotency-Key"]


def test_logs_never_contain_the_pincode():
    """R-00 F11: a 5xx on GET /v1/pincodes/560038 is logged by path template, checked at the handler."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    logger = logging.getLogger("tms")
    logger.addHandler(handler)
    old_level = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        c, _, _ = make_client([err(500), httpx.ReadTimeout("x"), err(503)], max_retries=2)
        with pytest.raises(TmsError):
            c.pincode_serviceable("560038")
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
    out = stream.getvalue()
    assert "/v1/pincodes/{pincode}" in out, out
    assert "560038" not in out, out
    assert "sk_test_unit" not in out


def test_rate_limiter_never_exceeds_window():
    now = [0.0]
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        now[0] += s

    rl = RateLimiter(3, per_s=60, clock=lambda: now[0], sleep=sleep)
    stamps = []
    for _ in range(7):
        rl.acquire()
        stamps.append(now[0])
    for i, t in enumerate(stamps):
        assert sum(1 for u in stamps if t <= u < t + 60) <= 3, stamps
    assert sleeps, "should have waited"


# ------------------------------------------------------------------ R-02 fixes

def test_root_logger_at_info_never_sees_pincode_or_awb():
    """R2-02: with logging.basicConfig(level=INFO) as in main.py, httpx must not print URLs."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    root = logging.getLogger()
    old = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    try:
        c, _, _ = make_client([
            httpx.Response(200, json={"pincode": "560038", "valid": True, "serviceable": True}),
            httpx.Response(200, json={"data": [{**NDR_ITEM, "awb": "DLVX123"}], "next_page": None}),
            err(500), httpx.Response(200, json={**SHIP, "awb": "DLVX123"}),
        ])
        c.pincode_serviceable("560038")
        c.get_ndr("DLVX123")
        c.get_shipment("DLVX123")
    finally:
        root.removeHandler(handler)
        root.setLevel(old)
    out = stream.getvalue()
    assert "/v1/shipments/{awb}" in out  # the 500 was logged, by template
    assert "560038" not in out and "DLVX123" not in out, out
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


@pytest.mark.parametrize("body,call", [
    ("<html>maintenance</html>", "get_shipment"),
    ({"awb": "OTHER", "next_attempt": None, "timeline": []}, "get_shipment"),
    ({"awb": "AWB1", "next_attempt": None, "timeline": ["x"]}, "get_shipment"),
    ({"awb": "AWB1", "timeline": []}, "get_shipment"),
    ({"awb": "AWB1", "next_attempt": "tomorrow", "timeline": []}, "get_shipment"),
    ({"items": []}, "get_ndr"),
    ("garbage", "get_ndr"),
    ({"data": [], "page": 1}, "get_ndr_page"),
    ({"pincode": "1", "valid": "yes", "serviceable": True}, "pincode_serviceable"),
])
def test_unparseable_reads_are_uncertain_errors(body, call):
    """R2-04: a 2xx of the wrong shape is never parsed into defaults (and never a 404)."""
    resp = httpx.Response(200, text=body) if isinstance(body, str) else httpx.Response(200, json=body)
    c, seen, _ = make_client([resp])
    arg = {"get_shipment": "AWB1", "get_ndr": "AWB1", "get_ndr_page": 1, "pincode_serviceable": "400013"}[call]
    with pytest.raises(TmsError) as e:
        getattr(c, call)(arg)
    assert e.value.retryable and e.value.uncertain and e.value.status is None
    assert "unparseable" in str(e.value)


def test_decoding_error_is_retried_as_uncertain():
    """R2-05: httpx.RequestError subclasses beyond transport errors are caught."""
    c, seen, _ = make_client([httpx.DecodingError("bad gzip"), httpx.Response(200, json={"awb": "AWB1"})])
    out = c.write("rto", "AWB1", {"reason": "r"}, idempotency_key="k")
    assert out.uncertain and out.attempts == 2


def test_redirect_is_not_success():
    """R2-09: only 2xx is success; a 3xx is uncertain and not retried."""
    c, seen, _ = make_client([httpx.Response(302, headers={"Location": "https://elsewhere/"})])
    with pytest.raises(TmsError) as e:
        c.write("rto", "AWB1", {"reason": "r"}, idempotency_key="k")
    assert e.value.status == 302 and e.value.uncertain and not e.value.retryable and len(seen) == 1


def test_giving_up_is_logged_with_code_and_no_url(caplog):
    caplog.set_level(logging.WARNING, logger="tms")
    c, _, _ = make_client([err(503, "INTERNAL")] * 2, max_retries=1)
    with pytest.raises(TmsError):
        c.get_shipment("DLVX999")
    gave_up = [r.getMessage() for r in caplog.records if "gave up" in r.getMessage()]
    assert gave_up and "code=INTERNAL" in gave_up[0] and "DLVX999" not in gave_up[0]
