"""Database tables.

PII rule: customer phone and address live only in `shipment`. Everything that
can reach an LLM or a log goes through app.safety.pii first.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Field, SQLModel, UniqueConstraint


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Shipment(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("tenant", "awb"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    tenant: str = Field(index=True)  # hash of the TMS key, "default" for the poller key
    awb: str = Field(index=True)
    ndr_id: str = Field(index=True)
    brand: str = Field(index=True)
    reason_code: str = Field(index=True)
    courier_remark: str = ""
    attempt_no: int = 1
    attempted_at: datetime
    payment_mode: str = "COD"
    cod_amount: float = 0
    customer_name: str = ""
    customer_phone: str = ""
    preferred_language: Optional[str] = None
    address_line1: str = ""
    address_city: str = ""
    address_pincode: str = ""
    items_json: str = "[]"
    tms_status: str = "NDR"
    created_at: datetime = Field(default_factory=utcnow)


class Conversation(SQLModel, table=True):
    id: str = Field(primary_key=True)
    shipment_id: int = Field(foreign_key="shipment.id", index=True)
    awb: str = Field(index=True)
    brand: str = Field(index=True)
    reason_code: str = Field(index=True)
    channel: str = "web"  # web | eval
    state: str = Field(default="OPENED", index=True)
    language: str = "en"  # en | hi | hinglish | ta
    context_json: str = "{}"  # slots collected so far, pending confirmation
    outcome: Optional[str] = Field(default=None, index=True)  # reattempt | address_update | prepaid | rto | opt_out | closed | handoff
    outcome_json: str = "{}"
    agent_paused: bool = False  # human takeover
    taken_over_by: Optional[str] = None
    reminder_sent_at: Optional[datetime] = None
    tms_api_key: Optional[str] = None  # per-conversation key for eval tenants
    created_at: datetime = Field(default_factory=utcnow, index=True)
    first_contact_at: Optional[datetime] = None
    last_customer_at: Optional[datetime] = None
    last_agent_at: Optional[datetime] = None
    resolved_at: Optional[datetime] = None


class Message(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    conversation_id: str = Field(foreign_key="conversation.id", index=True)
    role: str  # agent | customer | ops | system
    text: str
    language: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow, index=True)


class TimelineEvent(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    shipment_id: int = Field(foreign_key="shipment.id", index=True)
    conversation_id: Optional[str] = Field(default=None, index=True)
    type: str  # ndr_received | message_out | message_in | reminder | writeback_* | takeover | opt_out | ...
    detail_json: str = "{}"
    created_at: datetime = Field(default_factory=utcnow, index=True)


class WritebackOp(SQLModel, table=True):
    """Outbox row: intent is recorded before the TMS is called."""
    id: Optional[int] = Field(default=None, primary_key=True)
    shipment_id: int = Field(foreign_key="shipment.id", index=True)
    ndr_id: str = Field(index=True)  # a new failed attempt on the same AWB is a new NDR
    conversation_id: Optional[str] = Field(default=None, index=True)
    action: str  # reattempt | address | prepaid | rto | opt_out
    payload_json: str = "{}"
    idempotency_key: str = Field(unique=True, index=True)
    status: str = Field(default="pending", index=True)  # pending | succeeded | verified | rejected | failed
    attempts: int = 0
    last_error: Optional[str] = None
    response_json: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class OptOut(SQLModel, table=True):
    phone_hash: str = Field(primary_key=True)
    awb: str
    created_at: datetime = Field(default_factory=utcnow)


class LLMCall(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    conversation_id: Optional[str] = Field(default=None, index=True)
    provider: str
    model: str
    purpose: str
    prompt_masked: str
    response: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_inr: float = 0.0
    latency_ms: int = 0
    created_at: datetime = Field(default_factory=utcnow)
