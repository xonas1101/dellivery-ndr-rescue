"""Every TMS path, header and field name lives here.

The hosted sandbox docs were unreachable while this was built, so the shapes
below follow the local mock (mock_tms/server.py). When the real docs are
available, this is the only file that should need to change.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

AUTH_HEADER = "X-API-Key"
IDEMPOTENCY_HEADER = "Idempotency-Key"
PAGE_SIZE = 50

# ---------------------------------------------------------------- reads

def ndr_page(page: int, page_size: int = PAGE_SIZE) -> tuple[str, dict]:
    return "/v1/ndr-events", {"page": page, "page_size": page_size}


def parse_ndr_page(body: dict) -> tuple[list[dict], int | None]:
    """Returns (items, next_page). Tolerates a few common pagination shapes."""
    items = body.get("data") or body.get("items") or body.get("results") or []
    nxt = body.get("next_page")
    if nxt is None and isinstance(body.get("pagination"), dict):
        nxt = body["pagination"].get("next_page")
    return items, nxt


def shipment_path(awb: str) -> str:
    return f"/v1/shipments/{awb}"


def ndr_from_shipment(body: dict) -> dict | None:
    return body.get("ndr")


def pincode_path(pincode: str) -> str:
    return f"/v1/pincodes/{pincode}"


def parse_serviceable(body: dict) -> bool:
    return bool(body.get("serviceable"))


# ---------------------------------------------------------------- writes
# Each returns (method, path, json_body).

def write_request(action: str, awb: str, payload: dict) -> tuple[str, str, dict]:
    if action == "reattempt":
        return "POST", f"/v1/shipments/{awb}/reattempt", {"date": payload["date"], "slot": payload["slot"]}
    if action == "address":
        body = {"line1": payload["line1"], "landmark": payload.get("landmark"), "pincode": payload["pincode"]}
        if payload.get("city"):
            body["city"] = payload["city"]
        return "POST", f"/v1/shipments/{awb}/address", body
    if action == "prepaid":
        return "POST", f"/v1/shipments/{awb}/prepaid", {}
    if action == "rto":
        return "POST", f"/v1/shipments/{awb}/rto", {"reason": payload.get("reason")}
    if action == "opt_out":
        return "POST", "/v1/opt-outs", {"awb": awb}
    raise ValueError(f"unknown write action {action}")


def write_landed(action: str, payload: dict, shipment: dict) -> bool:
    """Read-back check used when every retry lost its response."""
    if action == "reattempt":
        r = shipment.get("reattempt") or {}
        return r.get("date") == payload["date"] and r.get("slot") == payload["slot"]
    if action == "address":
        a = shipment.get("address") or {}
        return a.get("pincode") == payload["pincode"] and a.get("line1") == payload["line1"]
    if action == "prepaid":
        return bool(shipment.get("payment_link_sent")) or str(shipment.get("payment_mode", "")).startswith("PREPAID")
    if action == "rto":
        return bool(shipment.get("rto")) or shipment.get("status") == "RTO_CONFIRMED"
    if action == "opt_out":
        return bool(shipment.get("opted_out"))
    return False


def existing_reattempt(shipment: dict) -> dict | None:
    return shipment.get("reattempt")


# ---------------------------------------------------------------- normalisation

def normalize_ndr(raw: dict) -> dict[str, Any]:
    """Map a TMS NDR event to our Shipment fields."""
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
