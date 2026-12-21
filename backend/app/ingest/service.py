"""Turn TMS NDR events into Shipment rows. Safe to call repeatedly with the same event."""
from __future__ import annotations

import json

from sqlmodel import Session, select

from app.models import Shipment
from app.timeline import add_event
from app.tms import adapter


def upsert_ndr(session: Session, tenant: str, raw: dict, source: str = "poll") -> tuple[Shipment, bool]:
    """Returns (shipment, is_new_ndr)."""
    data = adapter.normalize_ndr(raw)
    items = data.pop("items")
    existing = session.exec(select(Shipment).where(Shipment.tenant == tenant, Shipment.awb == data["awb"])).first()
    if existing and (existing.ndr_id == data["ndr_id"] or data["attempt_no"] < existing.attempt_no):
        # Same event again, or an older one arriving late: nothing to do.
        return existing, False
    if existing:
        # A newer NDR for the same AWB (e.g. second failed attempt): refresh it.
        for k, v in data.items():
            setattr(existing, k, v)
        existing.items_json = json.dumps(items, ensure_ascii=False)
        existing.tms_status = "NDR"
        shipment = existing
    else:
        shipment = Shipment(tenant=tenant, items_json=json.dumps(items, ensure_ascii=False), **data)
    session.add(shipment)
    session.flush()
    add_event(session, shipment.id, "ndr_received", {
        "ndr_id": shipment.ndr_id,
        "reason_code": shipment.reason_code,
        "courier_remark": shipment.courier_remark,
        "attempt_no": shipment.attempt_no,
        "source": source,
    })
    return shipment, True
