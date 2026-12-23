"""Turn TMS NDR events into Shipment rows. Safe to call repeatedly with the same event."""
from __future__ import annotations

import json

from sqlmodel import Session, select

from app.models import Conversation, Shipment, TimelineEvent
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


def claim_for_demo(session: Session, shipment: Shipment, raw: dict) -> bool:
    """C8.2: the TMS webhook can store a demo NDR before the create request that made it does.

    Only for the AWB the caller's own `POST /v1/sandbox/ndr` just returned. Takes the row over when
    the webhook is all that has touched it: one timeline event, the webhook's `ndr_received` for the
    same NDR, and no conversation. The row is refreshed from `raw` and that event becomes the demo
    marker (`via: "webhook"` keeps how it arrived). Otherwise False, and nothing is changed.
    """
    events = session.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == shipment.id).limit(2)).all()
    if len(events) != 1 or events[0].type != "ndr_received":
        return False
    try:
        detail = json.loads(events[0].detail_json or "{}")
    except ValueError:
        return False
    data = adapter.normalize_ndr(raw)
    if not isinstance(detail, dict) or detail.get("source") != "webhook" or shipment.ndr_id != data["ndr_id"]:
        return False
    if session.exec(select(Conversation.id).where(Conversation.shipment_id == shipment.id)).first() is not None:
        return False
    items = data.pop("items")
    for k, v in data.items():
        setattr(shipment, k, v)
    shipment.items_json = json.dumps(items, ensure_ascii=False)
    events[0].detail_json = json.dumps({**detail, "source": "demo", "via": "webhook"}, ensure_ascii=False)
    session.add(shipment)
    session.add(events[0])
    session.flush()
    return True


def is_demo_shipment_id(session: Session, shipment_id: int) -> bool:
    """C8 marker: the shipment's earliest `ndr_received` event (lowest id) has `source: "demo"`."""
    ev = session.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == shipment_id,
                                                  TimelineEvent.type == "ndr_received")
                      .order_by(TimelineEvent.id).limit(1)).first()
    if ev is None:
        return False
    try:
        detail = json.loads(ev.detail_json or "{}")
    except ValueError:
        return False
    return isinstance(detail, dict) and detail.get("source") == "demo"


def is_demo_conversation(session: Session, conv: Conversation | None) -> bool:
    """The one C8 rule: a `web` conversation whose shipment the demo created. An `eval` conversation
    is never a demo conversation, even on a demo-created shipment. Re-exported as
    `app.api.demo.is_demo_conversation`; the outbox chaos check uses it too."""
    return conv is not None and conv.channel == "web" and is_demo_shipment_id(session, conv.shipment_id)
