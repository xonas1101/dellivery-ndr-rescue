"""Local stand-in for the Dellivery TMS sandbox.

Built from the kick-off call because the hosted sandbox host does not resolve.
It reproduces the behaviour the TMS engineer described, so our client can be
tested against it:

- NDR feed is paginated, 50 per page.
- 30 requests per minute per API key (429 + Retry-After beyond that).
- Random 500s on any call (CHAOS_500_RATE).
- Writes are deduplicated only when an Idempotency-Key header is sent.
- Some writes commit and then "lose" their response (CHAOS_LOST_WRITE_RATE),
  which is exactly what the organisers' test TMS does.
- Pincode serviceability endpoint; address writes with unserviced pincodes are rejected.
- Opt-out endpoint.
- Converting to prepaid makes the TMS send the payment link.

Every path lives in backend/app/tms/adapter.py on the client side, so swapping
to the real API only touches that file.

Run:  uvicorn mock_tms.server:app --port 8001
"""
from __future__ import annotations

import json
import os
import random
import secrets
import threading
import time
from collections import defaultdict, deque
from copy import deepcopy
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

IST = ZoneInfo("Asia/Kolkata")
DATA_FILE = Path(os.getenv("MOCK_TMS_SEED", Path(__file__).resolve().parent.parent / "data" / "ndr_events.jsonl"))

CHAOS_500_RATE = float(os.getenv("CHAOS_500_RATE", "0.10"))
CHAOS_LOST_WRITE_RATE = float(os.getenv("CHAOS_LOST_WRITE_RATE", "0.20"))
RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "30"))
LATENCY_MS = int(os.getenv("LATENCY_MS", "0"))
PAGE_SIZE = 50
SLOTS = {"morning", "afternoon", "evening"}

# A few pincodes the courier network does not serve, plus a structural rule below.
UNSERVICEABLE = {"110099", "400099", "560099", "600099", "744101", "737101", "194101"}

app = FastAPI(title="Mock Dellivery TMS", version="1.0")


def _load_seed() -> list[dict]:
    with open(DATA_FILE, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


SEED = _load_seed()


class Tenant:
    def __init__(self, tenant_id: str, api_key: str):
        self.tenant_id = tenant_id
        self.api_key = api_key
        self.lock = threading.Lock()
        self.ndrs: list[dict] = deepcopy(SEED)
        self.shipments: dict[str, dict] = {}
        for ev in self.ndrs:
            self.shipments[ev["awb"]] = {
                "awb": ev["awb"],
                "brand": ev["brand"],
                "status": "NDR",
                "payment_mode": ev["payment_mode"],
                "cod_amount": ev["cod_amount"],
                "address": deepcopy(ev["address"]),
                "reattempt": None,
                "rto": None,
                "opted_out": False,
                "payment_link_sent": False,
                "writes": [],  # every applied write, to detect double booking
                "ndr": ev,
            }
        self.idem: dict[str, tuple[int, dict]] = {}
        self.calls: deque[float] = deque()
        self.webhooks: list[str] = []


TENANTS: dict[str, Tenant] = {}
TENANTS_LOCK = threading.Lock()


def _tenant(api_key: str | None) -> Tenant:
    if not api_key or api_key not in TENANTS:
        raise HTTPException(status_code=401, detail={"error": "invalid_api_key"})
    return TENANTS[api_key]


def _api_key(request: Request) -> str | None:
    key = request.headers.get("x-api-key")
    auth = request.headers.get("authorization", "")
    if not key and auth.lower().startswith("bearer "):
        key = auth[7:].strip()
    return key


@app.middleware("http")
async def chaos_and_limits(request: Request, call_next):
    path = request.url.path
    if path.startswith("/v1/") and not path.startswith("/v1/sandbox") and not path.startswith("/v1/_debug"):
        key = _api_key(request)
        if key in TENANTS:
            t = TENANTS[key]
            now = time.monotonic()
            with t.lock:
                while t.calls and now - t.calls[0] > 60:
                    t.calls.popleft()
                if len(t.calls) >= RATE_LIMIT_PER_MIN:
                    retry_after = max(1, int(60 - (now - t.calls[0])) + 1)
                    return JSONResponse(
                        {"error": "rate_limited"},
                        status_code=429,
                        headers={"Retry-After": str(retry_after), "X-RateLimit-Limit": str(RATE_LIMIT_PER_MIN), "X-RateLimit-Remaining": "0"},
                    )
                t.calls.append(now)
                remaining = RATE_LIMIT_PER_MIN - len(t.calls)
            if LATENCY_MS:
                time.sleep(LATENCY_MS / 1000 * random.uniform(0.5, 1.5))
            # Pre-execution 500: nothing happened on the server.
            if random.random() < CHAOS_500_RATE:
                return JSONResponse({"error": "internal_error"}, status_code=500)
            response = await call_next(request)
            response.headers["X-RateLimit-Limit"] = str(RATE_LIMIT_PER_MIN)
            response.headers["X-RateLimit-Remaining"] = str(max(0, remaining))
            return response
    return await call_next(request)


# ---------------------------------------------------------------- sandbox

@app.get("/")
def docs_index():
    return {
        "name": "Mock Dellivery TMS",
        "auth": "X-API-Key: <key>  (Authorization: Bearer <key> also accepted)",
        "create_key": "POST /v1/sandbox/tenants",
        "endpoints": [
            "GET  /v1/ndr-events?page=1&page_size=50",
            "GET  /v1/shipments/{awb}",
            "GET  /v1/pincodes/{pincode}",
            "POST /v1/shipments/{awb}/reattempt   {date, slot}",
            "POST /v1/shipments/{awb}/address     {line1, landmark, pincode}",
            "POST /v1/shipments/{awb}/prepaid     {}",
            "POST /v1/shipments/{awb}/rto         {reason}",
            "POST /v1/opt-outs                    {awb}",
            "POST /v1/webhooks                    {url}",
        ],
        "notes": "Writes accept Idempotency-Key. 30 req/min per key. Random 500s.",
    }


@app.post("/v1/sandbox/tenants", status_code=201)
def create_tenant():
    tenant_id = "tn_" + secrets.token_hex(4)
    api_key = "sk_test_" + secrets.token_hex(16)
    with TENANTS_LOCK:
        TENANTS[api_key] = Tenant(tenant_id, api_key)
    return {"tenant_id": tenant_id, "api_key": api_key}


# ---------------------------------------------------------------- reads

@app.get("/v1/ndr-events")
def list_ndr_events(request: Request, page: int = 1, page_size: int = PAGE_SIZE, since: str | None = None):
    t = _tenant(_api_key(request))
    page_size = max(1, min(page_size, PAGE_SIZE))
    items = t.ndrs
    if since:
        items = [e for e in items if e["attempted_at"] > since]
    total = len(items)
    start = (page - 1) * page_size
    chunk = items[start:start + page_size]
    has_next = start + page_size < total
    return {"data": chunk, "page": page, "page_size": page_size, "total": total, "next_page": page + 1 if has_next else None}


def _public(s: dict) -> dict:
    out = {k: v for k, v in s.items() if k not in ("writes",)}
    return out


@app.get("/v1/shipments/{awb}")
def get_shipment(awb: str, request: Request):
    t = _tenant(_api_key(request))
    s = t.shipments.get(awb)
    if not s:
        raise HTTPException(404, {"error": "shipment_not_found"})
    return _public(s)


def serviceable(pincode: str) -> bool:
    return (
        len(pincode) == 6
        and pincode.isdigit()
        and pincode[0] in "12345678"
        and pincode not in UNSERVICEABLE
    )


@app.get("/v1/pincodes/{pincode}")
def pincode_check(pincode: str, request: Request):
    _tenant(_api_key(request))
    return {"pincode": pincode, "serviceable": serviceable(pincode)}


# ---------------------------------------------------------------- writes

class ReattemptIn(BaseModel):
    date: str
    slot: str


class AddressIn(BaseModel):
    line1: str
    landmark: str | None = None
    pincode: str
    city: str | None = None


class RtoIn(BaseModel):
    reason: str | None = None


class OptOutIn(BaseModel):
    awb: str


class WebhookIn(BaseModel):
    url: str


def _write(t: Tenant, request: Request, idem_key: str | None, fn):
    """Apply a write with optional idempotency and lost-response chaos."""
    with t.lock:
        scope_key = f"{request.method}:{request.url.path}:{idem_key}" if idem_key else None
        if scope_key and scope_key in t.idem:
            status, body = t.idem[scope_key]
            return JSONResponse(body, status_code=status, headers={"Idempotent-Replayed": "true"})
        status, body = fn()
        if scope_key and status < 500:
            t.idem[scope_key] = (status, body)
    if status < 300 and random.random() < CHAOS_LOST_WRITE_RATE:
        # The write committed, but the caller never hears about it.
        return JSONResponse({"error": "upstream_timeout"}, status_code=random.choice([500, 502, 504]))
    return JSONResponse(body, status_code=status)


def _get_ship(t: Tenant, awb: str) -> dict:
    s = t.shipments.get(awb)
    if not s:
        raise HTTPException(404, {"error": "shipment_not_found"})
    return s


@app.post("/v1/shipments/{awb}/reattempt")
def reattempt(awb: str, body: ReattemptIn, request: Request, idempotency_key: str | None = Header(default=None)):
    t = _tenant(_api_key(request))
    s = _get_ship(t, awb)

    def apply():
        if s["rto"]:
            return 409, {"error": "shipment_marked_rto"}
        if body.slot not in SLOTS:
            return 422, {"error": "invalid_slot", "allowed": sorted(SLOTS)}
        try:
            d = date.fromisoformat(body.date)
        except ValueError:
            return 422, {"error": "invalid_date"}
        today = datetime.now(IST).date()
        if d < today or d > today + timedelta(days=3):
            return 422, {"error": "date_out_of_window", "window": [today.isoformat(), (today + timedelta(days=3)).isoformat()]}
        if d.weekday() == 6:
            return 422, {"error": "no_sunday_delivery"}
        s["reattempt"] = {"date": body.date, "slot": body.slot}
        s["status"] = "REATTEMPT_SCHEDULED"
        s["writes"].append({"type": "reattempt", "date": body.date, "slot": body.slot, "at": datetime.now(IST).isoformat()})
        return 200, {"awb": awb, "status": s["status"], "reattempt": s["reattempt"]}

    return _write(t, request, idempotency_key, apply)


@app.post("/v1/shipments/{awb}/address")
def update_address(awb: str, body: AddressIn, request: Request, idempotency_key: str | None = Header(default=None)):
    t = _tenant(_api_key(request))
    s = _get_ship(t, awb)

    def apply():
        if not serviceable(body.pincode):
            return 422, {"error": "pincode_not_serviceable", "pincode": body.pincode}
        s["address"] = {"line1": body.line1, "landmark": body.landmark, "pincode": body.pincode, "city": body.city or s["address"].get("city")}
        s["status"] = "ADDRESS_UPDATED"
        s["writes"].append({"type": "address", **body.model_dump(), "at": datetime.now(IST).isoformat()})
        return 200, {"awb": awb, "status": s["status"], "address": s["address"]}

    return _write(t, request, idempotency_key, apply)


@app.post("/v1/shipments/{awb}/prepaid")
def to_prepaid(awb: str, request: Request, idempotency_key: str | None = Header(default=None)):
    t = _tenant(_api_key(request))
    s = _get_ship(t, awb)

    def apply():
        s["payment_mode"] = "PREPAID_PENDING"
        s["payment_link_sent"] = True
        s["status"] = "PAYMENT_LINK_SENT"
        s["writes"].append({"type": "prepaid", "at": datetime.now(IST).isoformat()})
        return 200, {"awb": awb, "status": s["status"], "payment_link_sent": True}

    return _write(t, request, idempotency_key, apply)


@app.post("/v1/shipments/{awb}/rto")
def mark_rto(awb: str, body: RtoIn, request: Request, idempotency_key: str | None = Header(default=None)):
    t = _tenant(_api_key(request))
    s = _get_ship(t, awb)

    def apply():
        s["rto"] = {"reason": body.reason}
        s["status"] = "RTO_CONFIRMED"
        s["writes"].append({"type": "rto", "reason": body.reason, "at": datetime.now(IST).isoformat()})
        return 200, {"awb": awb, "status": s["status"]}

    return _write(t, request, idempotency_key, apply)


@app.post("/v1/opt-outs")
def opt_out(body: OptOutIn, request: Request, idempotency_key: str | None = Header(default=None)):
    t = _tenant(_api_key(request))
    s = _get_ship(t, body.awb)

    def apply():
        s["opted_out"] = True
        s["writes"].append({"type": "opt_out", "at": datetime.now(IST).isoformat()})
        return 200, {"awb": body.awb, "opted_out": True}

    return _write(t, request, idempotency_key, apply)


@app.post("/v1/webhooks", status_code=201)
def register_webhook(body: WebhookIn, request: Request):
    t = _tenant(_api_key(request))
    t.webhooks.append(body.url)
    return {"url": body.url, "events": ["ndr.created"]}


# ---------------------------------------------------------------- test-only inspection

@app.get("/v1/_debug/shipments/{awb}")
def debug_shipment(awb: str, api_key: str):
    t = _tenant(api_key)
    return _get_ship(t, awb)


@app.get("/v1/_debug/stats")
def debug_stats(api_key: str):
    t = _tenant(api_key)
    counts: dict[str, int] = defaultdict(int)
    double_booked = []
    for awb, s in t.shipments.items():
        for w in s["writes"]:
            counts[w["type"]] += 1
        n = sum(1 for w in s["writes"] if w["type"] == "reattempt")
        if n > 1:
            double_booked.append(awb)
    return {"writes": counts, "double_booked_awbs": double_booked}
