"""Database tables.

PII rule: customer phone and address live only in `shipment`. Everything that
can reach an LLM or a log goes through app.safety.pii first.

Datetime convention (CONTRACTS C3.1): every datetime column is `UTCDateTime`.
The database stores naive UTC; Python code only ever sees aware UTC values, so a
reloaded value compares with `utcnow()` on SQLite and Postgres alike. Values that
come from outside the ORM go through `ensure_utc`.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.types import DateTime, TypeDecorator
from sqlmodel import Field, SQLModel, UniqueConstraint


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime) -> datetime:
    """Aware UTC. A naive value is taken to be UTC already; an aware one is converted."""
    if not isinstance(dt, datetime):
        raise TypeError(f"expected datetime, got {type(dt).__name__}")
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class UTCDateTime(TypeDecorator):
    """`DateTime` column (TIMESTAMP WITHOUT TIME ZONE) holding naive UTC.

    Bind: aware -> converted to UTC, tzinfo dropped; naive -> assumed UTC.
    Load: tzinfo=UTC attached. Independent of the Postgres session TimeZone.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return ensure_utc(value).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return ensure_utc(value)


class Shipment(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("tenant", "awb"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    tenant: str = Field(index=True)  # key_fingerprint() of the TMS key that read the NDR: the poller's TMS_API_KEY or an organiser key (C2.1)
    awb: str = Field(index=True)
    ndr_id: str = Field(index=True)
    brand: str = Field(index=True)
    reason_code: str = Field(index=True)
    courier_remark: str = ""
    attempt_no: int = 1
    attempted_at: datetime = Field(sa_type=UTCDateTime)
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
    created_at: datetime = Field(default_factory=utcnow, sa_type=UTCDateTime)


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
    reminder_sent_at: Optional[datetime] = Field(default=None, sa_type=UTCDateTime)
    tms_api_key: Optional[str] = None  # per-conversation key for eval tenants
    created_at: datetime = Field(default_factory=utcnow, index=True, sa_type=UTCDateTime)
    first_contact_at: Optional[datetime] = Field(default=None, sa_type=UTCDateTime)
    last_customer_at: Optional[datetime] = Field(default=None, sa_type=UTCDateTime)
    last_agent_at: Optional[datetime] = Field(default=None, sa_type=UTCDateTime)
    resolved_at: Optional[datetime] = Field(default=None, sa_type=UTCDateTime)


class Message(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    conversation_id: str = Field(foreign_key="conversation.id", index=True)
    role: str  # agent | customer | ops | system
    text: str
    language: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow, index=True, sa_type=UTCDateTime)


class TimelineEvent(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    shipment_id: int = Field(foreign_key="shipment.id", index=True)
    conversation_id: Optional[str] = Field(default=None, index=True)
    type: str  # ndr_received | message_out | message_in | reminder | writeback_* | takeover | opt_out | ...
    detail_json: str = "{}"
    created_at: datetime = Field(default_factory=utcnow, index=True, sa_type=UTCDateTime)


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
    attempts: int = 0  # write HTTP attempts only, excluding read-backs and the pre-check read (C3.4)
    executions: int = 0  # execute() runs that reached the TMS; the retry cap counts these (C3.4)
    next_retry_at: Optional[datetime] = Field(default=None, sa_type=UTCDateTime)  # retry job backoff (B-05)
    last_error: Optional[str] = None
    response_json: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow, sa_type=UTCDateTime)
    updated_at: datetime = Field(default_factory=utcnow, sa_type=UTCDateTime)


class OptOut(SQLModel, table=True):
    """Opted out(tenant, AWB) <=> this row exists (C3.7). Mirrors the TMS's per-shipment
    opt-out and is never looked up by phone: sandbox NDRs share one phone, so a
    phone-scoped STOP would silence other AWBs. No column holds a plaintext phone.

    `phone_hmac` = app.safety.pii.phone_hmac(tenant, shipment.customer_phone,
    settings.phone_hmac_secret), or None when PHONE_HMAC_SECRET is unset. It is an
    attribute for ops visibility only and never suppresses messages.
    """
    tenant: str = Field(primary_key=True)  # key fingerprint (C2.1)
    awb: str = Field(primary_key=True)
    phone_hmac: Optional[str] = Field(default=None, index=True)  # attribute only, never a key
    source: str = "customer"  # customer | tms
    conversation_id: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow, sa_type=UTCDateTime)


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
    created_at: datetime = Field(default_factory=utcnow, sa_type=UTCDateTime)
