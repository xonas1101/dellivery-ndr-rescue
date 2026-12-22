"""Local stand-in for the Dellivery TMS sandbox.

Mirrors the real sandbox as recorded by the B-02 probe
(backend/tests/fixtures/tms/FINDINGS.md): paths, Bearer auth, list wrapper,
shipment shape and timeline, error shape `{"error": {"code", "message"}}`,
the `idempotent-replay: true` header, pincode `{pincode, valid, serviceable}`,
and `POST /v1/sandbox/ndr` (a clone of seed NDR #1, appended to the end of the feed).

Like the real TMS it ACCEPTS a second, different re-attempt (overwrites
`next_attempt`, appends another REATTEMPT_SCHEDULED), so our guard is what the
tests exercise. A double booking is > 1 REATTEMPT_SCHEDULED after the latest
DELIVERY_FAILED (`/v1/_debug/stats`).

Failure injection (module globals, env-configurable, monkeypatchable, or
`POST /v1/_debug/chaos`):
- CHAOS_500_RATE: random 500 before anything happens.
- CHAOS_LOST_WRITE_RATE: a write commits, then its response is lost (5xx).
- FORCE_REPLAY_409: a replayed Idempotency-Key gets 409 instead of the stored answer.
- FAIL_READBACK: GET /v1/shipments/{awb} returns 500 once that shipment has been written.
- FAIL_NEXT_WRITES: the next N shipment writes get a 500 before anything happens.
- RATE_LIMIT_PER_MIN: per key (429 + Retry-After).
- HANG_WRITE_RATE / HANG_S: "commit then hang" (B-04, D10). A shipment write (new or a
  replay) is applied, then its response is held for HANG_S seconds, past the client's
  timeout. Set HANG_RELEASE to end every hang at once (test teardown).
- FORCE_429_RETRY_AFTER: when > 0, every TMS request gets 429 with that Retry-After.

Modelled where the real TMS is unverified: closed NDRs leave `status=open`;
address writes need a valid, serviceable pincode (422 otherwise); 422 for a
bad date or slot; 409 for a re-attempt on an RTO'd shipment.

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
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

IST = ZoneInfo("Asia/Kolkata")
DATA_FILE = Path(os.getenv("MOCK_TMS_SEED", Path(__file__).resolve().parent.parent / "data" / "ndr_events.jsonl"))

CHAOS_500_RATE = float(os.getenv("CHAOS_500_RATE", "0.10"))
CHAOS_LOST_WRITE_RATE = float(os.getenv("CHAOS_LOST_WRITE_RATE", "0.20"))
FORCE_REPLAY_409 = os.getenv("FORCE_REPLAY_409", "0") == "1"
FAIL_READBACK = os.getenv("FAIL_READBACK", "0") == "1"
FAIL_NEXT_WRITES = int(os.getenv("FAIL_NEXT_WRITES", "0"))
RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "30"))
LATENCY_MS = int(os.getenv("LATENCY_MS", "0"))
HANG_WRITE_RATE = float(os.getenv("HANG_WRITE_RATE", "0"))
HANG_S = float(os.getenv("HANG_S", "30"))
FORCE_429_RETRY_AFTER = int(os.getenv("FORCE_429_RETRY_AFTER", "0"))
HANG_RELEASE = threading.Event()
PAGE_SIZE = 50
SLOTS = {"morning", "afternoon", "evening"}
LANGUAGES = {"en", "hi", "ta", "hinglish"}
REASONS = {"CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED", "CUSTOMER_REFUSED", "COD_NOT_READY"}
PAY_LINK = "https://pay.dellivery.example/{awb}"

# A few pincodes the courier network does not serve, plus a structural rule below.
UNSERVICEABLE = {"110099", "400099", "560099", "600099", "744101", "737101", "194101"}

app = FastAPI(title="Mock Dellivery TMS", version="2.0")


def _load_seed() -> list[dict]:
    with open(DATA_FILE, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


SEED = _load_seed()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def err(status: int, code: str, message: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


class TmsFail(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


@app.exception_handler(TmsFail)
async def _tms_fail(_: Request, e: TmsFail):
    return err(e.status, e.code, e.message)


@app.exception_handler(StarletteHTTPException)
async def _http_exc(_: Request, e: StarletteHTTPException):
    return err(e.status_code, "NOT_FOUND" if e.status_code == 404 else "ERROR", str(e.detail))


@app.exception_handler(RequestValidationError)
async def _validation(_: Request, e: RequestValidationError):
    return err(422, "INVALID_REQUEST", "Invalid request body or parameters")


class Tenant:
    def __init__(self, tenant_id: str, api_key: str, name: str | None = None):
        self.tenant_id = tenant_id
        self.api_key = api_key
        self.name = name
        self.lock = threading.Lock()
        self.ndrs: list[dict] = []  # feed order: seed first, sandbox NDRs appended
        self.ndr_status: dict[str, str] = {}  # ndr_id -> open | closed
        self.shipments: dict[str, dict] = {}
        for ev in SEED:
            self._add_ndr(deepcopy(ev))
        self.idem: dict[str, tuple[int, dict]] = {}
        self.calls: deque[float] = deque()
        self.webhooks: list[str] = []

    def _add_ndr(self, ev: dict) -> None:
        self.ndrs.append(ev)
        self.ndr_status[ev["ndr_id"]] = "open"
        s = self.shipments.get(ev["awb"])
        failed = {"at": ev["attempted_at"], "event": "DELIVERY_FAILED", "detail": ev["reason_code"]}
        if s is None:
            self.shipments[ev["awb"]] = {
                "awb": ev["awb"],
                "brand": ev["brand"],
                "status": "NDR",
                "payment_mode": ev["payment_mode"],
                "cod_amount": ev["cod_amount"],
                "address": deepcopy(ev["address"]),
                "next_attempt": None,
                "opted_out": False,
                "timeline": [failed],
                "payment_link": None,  # shown only once set
                "_ndr_id": ev["ndr_id"],
                "_writes": [],  # every applied write, for /v1/_debug/stats
            }
        else:
            s["status"] = "NDR"
            s["next_attempt"] = None
            s["timeline"].append(failed)
            self.ndr_status[s["_ndr_id"]] = "closed"
            s["_ndr_id"] = ev["ndr_id"]

    def close_ndr(self, s: dict) -> None:
        self.ndr_status[s["_ndr_id"]] = "closed"


TENANTS: dict[str, Tenant] = {}
TENANTS_LOCK = threading.Lock()


def _api_key(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip() or None
    return None


def _tenant(request: Request) -> Tenant:
    t = TENANTS.get(_api_key(request) or "")
    if t is None:
        raise TmsFail(401, "UNAUTHORIZED", "Missing or invalid API key")
    return t


def _debug_tenant(api_key: str) -> Tenant:
    t = TENANTS.get(api_key)
    if t is None:
        raise TmsFail(401, "UNAUTHORIZED", "Missing or invalid API key")
    return t


def _is_shipment_write(request: Request) -> bool:
    return request.method == "POST" and request.url.path.startswith("/v1/shipments/")


@app.middleware("http")
async def chaos_and_limits(request: Request, call_next):
    global FAIL_NEXT_WRITES
    path = request.url.path
    if path.startswith("/v1/") and not path.startswith("/v1/sandbox") and not path.startswith("/v1/_debug"):
        t = TENANTS.get(_api_key(request) or "")
        if t is not None:
            if FORCE_429_RETRY_AFTER > 0:
                return err(429, "RATE_LIMITED", "Too many requests", headers={"Retry-After": str(FORCE_429_RETRY_AFTER)})
            now = time.monotonic()
            with t.lock:
                while t.calls and now - t.calls[0] > 60:
                    t.calls.popleft()
                if len(t.calls) >= RATE_LIMIT_PER_MIN:
                    retry_after = max(1, int(60 - (now - t.calls[0])) + 1)
                    return err(429, "RATE_LIMITED", "Too many requests", headers={"Retry-After": str(retry_after)})
                t.calls.append(now)
            if LATENCY_MS:
                time.sleep(LATENCY_MS / 1000 * random.uniform(0.5, 1.5))
            if _is_shipment_write(request) and FAIL_NEXT_WRITES > 0:
                FAIL_NEXT_WRITES -= 1
                return err(500, "INTERNAL", "Upstream timeout")
            # Pre-execution 500: nothing happened on the server.
            if random.random() < CHAOS_500_RATE:
                return err(500, "INTERNAL", "Upstream timeout")
    return await call_next(request)


# ---------------------------------------------------------------- docs and sandbox

DOCS = """Mock Dellivery TMS API (local stand-in for the sandbox)
Auth: Authorization: Bearer <key>. Get a key: POST /v1/sandbox/tenants {"name"}.
Limits: RATE_LIMIT_PER_MIN requests per minute per key (429 + Retry-After). The service is flaky; retry 5xx.
GET  /v1/ndr?status=open|closed&page=1&per_page=50     NDR events, paginated (next_page null at the end); ?awb= for one
GET  /v1/shipments/{awb}                                shipment, status and timeline
POST /v1/shipments/{awb}/reattempt  {"date":"YYYY-MM-DD","slot":"morning|afternoon|evening","note"}
POST /v1/shipments/{awb}/address    {"line1","landmark","city","pincode"}
POST /v1/shipments/{awb}/payment-mode {"mode":"prepaid"}
POST /v1/shipments/{awb}/rto        {"reason"}
POST /v1/shipments/{awb}/opt-out    {}
GET  /v1/pincodes/{pincode}         serviceability
POST /v1/webhooks {"url"}           receive ndr.created events
POST /v1/sandbox/ndr {"reason_code","language","customer_name"}  create a fresh NDR for testing
Writes accept an Idempotency-Key header. Re-attempt dates: today to 3 days ahead (IST), not Sunday.
Test only: GET /v1/_debug/stats?api_key=, GET /v1/_debug/shipments/{awb}?api_key=,
POST /v1/_debug/shipments/{awb}/delivery_failed?api_key=, GET|POST /v1/_debug/chaos
"""


@app.get("/", response_class=PlainTextResponse)
def docs_index():
    return DOCS


class TenantIn(BaseModel):
    name: str | None = None


@app.post("/v1/sandbox/tenants", status_code=201)
def create_tenant(body: TenantIn | None = None):
    tenant_id = "tn_" + secrets.token_hex(4)
    api_key = "sk_test_" + secrets.token_hex(16)
    with TENANTS_LOCK:
        TENANTS[api_key] = Tenant(tenant_id, api_key, body.name if body else None)
    return {"tenant_id": tenant_id, "api_key": api_key}


class SandboxNdrIn(BaseModel):
    reason_code: str
    language: str
    customer_name: str


@app.post("/v1/sandbox/ndr", status_code=201)
def create_sandbox_ndr(body: SandboxNdrIn, request: Request, idempotency_key: str | None = Header(default=None)):
    """A clone of seed NDR #1 (same phone, address, brand, remark) with new ids and these fields."""
    t = _tenant(request)
    if body.language not in LANGUAGES:
        raise TmsFail(422, "INVALID_REQUEST", "language must be one of en, hi, ta, hinglish")
    if body.reason_code not in REASONS:
        raise TmsFail(422, "INVALID_REQUEST", "unknown reason_code")

    def apply():
        ev = deepcopy(SEED[0])
        ev.update({
            "ndr_id": "NDRS" + secrets.token_hex(4).upper(),
            "awb": "DLVS" + secrets.token_hex(4).upper(),
            "reason_code": body.reason_code,
            "attempted_at": _now_iso(),
        })
        ev["customer"]["name"] = body.customer_name
        ev["customer"]["preferred_language"] = body.language
        t._add_ndr(ev)
        return 201, deepcopy(ev)

    return _idempotent(t, request, idempotency_key, apply, lossy=False)


# ---------------------------------------------------------------- reads

@app.get("/v1/ndr")
def list_ndr(request: Request, status: str | None = None, page: int = 1, per_page: int = PAGE_SIZE, awb: str | None = None):
    t = _tenant(request)
    with t.lock:
        if awb:
            # `status` is ignored with ?awb=; the item carries its status.
            matches = [e for e in t.ndrs if e["awb"] == awb][-1:]
            data = [{**deepcopy(e), "status": t.ndr_status[e["ndr_id"]]} for e in matches]
            return {"data": data, "page": 1, "per_page": 1, "total": len(data), "next_page": None}
        items = t.ndrs if status is None else [e for e in t.ndrs if t.ndr_status[e["ndr_id"]] == status]
        per_page = max(1, min(per_page, PAGE_SIZE))
        page = max(1, page)
        total = len(items)
        start = (page - 1) * per_page
        chunk = deepcopy(items[start:start + per_page])
    return {"data": chunk, "page": page, "per_page": per_page, "total": total, "next_page": page + 1 if start + per_page < total else None}


def _public(s: dict) -> dict:
    out = {k: deepcopy(v) for k, v in s.items() if not k.startswith("_")}
    if out.get("payment_link") is None:
        out.pop("payment_link", None)
    return out


def _summary(awb: str, s: dict) -> dict:
    return {
        "awb": awb,
        "status": s["status"],
        "next_attempt": deepcopy(s["next_attempt"]),
        "address": deepcopy(s["address"]),
        "payment_mode": s["payment_mode"],
        "payment_link": s["payment_link"],
        "opted_out": s["opted_out"],
    }


def _get_ship(t: Tenant, awb: str) -> dict:
    s = t.shipments.get(awb)
    if not s:
        raise TmsFail(404, "NOT_FOUND", "No such shipment")
    return s


@app.get("/v1/shipments/{awb}")
def get_shipment(awb: str, request: Request):
    t = _tenant(request)
    s = _get_ship(t, awb)
    if FAIL_READBACK and s["_writes"]:
        return err(500, "INTERNAL", "Upstream timeout")
    with t.lock:
        return _public(s)


def pincode_info(pincode: str) -> dict:
    valid = len(pincode) == 6 and pincode.isdigit() and pincode[0] in "12345678"
    return {"pincode": pincode, "valid": valid, "serviceable": valid and pincode not in UNSERVICEABLE}


@app.get("/v1/pincodes/{pincode}")
def pincode_check(pincode: str, request: Request):
    _tenant(request)
    return pincode_info(pincode)


# ---------------------------------------------------------------- writes

class ReattemptIn(BaseModel):
    date: str
    slot: str
    note: str | None = None


class AddressIn(BaseModel):
    line1: str
    landmark: str | None = None
    city: str | None = None
    pincode: str


class PaymentModeIn(BaseModel):
    mode: str


class RtoIn(BaseModel):
    reason: str | None = None


class WebhookIn(BaseModel):
    url: str


def _idempotent(t: Tenant, request: Request, idem_key: str | None, fn, lossy: bool = True):
    """Apply a write once per Idempotency-Key; replays return the stored answer + `idempotent-replay: true`."""
    replay = None
    with t.lock:
        scope_key = f"{request.url.path}:{idem_key}" if idem_key else None
        if scope_key and scope_key in t.idem:
            if FORCE_REPLAY_409:
                replay = err(409, "IDEMPOTENCY_CONFLICT", "Idempotency key already used")
            else:
                status, body = t.idem[scope_key]
                replay = JSONResponse(body, status_code=status, headers={"idempotent-replay": "true"})
        else:
            status, body = fn()
            if scope_key and status < 500:
                t.idem[scope_key] = (status, body)
    _maybe_hang(lossy)  # outside the tenant lock: reads keep answering during a hang
    if replay is not None:
        return replay
    if lossy and status < 300 and random.random() < CHAOS_LOST_WRITE_RATE:
        # The write committed, but the caller never hears about it.
        return err(random.choice([500, 502, 504]), "INTERNAL", "Upstream timeout")
    return JSONResponse(body, status_code=status)


def _maybe_hang(is_shipment_write: bool) -> None:
    """Commit then hang: the write is already applied (outside the tenant lock, so reads
    still answer); the response is held past the client's timeout."""
    if is_shipment_write and HANG_WRITE_RATE > 0 and random.random() < HANG_WRITE_RATE:
        HANG_RELEASE.wait(HANG_S)


def _fail(status: int, code: str, message: str) -> tuple[int, dict]:
    return status, {"error": {"code": code, "message": message}}


def _event(s: dict, event: str, detail: str) -> None:
    s["timeline"].append({"at": _now_iso(), "event": event, "detail": detail})


def _record(s: dict, kind: str, **extra: Any) -> None:
    s["_writes"].append({"type": kind, "at": _now_iso(), **extra})


@app.post("/v1/shipments/{awb}/reattempt")
def reattempt(awb: str, body: ReattemptIn, request: Request, idempotency_key: str | None = Header(default=None)):
    t = _tenant(request)
    s = _get_ship(t, awb)

    def apply():
        if s["status"] == "RTO_CONFIRMED":
            return _fail(409, "CONFLICT", "Shipment is marked RTO")
        if body.slot not in SLOTS:
            return _fail(422, "INVALID_SLOT", "slot must be morning, afternoon or evening")
        try:
            d = date.fromisoformat(body.date)
        except ValueError:
            return _fail(422, "INVALID_DATE", "date must be YYYY-MM-DD")
        today = datetime.now(IST).date()
        if d < today or d > today + timedelta(days=3):
            return _fail(422, "INVALID_DATE", "Re-attempt dates: today to 3 days ahead (IST)")
        if d.weekday() == 6:
            return _fail(422, "INVALID_DATE", "No delivery on Sunday")
        # Like the real TMS: a second, different booking is accepted and overwrites next_attempt.
        s["next_attempt"] = {"date": body.date, "slot": body.slot}
        s["status"] = "REATTEMPT_SCHEDULED"
        _event(s, "REATTEMPT_SCHEDULED", f"{body.date} {body.slot}: {body.note}" if body.note else f"{body.date} {body.slot}")
        _record(s, "reattempt", date=body.date, slot=body.slot)
        t.close_ndr(s)
        return 200, _summary(awb, s)

    return _idempotent(t, request, idempotency_key, apply)


@app.post("/v1/shipments/{awb}/address")
def update_address(awb: str, body: AddressIn, request: Request, idempotency_key: str | None = Header(default=None)):
    t = _tenant(request)
    s = _get_ship(t, awb)

    def apply():
        info = pincode_info(body.pincode)
        if not info["valid"]:
            return _fail(422, "INVALID_PINCODE", "Pincode is not valid")
        if not info["serviceable"]:
            return _fail(422, "PINCODE_NOT_SERVICEABLE", "Pincode is not serviceable")
        s["address"] = {"line1": body.line1, "landmark": body.landmark, "city": body.city or s["address"].get("city"), "pincode": body.pincode}
        _event(s, "ADDRESS_UPDATED", f"{body.line1}, {body.pincode}")
        _record(s, "address")
        return 200, _summary(awb, s)

    return _idempotent(t, request, idempotency_key, apply)


@app.post("/v1/shipments/{awb}/payment-mode")
def payment_mode(awb: str, body: PaymentModeIn, request: Request, idempotency_key: str | None = Header(default=None)):
    t = _tenant(request)
    s = _get_ship(t, awb)

    def apply():
        if body.mode != "prepaid":
            return _fail(422, "INVALID_REQUEST", "mode must be prepaid")
        s["payment_mode"] = "PREPAID_PENDING"
        s["payment_link"] = PAY_LINK.format(awb=awb)
        _event(s, "PAYMENT_LINK_SENT", s["payment_link"])
        _record(s, "prepaid")
        return 200, _summary(awb, s)

    return _idempotent(t, request, idempotency_key, apply)


@app.post("/v1/shipments/{awb}/rto")
def mark_rto(awb: str, body: RtoIn, request: Request, idempotency_key: str | None = Header(default=None)):
    t = _tenant(request)
    s = _get_ship(t, awb)

    def apply():
        s["status"] = "RTO_CONFIRMED"
        _event(s, "RTO_CONFIRMED", body.reason or "")
        _record(s, "rto")
        t.close_ndr(s)
        return 200, _summary(awb, s)

    return _idempotent(t, request, idempotency_key, apply)


@app.post("/v1/shipments/{awb}/opt-out")
def opt_out(awb: str, request: Request, idempotency_key: str | None = Header(default=None)):
    t = _tenant(request)
    s = _get_ship(t, awb)

    def apply():
        s["opted_out"] = True
        _event(s, "CUSTOMER_OPTED_OUT", "")
        _record(s, "opt_out")
        return 200, _summary(awb, s)

    return _idempotent(t, request, idempotency_key, apply)


@app.post("/v1/webhooks", status_code=201)
def register_webhook(body: WebhookIn, request: Request):
    t = _tenant(request)
    t.webhooks.append(body.url)
    return {"url": body.url, "events": ["ndr.created"]}


# ---------------------------------------------------------------- test-only inspection and control

def reattempts_since_failure(s: dict) -> int:
    n = 0
    for ev in s["timeline"]:
        if ev["event"] == "DELIVERY_FAILED":
            n = 0
        elif ev["event"] == "REATTEMPT_SCHEDULED":
            n += 1
    return n


@app.get("/v1/_debug/shipments/{awb}")
def debug_shipment(awb: str, api_key: str):
    t = _debug_tenant(api_key)
    s = _get_ship(t, awb)
    with t.lock:
        return {**_public(s), "ndr_id": s["_ndr_id"], "writes": deepcopy(s["_writes"]), "reattempts_since_failure": reattempts_since_failure(s)}


@app.post("/v1/_debug/shipments/{awb}/delivery_failed")
def debug_delivery_failed(awb: str, api_key: str, reason_code: str | None = None):
    """The scheduled re-attempt happened and failed: a new DELIVERY_FAILED and a new NDR for the AWB."""
    t = _debug_tenant(api_key)
    s = _get_ship(t, awb)
    with t.lock:
        prev = next(e for e in reversed(t.ndrs) if e["awb"] == awb)
        ev = deepcopy(prev)
        ev.update({
            "ndr_id": "NDRS" + secrets.token_hex(4).upper(),
            "reason_code": reason_code or prev["reason_code"],
            "attempt_no": int(prev.get("attempt_no") or 1) + 1,
            "attempted_at": _now_iso(),
            "address": deepcopy(s["address"]),
        })
        t._add_ndr(ev)
        return deepcopy(ev)


@app.get("/v1/_debug/stats")
def debug_stats(api_key: str):
    t = _debug_tenant(api_key)
    counts: dict[str, int] = defaultdict(int)
    double_booked = []
    with t.lock:
        for awb, s in t.shipments.items():
            for w in s["_writes"]:
                counts[w["type"]] += 1
            if reattempts_since_failure(s) > 1:
                double_booked.append(awb)
    return {"writes": counts, "double_booked_awbs": double_booked}


_CHAOS_KNOBS = ("CHAOS_500_RATE", "CHAOS_LOST_WRITE_RATE", "FORCE_REPLAY_409", "FAIL_READBACK", "FAIL_NEXT_WRITES", "RATE_LIMIT_PER_MIN", "LATENCY_MS",
                "HANG_WRITE_RATE", "HANG_S", "FORCE_429_RETRY_AFTER")


def _chaos_state() -> dict:
    return {k.lower(): globals()[k] for k in _CHAOS_KNOBS}


@app.get("/v1/_debug/chaos")
def get_chaos():
    return _chaos_state()


@app.post("/v1/_debug/chaos")
def set_chaos(settings: dict):
    """Process-wide failure knobs, e.g. {"chaos_lost_write_rate": 0.5, "force_replay_409": true}."""
    for k in _CHAOS_KNOBS:
        if k.lower() in settings:
            v = settings[k.lower()]
            cur = globals()[k]
            globals()[k] = (v in (True, 1, "1", "true", "True")) if isinstance(cur, bool) else type(cur)(v)
    return _chaos_state()
