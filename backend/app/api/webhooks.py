"""TMS webhook receiver: a fast path only. The poller still catches anything it drops."""
from fastapi import APIRouter, Depends
from sqlmodel import Session

from app.config import get_settings
from app.db import get_session
from app.ingest.service import upsert_ndr
from app.tms.client import key_fingerprint

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


@router.post("/tms/ndr")
def tms_ndr_webhook(event: dict, session: Session = Depends(get_session)):
    raw = event.get("data", event)
    tenant = key_fingerprint(get_settings().tms_api_key or "default")
    shipment, is_new = upsert_ndr(session, tenant, raw, source="webhook")
    session.commit()
    return {"ok": True, "awb": shipment.awb, "new": is_new}
