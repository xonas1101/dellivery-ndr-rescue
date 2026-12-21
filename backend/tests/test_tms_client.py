"""Unit tests for retry, rate limiting and pagination, using a scripted transport."""
import httpx
import pytest

from app.tms.client import RateLimiter, TmsClient, TmsError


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


def test_retries_5xx_then_succeeds_with_same_idempotency_key():
    c, seen, sleeps = make_client([httpx.Response(500), httpx.Response(503), httpx.Response(200, json={"ok": True})])
    out = c.write("reattempt", "AWB1", {"date": "2026-12-22", "slot": "morning"}, idempotency_key="k-123")
    assert out == {"ok": True}
    assert len(seen) == 3
    assert {r.headers["Idempotency-Key"] for r in seen} == {"k-123"}
    assert all(r.headers["X-API-Key"] == "sk_test_unit" for r in seen)
    assert len(sleeps) == 2  # backed off between attempts


def test_429_honours_retry_after():
    c, seen, sleeps = make_client([httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, json={})])
    c.get_shipment("AWB1")
    assert sleeps == [7.0]
    assert c.stats["rate_limited"] == 1


def test_4xx_is_not_retried():
    c, seen, _ = make_client([httpx.Response(422, json={"error": "pincode_not_serviceable"})])
    with pytest.raises(TmsError) as e:
        c.write("address", "AWB1", {"line1": "x", "pincode": "999999"}, idempotency_key="k")
    assert e.value.status == 422 and not e.value.retryable
    assert e.value.body["error"] == "pincode_not_serviceable"
    assert len(seen) == 1


def test_network_errors_are_retried():
    c, seen, _ = make_client([httpx.ConnectTimeout("boom"), httpx.ReadTimeout("boom"), httpx.Response(200, json={"serviceable": True})])
    assert c.pincode_serviceable("560038") is True
    assert len(seen) == 3


def test_gives_up_after_max_retries():
    c, seen, _ = make_client([httpx.Response(500)] * 3, max_retries=2)
    with pytest.raises(TmsError) as e:
        c.get_shipment("AWB1")
    assert e.value.retryable and len(seen) == 3


def test_pagination_follows_next_page():
    pages = [
        httpx.Response(200, json={"data": [{"awb": "A"}, {"awb": "B"}], "next_page": 2}),
        httpx.Response(200, json={"data": [{"awb": "C"}], "next_page": 3}),
        httpx.Response(200, json={"data": [{"awb": "D"}], "next_page": None}),
    ]
    c, seen, _ = make_client(pages)
    assert [e["awb"] for e in c.iter_ndr_events()] == ["A", "B", "C", "D"]
    assert [r.url.params["page"] for r in seen] == ["1", "2", "3"]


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
