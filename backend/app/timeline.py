import json

from sqlmodel import Session

from app.models import TimelineEvent


def add_event(session: Session, shipment_id: int, type_: str, detail: dict | None = None, conversation_id: str | None = None) -> TimelineEvent:
    ev = TimelineEvent(
        shipment_id=shipment_id,
        conversation_id=conversation_id,
        type=type_,
        detail_json=json.dumps(detail or {}, ensure_ascii=False, default=str),
    )
    session.add(ev)
    session.flush()
    return ev
