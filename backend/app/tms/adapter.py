"""Every TMS path, header and field name lives here.

Shapes follow the real sandbox as recorded by the B-02 probe
(backend/tests/fixtures/tms/, see FINDINGS.md there). The client is transport-only.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Mapping
from urllib.parse import quote
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def _seg(value: str) -> str:
    """One URL path segment: AWBs and pincodes come from outside, so '/', '?', '#', '..' can't change the route."""
    s = quote(str(value), safe="")
    return s.replace(".", "%2E") if s in (".", "..") else s

AUTH_HEADER = "Authorization"
IDEMPOTENCY_HEADER = "Idempotency-Key"
REPLAY_HEADER = "idempotent-replay"
PAGE_SIZE = 50
DEFAULT_REATTEMPT_NOTE = "Customer confirmed via NDR Rescue"

# Shipment timeline events (GET /v1/shipments/{awb} -> timeline[].event)
EV_DELIVERY_FAILED = "DELIVERY_FAILED"
EV_REATTEMPT_SCHEDULED = "REATTEMPT_SCHEDULED"


def auth_headers(api_key: str) -> dict[str, str]:
    return {AUTH_HEADER: f"Bearer {api_key}"}


def is_replay(headers: Mapping[str, str]) -> bool:
    """A 200 carrying `idempotent-replay: true` is the stored answer to an earlier, successful write."""
    for k, v in headers.items():
        if k.lower() == REPLAY_HEADER:
            return str(v).strip().lower() == "true"
    return False


_LOG_PATTERNS = [
    (re.compile(r"^/v1/pincodes/[^/]+"), "/v1/pincodes/{pincode}"),
    (re.compile(r"^/v1/shipments/[^/]+"), "/v1/shipments/{awb}"),
]


def log_path(path: str) -> str:
    """Path template for logs: never the pincode or AWB itself (R-00 F11)."""
    for pat, repl in _LOG_PATTERNS:
        path = pat.sub(repl, path)
    return path


def parse_error(body: dict | None) -> dict[str, str | None]:
    """Error body `{"error": {"code", "message"}}`; tolerant of anything else."""
    e = (body or {}).get("error")
    if isinstance(e, dict):
        return {"code": e.get("code"), "message": e.get("message")}
    if isinstance(e, str):
        return {"code": e, "message": None}
    return {"code": None, "message": None}


# ---------------------------------------------------------------- reads

def ndr_page(page: int, per_page: int = PAGE_SIZE, status: str | None = "open") -> tuple[str, dict]:
    params: dict[str, Any] = {}
    if status:
        params["status"] = status
    params["page"] = page
    params["per_page"] = per_page
    return "/v1/ndr", params


class ShapeError(ValueError):
    """A 2xx body that is not the shape the TMS documents. Never parsed into defaults:
    the client turns it into an uncertain TmsError, so callers fail closed."""


def parse_ndr_page(body: dict) -> tuple[list[dict], int | None]:
    """Wrapper `{data, page, per_page, total, next_page}`; returns (items, next_page)."""
    if not isinstance(body, dict) or not isinstance(body.get("data"), list) or "next_page" not in body:
        raise ShapeError("unparseable NDR page")
    if not all(isinstance(i, dict) for i in body["data"]):
        raise ShapeError("unparseable NDR page item")
    nxt = body["next_page"]
    if nxt is not None and (not isinstance(nxt, int) or isinstance(nxt, bool)):
        raise ShapeError("unparseable NDR page next_page")
    return list(body["data"]), nxt


def page_meta(body: dict) -> dict[str, Any]:
    return {k: body.get(k) for k in ("page", "per_page", "total", "next_page")}


def ndr_by_awb(awb: str) -> tuple[str, dict]:
    """One NDR by AWB. The TMS ignores `status` with `?awb=`; the item carries `status`."""
    return "/v1/ndr", {"awb": awb}


def parse_ndr_by_awb(body: dict, awb: str) -> dict | None:
    items, _ = parse_ndr_page(body)
    matching = [i for i in items if i.get("awb") == awb]
    return matching[-1] if matching else None


def ndr_status(item: dict) -> str | None:
    """`open` or `closed` on `?awb=` items; paged-feed items have no status."""
    return item.get("status")


def shipment_path(awb: str) -> str:
    return f"/v1/shipments/{_seg(awb)}"


def pincode_path(pincode: str) -> str:
    return f"/v1/pincodes/{_seg(pincode)}"


def check_shipment(body: Any, awb: str) -> dict:
    """GET /v1/shipments/{awb}: the fields the guard and read-back rely on must be there."""
    if not isinstance(body, dict) or body.get("awb") != awb:
        raise ShapeError("unparseable shipment")
    tl = body.get("timeline")
    if not isinstance(tl, list) or not all(isinstance(e, dict) for e in tl):
        raise ShapeError("unparseable shipment timeline")
    if "next_attempt" not in body or not (body["next_attempt"] is None or isinstance(body["next_attempt"], dict)):
        raise ShapeError("unparseable shipment next_attempt")
    return body


def parse_pincode(body: dict) -> dict[str, Any]:
    if not isinstance(body, dict) or not isinstance(body.get("valid"), bool) or not isinstance(body.get("serviceable"), bool):
        raise ShapeError("unparseable pincode")
    return {"pincode": str(body.get("pincode", "")), "valid": body["valid"], "serviceable": body["serviceable"]}


def parse_serviceable(body: dict) -> bool:
    """Serviceable only if the TMS says the pincode is both valid and serviceable."""
    p = parse_pincode(body)
    return p["valid"] and p["serviceable"]


def sandbox_ndr_request(reason_code: str, language: str, customer_name: str) -> tuple[str, str, dict]:
    """Sandbox only: create a fresh NDR (a clone of seed NDR #1 with these fields)."""
    return "POST", "/v1/sandbox/ndr", {"reason_code": reason_code, "language": language, "customer_name": customer_name}


# ---------------------------------------------------------------- writes
# Each returns (method, path, json_body). Action names are ours (C3); paths are the TMS's.

def write_request(action: str, awb: str, payload: dict) -> tuple[str, str, dict]:
    if action == "reattempt":
        return "POST", f"{shipment_path(awb)}/reattempt", {
            "date": payload["date"],
            "slot": payload["slot"],
            "note": payload.get("note") or DEFAULT_REATTEMPT_NOTE,
        }
    if action == "address":
        return "POST", f"{shipment_path(awb)}/address", {
            "line1": payload["line1"],
            "landmark": payload.get("landmark") or "",
            "city": payload.get("city") or "",
            "pincode": payload["pincode"],
        }
    if action == "prepaid":
        return "POST", f"{shipment_path(awb)}/payment-mode", {"mode": "prepaid"}
    if action == "rto":
        return "POST", f"{shipment_path(awb)}/rto", {"reason": payload.get("reason")}
    if action == "opt_out":
        return "POST", f"{shipment_path(awb)}/opt-out", {}
    raise ValueError(f"unknown write action {action}")


# Every 2xx write answers with this summary of the shipment (FINDINGS #4).
WRITE_SUMMARY_KEYS = frozenset({"awb", "status", "next_attempt", "address", "payment_mode", "payment_link", "opted_out"})


def is_write_summary(body: Any) -> bool:
    return isinstance(body, dict) and WRITE_SUMMARY_KEYS <= set(body)


def _dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def write_landed(action: str, payload: dict, shipment: dict) -> bool:
    """Read-back check: is this write visible on the shipment (or a write's summary response)?"""
    if action == "reattempt":
        r = _dict(shipment.get("next_attempt"))
        return r.get("date") == payload["date"] and r.get("slot") == payload["slot"]
    if action == "address":
        a = _dict(shipment.get("address"))
        return str(a.get("pincode")) == str(payload["pincode"]) and a.get("line1") == payload["line1"]
    if action == "prepaid":
        return str(shipment.get("payment_mode") or "").startswith("PREPAID") or bool(shipment.get("payment_link"))
    if action == "rto":
        return shipment.get("status") == "RTO_CONFIRMED"
    if action == "opt_out":
        return shipment.get("opted_out") is True
    return False


_DETAIL_BOOKING = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(morning|afternoon|evening)\b")


def _ist_date(at: Any) -> date | None:
    try:
        return datetime.fromisoformat(str(at).replace("Z", "+00:00")).astimezone(IST).date()
    except ValueError:
        return None


def existing_reattempt(shipment: dict) -> dict | None:
    """The re-attempt already booked for the shipment's current NDR, per the TMS itself.

    The real TMS accepts a second, different re-attempt (it overwrites `next_attempt` and
    appends another REATTEMPT_SCHEDULED), so before booking a different one we must look.
    Booked if:
      - any REATTEMPT_SCHEDULED appears after the latest DELIVERY_FAILED, or
      - `next_attempt` is set and nothing shows it belongs to an earlier NDR (it is only
        ignored when its date is on or before the latest DELIVERY_FAILED, IST).
    Returns {"date", "slot", "count", "source"} or None.
    """
    timeline = shipment.get("timeline")
    timeline = [e for e in timeline if isinstance(e, dict)] if isinstance(timeline, list) else []
    last_fail = None
    for i, ev in enumerate(timeline):
        if ev.get("event") == EV_DELIVERY_FAILED:
            last_fail = i
    since = timeline[last_fail + 1:] if last_fail is not None else timeline
    booked = [ev for ev in since if ev.get("event") == EV_REATTEMPT_SCHEDULED]
    nxt = _dict(shipment.get("next_attempt")) or None

    if booked:
        if nxt:
            return {"date": nxt.get("date"), "slot": nxt.get("slot"), "count": len(booked), "source": "next_attempt"}
        m = _DETAIL_BOOKING.match(str(booked[-1].get("detail") or ""))
        return {"date": m.group(1) if m else None, "slot": m.group(2) if m else None, "count": len(booked), "source": "timeline"}
    if nxt:
        if last_fail is not None:
            fail_day = _ist_date(timeline[last_fail].get("at"))
            try:
                stale = fail_day is not None and date.fromisoformat(str(nxt.get("date"))) <= fail_day
            except ValueError:
                stale = False
            if stale:
                return None
        return {"date": nxt.get("date"), "slot": nxt.get("slot"), "count": 0, "source": "next_attempt"}
    return None


# ---------------------------------------------------------------- normalisation

def normalize_ndr(raw: dict) -> dict[str, Any]:
    """Map a TMS NDR item to our Shipment fields."""
    cust = raw.get("customer") or {}
    addr = raw.get("address") or {}
    attempted = raw.get("attempted_at")
    if isinstance(attempted, str):
        attempted = datetime.fromisoformat(attempted.replace("Z", "+00:00"))
    return {
        "ndr_id": raw["ndr_id"],
        "awb": raw["awb"],
        "brand": raw.get("brand", ""),
        "reason_code": raw.get("reason_code", "UNKNOWN"),
        "courier_remark": raw.get("courier_remark", ""),
        "attempt_no": int(raw.get("attempt_no") or 1),
        "attempted_at": attempted,
        "payment_mode": raw.get("payment_mode", "COD"),
        "cod_amount": float(raw.get("cod_amount") or 0),
        "customer_name": cust.get("name", ""),
        "customer_phone": cust.get("phone", ""),
        "preferred_language": cust.get("preferred_language"),
        "address_line1": addr.get("line1", ""),
        "address_city": addr.get("city", ""),
        "address_pincode": str(addr.get("pincode", "")),
        "items": raw.get("items") or [],
    }
