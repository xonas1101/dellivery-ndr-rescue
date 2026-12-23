"""Conversation orchestrator (CONTRACTS C1): one NDR conversation, rules first, confirm -> write.

Entry points (C1.1): `start_conversation`, `handle_customer_message`, `tick` (C-07); `remind_now`
(C-09, the B-11 demo "Non-responder follow-up": tick's reminder path for one conversation).

Part a (C-05a) covers: the re-attempt flow, confirm-back before every write with the slot
re-validated against IST `now` when the "yes" arrives, STOP (opt-out write + `OptOut` row + one
acknowledgement, then silence), abuse (terminal close, no delivery-outcome write), discount
requests (no-promise reply), off-topic (redirect), honest replies and a handoff for every non-ok
write result, and the RESOLVED / HANDOFF / CLOSED semantics of C4.5.

Part b (C-05b) adds the other three delivery outcomes, each through the same confirm -> write:
- Address: fields are collected over turns (`ctx["address"]`; a malformed pincode such as a 5-digit
  one is rejected with `pincode_invalid` and never kept). Once a house / street line and a 6-digit
  pincode are known, the pincode is checked with the TMS (`client.get_pincode`, cached per key,
  inside the turn's read deadline) in the turn that produces the confirm-back (C1.3 rule 5). The
  confirm-back repeats the line, landmark and pincode exactly as they will be written; the "yes"
  turn makes the one `address` write and no read.
  Until the first confirm-back the line may come in pieces ("flat no 9", then "palm court, ..., 400013"):
  a piece is joined, not dropped or put in the place of the earlier one (`_join_piece`). "Only the
  pincode is wrong" keeps the line and landmark we have, else the shipment's own line.
  After a read-back a correction of one part ("flat 13 bro", "35 not 33", "2nd floor", a landmark) changes
  only that part; one we cannot read is asked about, and the old address is not offered again (B6).
- Prepaid: the confirm-back names the COD amount read from the TMS (`Shipment.cod_amount`). The
  success reply says the payment link was sent only when the TMS answer shows the link.
- RTO: a refusal gets the return-to-seller confirm-back (`confirm_rto`); "not ordered" is asked
  once (`confirm_not_ordered`: "Do you want us to return this order ...? Please reply yes or no.").
  An explicit yes ("yes", "haan", "ஆம்", "return it"), or the customer insisting on "not ordered"
  while that question is open, writes `rto` with a constant reason code. "I didn't order this"
  alone never writes; a bare "ok" / "theek hai" is unclear (asked again once, then a delivery day
  is asked, R-04b F1/F7); "don't return it" / "I'll take it" declines (never an RTO).
- Address confirm-backs show the city that is written (R-04b F9): the shipment's when the new
  pincode is in the same postal circle, else the pincode's major city, else the customer is asked.
- Days and times the customer ruled out (`ctx["excluded"]`) are left out of every day we offer, until the
  customer asks for one of them.
- A "no" to any confirm-back writes nothing, cancels never-sent ops and asks for what is
  needed instead (a correct address, or a delivery day after a declined return / prepaid).

Rules this module relies on:
- Every reply is a reviewed template rendered by `templates.render`, which runs the promise guard;
  a blocked text is replaced by the handoff template (C1.3 rule 2). The LLM never writes replies.
- Every TMS write goes through `outbox.execute` (module attribute, so tests can swap it) and
  success is claimed only when `result.ok` (C1.3 rule 3). The only read is the pincode check.
- `confirm_yes` is acted on only in AWAITING_CONFIRMATION, and only while the last agent message
  was that confirm-back: any other reply clears the pending action, so a stray "yes" can never
  confirm something older than the last question.
- A brand with `prepaid_enabled: false` (brands.yaml, C-11) is never offered online payment: `send`
  swaps the templates that mention it (`templates.NO_PREPAID`), and a request for it, or a prepaid
  confirm-back still open, is handed to ops (`prepaid_disabled`) with no write. That handoff is soft
  under the same conditions as the unclear one below, except that another prepaid request does not
  resume it (holding reply).
- The session is committed before every TMS call (C1.3 rule 8).
- Customer text, `line1`, `landmark` and pincodes are never logged (R-03 F12): logs carry ids,
  intents and states only.
- Handoffs are hard (holding reply only, never a write), except a handoff after MAX_UNCLEAR unclear
  turns made while no op exists for the NDR and no human has taken over (R-04 F1, lead decision):
  that one (and `prepaid_disabled`, C-11) is soft, and a later actionable turn (a slot, address, prepaid, refuse, not-ordered)
  resumes COLLECTING and is handled normally. STOP and abuse win in every state anyway.
- A write that never reached the TMS (`unconfirmed`, `landed="no"`) is not terminal the first
  time: the same confirm-back is offered again (`confirm_retry_<action>`) and a "yes" re-runs
  `outbox.execute` with the same payload, hence the same Idempotency-Key (lead decision, C-fix4).
  The offer is made at most once per pending payload: `pending["retries"]` survives every re-ask
  of the same payload (R-04 N4).
- A never-sent op must not be booked behind the customer's back (R-04 N1): when the customer
  declines a confirm-back, when something different is proposed instead, on STOP and on the abuse
  close, `outbox.cancel_unsent` marks the NDR's never-sent ops `rejected` first (committed before,
  rule 8). If that cannot be confirmed, a decline goes to ops instead of "nothing has changed".
- `apply_retry_success` is the retry job's hook when a resumed write succeeds (R-04 N3).
- C-08 LLM fallback (extraction only, off unless LLM_PROVIDER=gemini and a key): only on a turn the
  rules left unclear, in OPENED / COLLECTING, with no question open and no address-like text
  (`nlu.llm_eligible`). The session is committed first (C1.3 rule 15). The answer can only set an
  intent from `nlu.LLM_INTENTS` and a bookable (date, slot) (`nlu.merge_extraction`); it never
  writes a reply and never confirms. A confirm-back it leads to is marked `pending["llm"]` and needs
  an explicit yes ("ok" / "theek hai" / "சரி" re-asks). Every request writes an `LLMCall` row; the
  turn's `intent` event carries `source: "llm"` when the reading changed and an `llm` object
  (status, call id, tokens, ₹). Any failure keeps the rules' unclear path.

No reply (C-07, `tick`): the scheduler calls `tick` every few minutes. For each open conversation
(OPENED, COLLECTING, AWAITING_CONFIRMATION) that is the newest non-CLOSED one of its shipment, not
paused or taken over, not opted out, and whose last message is ours (the agent's or an ops user's;
silence is measured from the newest of them, or from a hand-back, R-05 M1):
- after REMINDER_AFTER_MIN of silence, exactly one reminder (`reminder`, with the explicit dates
  of the re-attempt window; MAX_REMINDERS per conversation, `reminder_sent_at` is the marker, so a
  second tick in the same window sends nothing);
- after another REMINDER_AFTER_MIN of silence (or the same silence after an answered reminder),
  a `no_reply` handoff (state HANDOFF, outcome `no_reply`, `handoff` event) with the handoff note.
- Nothing is sent to the customer between QUIET_START_HOUR and QUIET_END_HOUR IST: a due reminder
  waits for the morning; a due handoff still happens (ops must know), without the note.
- A reminder never confirms or writes anything, and makes no TMS call. On a `web` conversation it
  drops an open confirm-back (the customer has seen a newer message, so a later "yes" must not
  confirm the older question; a re-attempt payload is kept as the partial slot). On an `eval`
  conversation the reminder cannot reach the organisers (C4.7), so the open confirm-back is kept.
- The `no_reply` handoff is soft: the customer's next message (any, STOP and abuse handled as
  always) restores the state the conversation had, and the turn is handled normally. Takeover
  makes it hard; `on_hand_back` and `apply_retry_success` clear it.
- Each conversation is handled under `conversation_lock(id, timeout=0)` (a busy one is skipped
  until the next pass) on freshly read rows, and committed on its own; one conversation's failure
  is logged with an error id and never stops the pass.
- `remind_now(session, conv, now, ignore_quiet_hours=...)` sends that same reminder to one
  conversation at once (same eligibility, same MAX_REMINDERS marker, same web confirm-back drop);
  only the silence interval is not waited for, and only the quiet-hours check can be skipped.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import re
import traceback
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.agent import brands, slots, templates
from app.agent.lang import LANGUAGES, UNDETERMINED, detect_language, normalize_language
from app.agent.nlu import (
    ABUSE, ADDRESS, CONFIRM_NO, CONFIRM_YES, DISCOUNT, NOT_ORDERED, OFF_TOPIC, OPENER, PREPAID, REFUSE,
    RESCHEDULE, UNCLEAR, AddressInfo, Understanding, ascii_digits, city_for_pincode, city_in_text, drop_city_tail, join_line,
    landmark_has_relation, line1_suspect, line_unclear, llm_eligible, merge_extraction, place_from_line1, replace_number,
    replace_unit, set_floor, split_unit, understand, unit_correction, unit_piece,
)
from app.config import get_settings
from app.llm import extract as llm_extract
from app.locks import LockBusy, conversation_lock
from app.models import Conversation, LLMCall, Message, OptOut, Shipment, WritebackOp, utcnow
from app.safety.guard import is_stop
from app.safety.pii import phone_hmac
from app.timeline import add_event
from app.tms import adapter
from app.tms.client import Deadline, TmsClient, TmsError
from app.writeback import outbox

log = logging.getLogger("agent")

__all__ = ["start_conversation", "handle_customer_message", "tick", "remind_now", "apply_retry_success", "on_hand_back"]

# C3.2 states
OPENED = "OPENED"
COLLECTING = "COLLECTING"
AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
RESOLVED = "RESOLVED"
HANDOFF = "HANDOFF"
CLOSED = "CLOSED"
ACTIVE = (OPENED, COLLECTING, AWAITING_CONFIRMATION)

OK_STATUSES = ("succeeded", "verified")
IN_FLIGHT_STATUSES = ("pending", "failed")
# Outcomes a later handoff may overwrite (C3.2): an action outcome is never replaced by "handoff".
SOFT_OUTCOMES = (None, "handoff", "no_reply")
# Consecutive unclear turns before the conversation goes to ops (two clarifying questions first).
MAX_UNCLEAR = 3
# Intents that resume a soft (unclear) handoff (R-04 F1). STOP and abuse are handled before.
RESUME_INTENTS = frozenset({RESCHEDULE, ADDRESS, PREPAID, REFUSE, NOT_ORDERED})
# `ctx["soft_handoff"]` value for a handoff an ops user handed back (R-06 F1).
HAND_BACK = "hand_back"
# The same for a request for online payment that the brand does not take (C-11).
PREPAID_DISABLED = "prepaid_disabled"
# A write that never reached the TMS is offered again this many times before the handoff.
MAX_NOT_SENT_RETRIES = 1
# C-fix6 N1: an address line refused (suspect, or a "yes but ..." fragment) this many times goes to ops
# (handoff reason `address_unclear`) instead of asking for the line yet again.
MAX_LINE_REFUSALS = 2

# C3.4: RTO reasons are constant codes chosen here, never customer text.
RTO_NOT_ORDERED = "CUSTOMER_NOT_ORDERED"
RTO_REFUSED = "CUSTOMER_REFUSED"
RTO_REASONS = frozenset({RTO_NOT_ORDERED, RTO_REFUSED})
# Delivery-outcome writes other than the re-attempt (C-05b).
PART_B_ACTIONS = ("address", "prepaid", "rto")
# A pincode the TMS may be asked about or written: 6 digits, not starting with 0.
PINCODE_RE = re.compile(r"[1-9]\d{5}")

# C-07 no reply: one reminder, then a no_reply handoff; nothing sent between 21:00 and 09:00 IST.
MAX_REMINDERS = 1
QUIET_START_HOUR = 21
QUIET_END_HOUR = 9
NO_REPLY = "no_reply"
# The one-time "nothing reached the TMS, try again?" confirm-back per action (C1.3 rule 14).
_RETRY_KEY = {"reattempt": "confirm_retry_reattempt", "address": "confirm_retry_address",
              "prepaid": "confirm_retry_prepaid", "rto": "confirm_retry_rto"}

# C1.3 rule 6: non-ok write result -> (template, handoff reason)
_RESULT_REPLY = {
    "rejected": ("write_failed", "write_rejected"),
    "failed": ("write_unconfirmed", "write_failed"),  # a failed op may still have landed
    "unconfirmed": ("write_unconfirmed", "write_unconfirmed"),
    "duplicate_blocked": ("slot_change_handoff", "duplicate_blocked"),
}


# ================================================================ small helpers

def _now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now


def _ctx(conv: Conversation, session: Session | None = None) -> dict:
    """The orchestrator's context. A corrupt value is logged (and a `context_corrupt` timeline event
    added when a session is given) and replaced by an empty context (silent-failure L1)."""
    raw = conv.context_json or "{}"
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        data = None
    if isinstance(data, dict):
        return data
    log.warning("corrupt context_json conversation=%s chars=%d", conv.id, len(str(raw)))
    if session is not None:
        _event(session, conv, "context_corrupt", {"chars": len(str(raw))})
    return {}


def _save_ctx(conv: Conversation, ctx: dict) -> None:
    conv.context_json = json.dumps(ctx, ensure_ascii=False, sort_keys=True)


def _reply_lang(conv: Conversation, ctx: dict) -> str | None:
    """The language of the agent's replies; None = the en + hi pair (F9, no language known yet)."""
    return None if ctx.get("lang_unknown") else conv.language


def _opted_out(session: Session, shipment: Shipment) -> bool:
    return session.get(OptOut, (shipment.tenant, shipment.awb)) is not None


def _event(session: Session, conv: Conversation, type_: str, detail: dict) -> None:
    add_event(session, conv.shipment_id, type_, detail, conv.id)


def _store_agent(session: Session, conv: Conversation, text: str, lang: str | None,
                 at: datetime | None = None) -> Message:
    """Store one agent message. `last_agent_at` is the turn's `now` (C-07 measures silence from it,
    on the same clock as `last_customer_at`)."""
    msg = Message(conversation_id=conv.id, role="agent", text=text, language=lang)
    session.add(msg)
    conv.last_agent_at = at or utcnow()
    session.add(conv)
    session.flush()
    return msg


def _first_last_dates(now: datetime) -> tuple[date, date] | None:
    options = slots.valid_options(now)
    if not options:
        return None
    return options[0][0], options[-1][0]


class _Turn:
    """Collects the replies of one call. Every outbound message goes through `send`."""

    def __init__(self, session: Session, conv: Conversation, shipment: Shipment, now: datetime | None = None):
        self.session, self.conv, self.shipment, self.now = session, conv, shipment, now
        self.texts: list[str] = []
        self.last_message: Message | None = None

    def send(self, key: str, lang: str | None, *, stop_ack: bool = False, **fields) -> Message | None:
        """Render `key` and store it as an agent message, unless the AWB is opted out (C1.3 rule 2;
        `stop_ack` is the single exception). A guard-blocked text becomes the handoff template."""
        if not stop_ack and _opted_out(self.session, self.shipment):
            return None
        fields.setdefault("brand", self.shipment.brand or "Dellivery")
        if not brands.for_brand(self.shipment.brand).prepaid_enabled:
            key = templates.NO_PREPAID.get(key, key)
        try:
            text = templates.render(key, lang, **_fields_for(key, fields))
        except templates.PromiseBlockedError as e:
            _event(self.session, self.conv, "guard_blocked", {"reasons": list(e.reasons)})
            log.warning("guard blocked conversation=%s template=%s", self.conv.id, key)
            text = templates.render("handoff", lang)
            _handoff(self.session, self.conv, "guard_blocked")
        msg = _store_agent(self.session, self.conv, text, lang, self.now)
        self.texts.append(text)
        self.last_message = msg
        return msg


def _fields_for(key: str, fields: dict) -> dict:
    """Only the fields the template uses (extra fields could carry data a template never shows)."""
    used: set[str] = set()
    for text in templates.TEMPLATES[key].values():
        used |= templates.template_fields(text)
    derived = {"when": ("date", "slot"), "slot_label": ("slot",),
               "address": ("line1", "landmark", "city", "pincode")}
    wanted = set(used)
    for name, sources in derived.items():
        if name in used:
            wanted.update(sources)
    return {k: v for k, v in fields.items() if k in wanted}


def _handoff(session: Session, conv: Conversation, reason: str, **extra) -> None:
    conv.state = HANDOFF
    if conv.outcome in SOFT_OUTCOMES:
        conv.outcome = "handoff"
        conv.outcome_json = "{}"
    session.add(conv)
    _event(session, conv, "handoff", {"reason": reason, **extra})
    log.info("handoff conversation=%s reason=%s", conv.id, reason)


def _has_ops(session: Session, shipment: Shipment) -> bool:
    """Any write-back op (any action, any status) for the shipment's current NDR."""
    return session.exec(
        select(WritebackOp.id).where(WritebackOp.shipment_id == shipment.id, WritebackOp.ndr_id == shipment.ndr_id)
    ).first() is not None


def _cancel_unsent(session: Session, conv: Conversation, shipment: Shipment, reason: str) -> bool:
    """R-04 N1: mark the NDR's never-sent ops `rejected` so the retry job never books them later.
    Commits first (rule 8). True when nothing unsent can remain (including when the outbox has no
    `cancel_unsent`); False when the outbox could not confirm it (False or an exception)."""
    cancel = getattr(outbox, "cancel_unsent", None)
    if cancel is None:
        return True
    session.commit()
    try:
        n = cancel(session, shipment, reason=reason)
    except Exception as e:  # noqa: BLE001  never let a cancel crash the turn
        _safe_rollback(session)
        log.error("cancel_unsent raised conversation=%s reason=%s type=%s", conv.id, reason, type(e).__name__)
        n = False
    if n is False:
        log.warning("cancel_unsent not confirmed conversation=%s reason=%s", conv.id, reason)
        _event(session, conv, "unsent_cancel_unconfirmed", {"reason": reason})
        return False
    if n:
        _event(session, conv, "unsent_cancelled", {"reason": reason, "count": int(n)})
        log.info("unsent ops cancelled conversation=%s reason=%s count=%d", conv.id, reason, int(n))
    return True


def _taken_over(conv: Conversation) -> bool:
    return bool(conv.agent_paused or conv.taken_over_by)


def _op_payload(op: WritebackOp) -> dict | None:
    try:
        data = json.loads(op.payload_json or "{}")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _insert_opt_out(session: Session, shipment: Shipment, conv: Conversation, source: str) -> bool:
    """Create the OptOut row. A concurrent STOP that inserted it first is success (silence is what
    both want): the IntegrityError is caught inside a savepoint and the row re-selected (L6).
    Returns True if this call created the row."""
    try:
        with session.begin_nested():
            session.add(OptOut(tenant=shipment.tenant, awb=shipment.awb, phone_hmac=_phone_hmac(shipment),
                               source=source, conversation_id=conv.id))
    except IntegrityError:
        if session.get(OptOut, (shipment.tenant, shipment.awb)) is None:
            raise
        log.info("opt-out already recorded conversation=%s", conv.id)
        return False
    return True


def _resolve(conv: Conversation, outcome: str, outcome_json: dict, state: str, now: datetime) -> None:
    conv.state = state
    conv.outcome = outcome
    conv.outcome_json = json.dumps(outcome_json, ensure_ascii=False)
    if conv.resolved_at is None:
        conv.resolved_at = now


def _local_reattempt(session: Session, shipment: Shipment) -> WritebackOp | None:
    """The newest local re-attempt op for the shipment's current NDR that is ok or in flight."""
    ops = session.exec(
        select(WritebackOp).where(
            WritebackOp.shipment_id == shipment.id,
            WritebackOp.ndr_id == shipment.ndr_id,
            WritebackOp.action == "reattempt",
            WritebackOp.status.in_(OK_STATUSES + IN_FLIGHT_STATUSES),  # type: ignore[attr-defined]
        ).order_by(WritebackOp.id.desc())  # type: ignore[union-attr]
    ).all()
    return next((o for o in ops if o.status in OK_STATUSES), ops[0] if ops else None)


def _booking(payload: dict) -> tuple[date, str] | None:
    try:
        d, s = date.fromisoformat(str(payload.get("date"))), payload.get("slot")
    except (TypeError, ValueError):
        return None
    return (d, s) if s in slots.SLOTS else None


# ================================================================ start

def start_conversation(
    session: Session,
    shipment: Shipment,
    *,
    channel: str,
    tms_api_key: str | None = None,
    tms_shipment: dict | None = None,
    now: datetime | None = None,
    tms_state_unknown: bool = False,
) -> tuple[str, list[str]]:
    """Create the conversation and greet (C1.3 rules 12-13). Makes no TMS calls.

    `tms_state_unknown` (silent-failure M2): the caller could not read the shipment from the TMS,
    so its opt-out state is unknown. With no local OptOut row the greeting is still sent: a customer
    who opted out elsewhere is the rare case, and every write is re-checked against the TMS by the
    outbox's own pre-check before it is made. The flag is recorded on `conversation_started`.

    The greeting reflects the write-back state (rule 12): a local ok re-attempt is claimed only when
    its payload is readable and, if `tms_shipment` is given, the TMS shows the same booking
    (silent-failure M3, L5); otherwise the conversation goes to ops with an honest reply.
    """
    now = _now(now)
    preferred = normalize_language(shipment.preferred_language)
    conv = Conversation(
        id=str(uuid.uuid4()), shipment_id=shipment.id, awb=shipment.awb, brand=shipment.brand,
        reason_code=shipment.reason_code, channel=channel, tms_api_key=tms_api_key,
        state=OPENED, language=preferred or "en",
    )
    ctx: dict = {"lang_unknown": preferred is None}
    session.add(conv)
    session.flush()

    tms_opted_out = isinstance(tms_shipment, dict) and tms_shipment.get("opted_out") is True
    if _opted_out(session, shipment) or tms_opted_out:
        if not _opted_out(session, shipment) and _insert_opt_out(session, shipment, conv, "tms"):
            _event(session, conv, "opt_out", {"source": "tms", "op_id": None})
        _resolve(conv, "opt_out", {"op_id": None}, CLOSED, now)
        _save_ctx(conv, ctx)
        session.add(conv)
        _event(session, conv, "conversation_started", {"channel": channel, "language": preferred or UNDETERMINED, "opted_out": True})
        session.flush()
        return conv.id, []

    started = {"channel": channel, "language": preferred or UNDETERMINED, "opted_out": False}
    if tms_state_unknown:
        started["tms_state_unknown"] = True
    _event(session, conv, "conversation_started", started)
    turn = _Turn(session, conv, shipment, now)
    lang = preferred  # None -> en + hi (F9)

    # The greeting reflects the write-back state: never invite a second, different re-attempt.
    local = _local_reattempt(session, shipment)
    have_tms = isinstance(tms_shipment, dict)
    tms_booking = adapter.existing_reattempt(tms_shipment) if have_tms else None
    tms_booked = _booking(tms_booking) if tms_booking else None
    if local is not None and local.status in OK_STATUSES:
        payload = _op_payload(local)
        booked = _booking(payload) if payload is not None else None
        if booked is None:
            # L5: an ok op we cannot read. Never re-greet as if nothing was booked.
            _handoff(session, conv, "local_op_unreadable", op_id=local.id)
            turn.send("handoff", lang)
        elif have_tms and tms_booked != booked:
            # M3: the TMS does not show the booking our op claims. Do not claim it.
            _handoff(session, conv, "local_booking_not_in_tms", op_id=local.id)
            turn.send("write_unconfirmed", lang)
        else:
            _resolve(conv, "reattempt", {"action": "reattempt", "op_id": local.id, "payload": payload}, RESOLVED, now)
            ctx["booked"] = {"date": booked[0].isoformat(), "slot": booked[1]}
            turn.send("success_reattempt", lang, date=booked[0], slot=booked[1])
    elif local is not None and local.status in IN_FLIGHT_STATUSES:
        _handoff(session, conv, "write_unconfirmed")
        turn.send("write_unconfirmed", lang)
    elif tms_booked:
        # Booked in the TMS outside this conversation (C1.3 rule 12; C3.2, C3.6 v1.2).
        payload = {"date": tms_booked[0].isoformat(), "slot": tms_booked[1]}
        _resolve(conv, "reattempt", {"action": "reattempt", "op_id": None, "payload": payload, "source": "tms"}, RESOLVED, now)
        ctx["booked"] = payload
        turn.send("success_reattempt", lang, date=tms_booked[0], slot=tms_booked[1])
    else:
        turn.send(templates.greeting_key(shipment.reason_code), lang)

    conv.first_contact_at = now
    _save_ctx(conv, ctx)
    session.add(conv)
    session.flush()
    log.info("conversation started conversation=%s channel=%s state=%s", conv.id, channel, conv.state)
    return conv.id, turn.texts


def _phone_hmac(shipment: Shipment) -> str | None:
    secret = get_settings().phone_hmac_secret
    if not secret or not shipment.customer_phone:
        return None
    return phone_hmac(shipment.tenant, shipment.customer_phone, secret)


# ================================================================ message

def handle_customer_message(
    session: Session,
    client: TmsClient,
    conversation: Conversation,
    text: str,
    *,
    now: datetime | None = None,
) -> list[str]:
    """Store one customer message, act on it, return the agent replies (C1.2, C1.3)."""
    now = _now(now)
    conv = conversation
    text = re.sub(r"[ \t\u00a0]{3,}", "  ", text) if isinstance(text, str) else ""  # long runs of blanks are slow to parse
    shipment = session.get(Shipment, conv.shipment_id)
    if shipment is None:
        raise ValueError("conversation has no shipment")
    ctx = _ctx(conv, session)

    inbound = Message(conversation_id=conv.id, role="customer", text=text, language=None)
    session.add(inbound)
    conv.last_customer_at = now
    session.add(conv)
    session.flush()

    # 1. Opted out for (tenant, AWB): stored, silence, no TMS call (C4.5 row 1).
    if _opted_out(session, shipment) or (conv.state == CLOSED and conv.outcome == "opt_out"):
        return []

    turn = _Turn(session, conv, shipment, now)
    lang_ctx = None if ctx.get("lang_unknown") else conv.language

    # 2. STOP wins in every state, including after an abuse close and while paused (rule 11).
    if is_stop(text):
        inbound.language = _detected(text, lang_ctx)
        _update_language(conv, ctx, inbound.language)
        _stop(session, client, conv, shipment, ctx, turn, now)
        return turn.texts

    # 3. Terminal and paused conversations: stored, no reply (rules 9, 10).
    if conv.state == CLOSED or conv.agent_paused:
        return []

    # C-07: a no_reply handoff is soft; the customer's next message picks up where it stopped.
    if conv.state == HANDOFF and _no_reply_resumable(conv, ctx):
        _resume_no_reply(session, conv, ctx)

    # C1.3 (R-06 F1): no flushed row stays uncommitted across an LLM call: the inbound message is
    # durable before `understand` and before the C-08 fallback.
    session.commit()
    pending = ctx.get("pending") if conv.state == AWAITING_CONFIRMATION else None
    expecting = "confirm" if pending else (ctx.get("expecting") if ctx.get("expecting") in ("address", "city") else None)
    pending_slot = _booking(pending["payload"]) if pending and pending.get("action") == "reattempt" else None
    u = understand(text, now, lang_context=lang_ctx, expecting=expecting, pending=pending_slot,
                   reason_code=shipment.reason_code, stop_detector=is_stop,
                   pending_action=pending.get("action") if pending else None)
    if u.intent == UNCLEAR and u.excluded:
        # "can't do tomorrow or Friday": no request, no refusal, but the parcel is wanted on another day.
        u = dataclasses.replace(u, intent=RESCHEDULE, intents=(RESCHEDULE,))
    source, llm_detail = "rules", None
    if conv.state in (OPENED, COLLECTING) and llm_eligible(u, text, expecting):
        u, source, llm_detail = _llm_fallback(session, conv, shipment, ctx, text, u, now)
    inbound.language = u.lang if u.lang in LANGUAGES else None
    _update_language(conv, ctx, inbound.language)
    session.add(inbound)
    session.flush()
    intent_detail = {"intent": u.intent, "language": u.lang, "source": source, "message_id": inbound.id}
    if u.address_note:
        intent_detail["address_note"] = True  # a floor / wing note read with a re-attempt request
    if llm_detail is not None:
        intent_detail["llm"] = llm_detail  # C-08: this turn's LLM use (status, call id, tokens, ₹)
    _event(session, conv, "intent", intent_detail)
    log.info("turn conversation=%s state=%s intent=%s", conv.id, conv.state, u.intent)
    lang = _reply_lang(conv, ctx)

    if u.intent == ABUSE:
        _abuse_close(session, conv, ctx, turn, lang, now)
    elif conv.state == HANDOFF and _resumable(session, conv, shipment, ctx, u):
        _resume(session, conv, ctx)
        _active_turn(session, client, conv, shipment, ctx, turn, lang, u, now)
    elif conv.state == HANDOFF:
        turn.send("handoff", lang)  # holding reply; never a write (rule 14)
    elif conv.state == RESOLVED:
        _resolved_turn(session, conv, ctx, turn, lang, u, now)
    else:
        _active_turn(session, client, conv, shipment, ctx, turn, lang, u, now)
    if source == "llm" and conv.state == AWAITING_CONFIRMATION and isinstance(ctx.get("pending"), dict):
        ctx["pending"]["llm"] = True  # C-08: this confirm-back came from the LLM's reading

    _save_ctx(conv, ctx)
    session.add(conv)
    session.flush()
    return turn.texts


def _known_pii(shipment: Shipment, ctx: dict) -> list[dict]:
    """The values to mask before any LLM prompt: the shipment's own PII and an address the
    customer gave earlier in this conversation."""
    known = [{"name": shipment.customer_name, "phone": shipment.customer_phone,
              "line1": shipment.address_line1, "pincode": shipment.address_pincode}]
    given = ctx.get("address")
    if isinstance(given, dict):
        known.append({k: given.get(k) for k in ("line1", "landmark", "pincode") if isinstance(given.get(k), str)})
    return known


def _llm_fallback(session: Session, conv: Conversation, shipment: Shipment, ctx: dict, text: str,
                  u: Understanding, now: datetime) -> tuple[Understanding, str, dict | None]:
    """C-08: an unclear turn (no question open, not address-like) goes to the extraction-only LLM.
    It may only refine the intent / (date, slot) (`merge_extraction`); every outcome still needs the
    explicit-date confirm-back and a later rules-detected "yes". Any failure keeps `u` (unclear).
    Off (`LLM_PROVIDER=none` or no key): no call, no row, no event key."""
    if not llm_extract.enabled():
        return u, "rules", None
    session.commit()  # C1.3 rule 15: nothing flushed waits, uncommitted, on the model
    try:
        res = llm_extract.fallback(text, now=now, known=_known_pii(shipment, ctx), reason_code=shipment.reason_code)
    except Exception:  # noqa: BLE001  never: fallback() does not raise. Belt and braces.
        log.warning("llm fallback raised conversation=%s", conv.id)
        res = llm_extract.FallbackResult("error")
    if res is None:
        return u, "rules", None
    detail: dict = {"status": res.status, "call_id": None}
    if res.call is not None:
        row = LLMCall(conversation_id=conv.id, **res.call)
        session.add(row)
        session.flush()
        detail.update(call_id=row.id, input_tokens=row.input_tokens, output_tokens=row.output_tokens,
                      cost_inr=row.cost_inr)
    merged = u
    if res.status == "ok" and res.extraction is not None:
        ex = res.extraction
        merged = merge_extraction(u, ex.intent, ex.date, ex.slot, now)
    log.info("llm fallback conversation=%s status=%s intent=%s", conv.id, res.status, merged.intent)
    return merged, ("llm" if merged is not u else "rules"), detail


def _resumable(session: Session, conv: Conversation, shipment: Shipment, ctx: dict, u: Understanding) -> bool:
    """R-04 F1: a soft (unclear) handoff resumes on an actionable turn, while no op exists for the
    NDR, no human has taken over, and no action outcome was recorded since. A handoff an ops user
    handed back (R-06 F1, `on_hand_back`) resumes the same way while no op is unresolved. After a
    `prepaid_disabled` handoff, asking for online payment again does not resume it."""
    soft = ctx.get("soft_handoff")
    if not soft or conv.outcome not in SOFT_OUTCOMES or _taken_over(conv) or not RESUME_INTENTS.intersection(u.intents):
        return False
    if soft == PREPAID_DISABLED and u.intent == PREPAID:
        return False
    if soft == HAND_BACK:
        return not _has_unresolved_ops(session, shipment)
    return not _has_ops(session, shipment)


def _has_unresolved_ops(session: Session, shipment: Shipment) -> bool:
    """A write op for the current NDR whose outcome is still open (pending / failed)."""
    return session.exec(
        select(WritebackOp.id).where(WritebackOp.shipment_id == shipment.id, WritebackOp.ndr_id == shipment.ndr_id,
                                     WritebackOp.status.in_(IN_FLIGHT_STATUSES))  # type: ignore[attr-defined]
    ).first() is not None


def _resume(session: Session, conv: Conversation, ctx: dict) -> None:
    kind = ctx.pop("soft_handoff", None)
    reason = kind if kind in (HAND_BACK, PREPAID_DISABLED) else "unclear"
    ctx["unclear"] = 0
    conv.state = COLLECTING
    if conv.outcome == "handoff":
        conv.outcome = None
        conv.outcome_json = "{}"
    session.add(conv)
    _event(session, conv, "handoff_resumed", {"reason": reason})
    log.info("soft handoff resumed conversation=%s", conv.id)


def _no_reply_resumable(conv: Conversation, ctx: dict) -> bool:
    marker = ctx.get("no_reply_handoff")
    return (isinstance(marker, dict) and marker.get("state") in ACTIVE and conv.outcome == NO_REPLY
            and not _taken_over(conv))


def _resume_no_reply(session: Session, conv: Conversation, ctx: dict) -> None:
    marker = ctx.pop("no_reply_handoff")
    conv.state = marker["state"]
    conv.outcome = None
    conv.outcome_json = "{}"
    session.add(conv)
    _event(session, conv, "handoff_resumed", {"reason": NO_REPLY})
    log.info("no_reply handoff resumed conversation=%s state=%s", conv.id, conv.state)


def _detected(text: str, lang_ctx: str | None) -> str | None:
    found = detect_language(ascii_digits(text), lang_ctx)  # digits are script-neutral (C-09)
    return found if found in LANGUAGES else None


def _update_language(conv: Conversation, ctx: dict, detected: str | None) -> None:
    """Replies follow the customer's latest language; script-neutral turns keep the current one."""
    if detected in LANGUAGES:
        conv.language = detected
        ctx["lang_unknown"] = False


# ---------------------------------------------------------------- STOP and abuse

def _stop(session: Session, client: TmsClient, conv: Conversation, shipment: Shipment, ctx: dict,
          turn: _Turn, now: datetime) -> None:
    """C1.3 rule 11: OptOut row whatever the write result, one opt_out write, one acknowledgement
    (none while paused), CLOSED with outcome opt_out. If the write is not ok: HANDOFF with reason
    `opt_out_unconfirmed`, outcome still opt_out, still silent after the acknowledgement."""
    _insert_opt_out(session, shipment, conv, "customer")
    ctx.pop("pending", None)
    ctx.pop("soft_handoff", None)
    _resolve(conv, "opt_out", {"op_id": None}, CLOSED, now)
    _save_ctx(conv, ctx)
    session.add(conv)
    session.commit()  # the opt-out is durable before the TMS call (rule 8)
    _cancel_unsent(session, conv, shipment, "opt_out")  # nothing unsent may be booked after STOP (N1)
    ctx.pop("unsent", None)

    result = _execute(session, client, conv, shipment, "opt_out", {})
    conv.outcome_json = json.dumps({"op_id": result.op_id})
    _event(session, conv, "opt_out", {"source": "customer", "op_id": result.op_id})
    if result.ok:
        _event(session, conv, "conversation_closed", {"reason": "opt_out"})
    else:
        # H3 / R-04 F2: the OptOut row keeps us silent whatever happens; ops must see that the TMS
        # may not know yet. Outcome stays opt_out (not a soft outcome); the retry job resumes the op.
        log.warning("opt-out write not confirmed conversation=%s status=%s", conv.id, result.status)
        _handoff(session, conv, "opt_out_unconfirmed", status=result.status, op_id=result.op_id)
    if not conv.agent_paused:
        turn.send("opt_out_ack", _reply_lang(conv, ctx), stop_ack=True)
    session.add(conv)
    session.flush()


def _abuse_close(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None, now: datetime) -> None:
    """Polite terminal close with the support contact; no delivery-outcome write (C4.5). Never-sent
    ops are cancelled (N1): a closed conversation books nothing later."""
    ctx.pop("pending", None)
    _cancel_unsent(session, conv, turn.shipment, "abuse")
    ctx.pop("unsent", None)
    turn.send("abuse_close", lang, ops_contact=get_settings().ops_contact)
    if conv.outcome in SOFT_OUTCOMES:
        _resolve(conv, "closed", {}, CLOSED, now)
    else:
        conv.state = CLOSED  # an earlier ok write stays the outcome (C3.2: outcome = what the TMS shows)
    _event(session, conv, "conversation_closed", {"reason": "abuse"})


# ---------------------------------------------------------------- RESOLVED

def _booking_still_ok(session: Session, conv: Conversation, booked: tuple[date, str]) -> bool:
    """M3: before repeating a booking, the op it came from is still ok and carries that booking.
    A booking found only in the TMS at start (`source: "tms"`) has no local op to check."""
    try:
        oj = json.loads(conv.outcome_json or "{}")
    except (TypeError, ValueError):
        oj = None
    if not isinstance(oj, dict):
        return False
    if oj.get("source") == "tms" and oj.get("op_id") is None:
        return True
    op = session.get(WritebackOp, oj.get("op_id")) if isinstance(oj.get("op_id"), int) else None
    if op is None or op.status not in OK_STATUSES:
        return False
    payload = _op_payload(op)
    return payload is not None and _booking(payload) == booked


def _repeat_booking(session: Session, conv: Conversation, turn: _Turn, lang: str | None, booked: tuple[date, str]) -> None:
    if _booking_still_ok(session, conv, booked):
        turn.send("success_reattempt", lang, date=booked[0], slot=booked[1])
        return
    _handoff(session, conv, "booking_not_confirmed")
    turn.send("write_unconfirmed", lang)


def _announce_outcome(session: Session, conv: Conversation, turn: _Turn, lang: str | None, action: str) -> None:
    """Tell the customer about a write the retry job completed, only if its op is still ok."""
    try:
        oj = json.loads(conv.outcome_json or "{}")
    except (TypeError, ValueError):
        oj = None
    op_id = oj.get("op_id") if isinstance(oj, dict) else None
    op = session.get(WritebackOp, op_id) if isinstance(op_id, int) else None
    if op is None or op.status not in OK_STATUSES or op.action != action:
        _handoff(session, conv, "booking_not_confirmed")
        turn.send("write_unconfirmed", lang)
        return
    try:
        response = json.loads(op.response_json or "{}")
    except (TypeError, ValueError):
        response = None
    _send_success(turn, lang, action, response)


def _resolved_turn(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
                   u: Understanding, now: datetime) -> None:
    booked = _booking(ctx.get("booked") or {})
    announce = ctx.pop("announce_booking", None)
    announce_outcome = ctx.pop("announce_outcome", None)
    if u.intent == DISCOUNT:
        turn.send("no_promise", lang)
        return
    if announce_outcome in PART_B_ACTIONS and u.intent not in RESUME_INTENTS:
        # The retry job completed an address / prepaid / RTO write while the customer waited.
        _announce_outcome(session, conv, turn, lang, announce_outcome)
        return
    if announce and booked and u.intent not in RESUME_INTENTS:
        # N3: the retry job booked it while the customer waited: confirm it, never offer it again.
        _repeat_booking(session, conv, turn, lang, booked)
        return
    if u.intent == RESCHEDULE and booked:
        want_date = (u.slot.date if u.slot else None) or booked[0]
        want_slot = (u.slot.slot if u.slot else None) or booked[1]
        if (want_date, want_slot) == booked and not slots.is_excluded(*booked, u.excluded):
            _repeat_booking(session, conv, turn, lang, booked)
            return
        _handoff(session, conv, "slot_change_after_booking")
        turn.send("slot_change_handoff", lang)
        return
    if (conv.outcome == "rto" and u.intent in (REFUSE, NOT_ORDERED) and not u.keep_parcel
            and not ({RESCHEDULE, ADDRESS, PREPAID} & set(u.intents))):
        # C-fix6 N3: the return is already done and the customer says it again ("yes, don't deliver"):
        # repeat the outcome (only while its op is still ok), never a handoff or a second write.
        _announce_outcome(session, conv, turn, lang, "rto")
        return
    if u.intent in (RESCHEDULE, ADDRESS, PREPAID, REFUSE, NOT_ORDERED):
        # Any change after a successful write needs a human; never a second write from here.
        _handoff(session, conv, "slot_change_after_booking" if booked else "other")
        turn.send("slot_change_handoff" if booked else "handoff", lang)
        return
    if u.intent == OPENER and booked:
        _repeat_booking(session, conv, turn, lang, booked)
        return
    turn.send("thanks", lang)  # thanks, ok, yes, a question


# ---------------------------------------------------------------- OPENED / COLLECTING / AWAITING_CONFIRMATION

def _active_turn(session: Session, client: TmsClient, conv: Conversation, shipment: Shipment, ctx: dict,
                 turn: _Turn, lang: str | None, u: Understanding, now: datetime) -> None:
    pending = ctx.pop("pending", None) if conv.state == AWAITING_CONFIRMATION else None
    ctx.pop("pending", None)  # a pending action is valid only right after its confirm-back
    ctx.pop("soft_handoff", None)
    expecting_prev = ctx.pop("expecting", None)  # set again whenever we ask for it
    expecting_address = expecting_prev == "address"
    rto_unclear = int(ctx.pop("rto_unclear", 0) or 0)  # R-04b F7: set again only by an unclear turn
    conv.state = COLLECTING  # OPENED means no customer turn yet (C3.2); a confirm-back sets it again
    # C-fix6 N2: a bare "yes" / "haan" to "Which city?" or to an address question answers nothing:
    # it counts as unclear (MAX_UNCLEAR still hands off), it never resets the count.
    yes_to_open_question = u.intent == CONFIRM_YES and not pending and expecting_prev in ("city", "address")
    if u.intent not in (UNCLEAR, OPENER) and not yes_to_open_question:
        ctx["unclear"] = 0
    slot_in_turn = (RESCHEDULE in u.intents and u.slot is not None
                    and (u.slot.date is not None or u.slot.slot is not None))
    full_slot_in_turn = slot_in_turn and u.slot.date is not None and u.slot.slot is not None
    pending_action = (pending or {}).get("action")
    # The customer insisting on "not ordered" while the return question is open ("I told you, I never
    # ordered it") is the "yes" it asked for (ask once, then RTO; never argue). A refusal word is not:
    # "I don't want it returned" also reads as a refusal, so it only gets the confirm-back again.
    insists_rto = (pending_action == "rto" and u.intent == NOT_ORDERED and RESCHEDULE not in u.intents
                   and not u.keep_parcel)
    # "Haan, UPI link bhejo" while the prepaid confirm-back is open.
    again_prepaid = pending_action == "prepaid" and u.intent == PREPAID and u.leading_yes and not u.no_discount
    confirm_yes = u.intent == CONFIRM_YES
    weak_rto_yes = False
    if pending_action == "rto":
        # R-04b F1: a return cannot be undone, so it needs an explicit yes ("yes", "haan", "ஆம்",
        # "return it"): a bare "ok" / "theek hai" / "சரி" is unclear and the question is asked again.
        weak_rto_yes = confirm_yes and (u.weak_yes or u.soft_yes)
        # C-fix6 N3: an explicit leading yes plus a refusal ("yes, cancel it", "Yes. Do not deliver it.",
        # "haan wapas kar do, mujhe nahi chahiye") is the yes the return question asked for, unless the
        # turn also keeps the parcel ("yes, don't cancel") or asks for a delivery day / another action.
        yes_refusal = (u.intent in (REFUSE, NOT_ORDERED) and u.strong_leading_yes and not u.keep_parcel
                       and not ({RESCHEDULE, ADDRESS, PREPAID, DISCOUNT, OFF_TOPIC} & set(u.intents)))
        confirm_yes = ((confirm_yes and not weak_rto_yes) or (u.intent == REFUSE and u.return_ask and not u.keep_parcel)
                       or yes_refusal)

    # C-08: a confirm-back proposed from the LLM's reading of an unclear turn needs an explicit yes
    # ("yes", "haan", "ஆம்"); a bare "ok" / "theek hai" / "சரி" gets the same confirm-back again.
    weak_llm_yes = bool(pending and pending.get("llm")) and confirm_yes and u.weak_yes
    confirm_yes = confirm_yes and not weak_llm_yes

    if u.already_paid and u.intent not in (OFF_TOPIC, ADDRESS, NOT_ORDERED, REFUSE):
        # R-08: "I already paid online": never a switch to prepaid (nor a yes to one), and not a plain COD
        # re-attempt either ("already paid, bring it tomorrow"); ops check the payment first.
        _handoff(session, conv, "other")
        turn.send("handoff", lang)
    elif pending and (confirm_yes or insists_rto or again_prepaid):
        _confirmed(session, client, conv, shipment, ctx, turn, lang, pending, now)
        booked = _booking(ctx.get("booked") or {}) if pending_action == "reattempt" else None
        if u.followup_question and booked is not None and conv.state == RESOLVED:
            # C-fix6 N4: "Yes correct, what time will he come?": booked, then a fixed honest line (no
            # exact time, no call promise). Only after the write succeeded.
            turn.send("visit_time_info", lang, date=booked[0], slot=booked[1])
    elif pending_action == "prepaid" and u.refuses_prepaid and not u.return_ask and not slot_in_turn \
            and u.intent in (UNCLEAR, CONFIRM_NO, RESCHEDULE, REFUSE, OPENER):
        # M3: "not online, cash only": the switch is declined, never offered again.
        _declined(session, conv, shipment, ctx, turn, lang, pending, now)
    elif pending_action == "rto" and u.keep_parcel and u.intent not in (DISCOUNT, OFF_TOPIC):
        # R-04b F1/F7: "don't return it", "I'll take it", "wapas mat bhejo" while the return question
        # is open: it is declined (never an RTO). A delivery slot in the same turn is proposed directly.
        if full_slot_in_turn:
            _reschedule(session, conv, ctx, turn, lang, u, pending, now)
        else:
            _declined(session, conv, shipment, ctx, turn, lang, pending, now)
    elif u.intent == CONFIRM_NO and pending:
        _declined(session, conv, shipment, ctx, turn, lang, pending, now)
    elif weak_rto_yes or weak_llm_yes:
        _unclear(session, conv, shipment, ctx, turn, lang, pending, now, expecting_prev, rto_unclear)
    elif u.intent == UNCLEAR and pending and u.leading_yes and pending_action != "rto":
        # "yes, but ..." with nothing usable: ask the same confirm-back again (re-validated). No write.
        # (For the return question, "ok I'll ask her" is handled as unclear: R-04b F7.)
        _repropose(session, conv, ctx, turn, lang, pending, now)
    elif u.intent == RESCHEDULE or (u.intent == NOT_ORDERED and full_slot_in_turn):
        # "I didn't order it, my brother did, deliver tomorrow morning": the explicit delivery request wins.
        _reschedule(session, conv, ctx, turn, lang, u, pending, now)
    elif u.intent == DISCOUNT:
        # Never a promise. A slot in the same turn, or an open confirm-back, carries on after the
        # no-promise reply (R-04 F6), except on a prompt-injection turn (off_topic alongside).
        turn.send("no_promise", lang)
        if OFF_TOPIC not in u.intents and conv.state != HANDOFF:
            if PREPAID in u.intents and REFUSE not in u.intents:
                # R-08 M4: "10% off? I'll pay online": the switch is confirmed back like any other.
                _prepaid_turn(session, conv, shipment, ctx, turn, lang, pending)
            elif slot_in_turn:
                _reschedule(session, conv, ctx, turn, lang, u, pending, now)
            elif pending:
                _repropose(session, conv, ctx, turn, lang, pending, now)
    elif u.intent == OFF_TOPIC:
        turn.send("redirect", lang)
    elif u.intent == ADDRESS:
        _address_turn(session, client, conv, shipment, ctx, turn, lang, u, pending, now)
    elif u.intent == PREPAID:
        _prepaid_turn(session, conv, shipment, ctx, turn, lang, pending)
    elif u.intent == REFUSE:
        _rto_turn(session, conv, ctx, turn, lang, pending, RTO_REFUSED)
    elif u.intent == NOT_ORDERED:
        _rto_turn(session, conv, ctx, turn, lang, pending, RTO_NOT_ORDERED)
    elif u.intent == CONFIRM_YES:
        # A bare "yes" with no open confirm-back is never acted on: offer what is missing.
        if yes_to_open_question:
            ctx["unclear"] = int(ctx.get("unclear", 0)) + 1
            if ctx["unclear"] >= MAX_UNCLEAR:
                _unclear_handoff(session, conv, shipment, ctx, turn, lang)
                return
        _ask_missing(conv, ctx, turn, lang, now, expecting_address, expecting_city=expecting_prev == "city")
    elif u.intent == OPENER:
        # "Hi, who is this?" / "mera parcel kab aayega?": the NDR reason and its ask (R-04 F1).
        if pending:
            _repropose(session, conv, ctx, turn, lang, pending, now)
        else:
            _opener(conv, turn, lang, now)
    else:  # unclear, or a bare "no" with nothing pending
        _unclear(session, conv, shipment, ctx, turn, lang, pending, now, expecting_prev, rto_unclear)


def _unclear(session: Session, conv: Conversation, shipment: Shipment, ctx: dict, turn: _Turn, lang: str | None,
             pending: dict | None, now: datetime, expecting_prev: str | None, rto_unclear: int) -> None:
    """An unclear turn: a clarifying question, the open confirm-back again, or ops after MAX_UNCLEAR."""
    ctx["unclear"] = int(ctx.get("unclear", 0)) + 1
    if ctx["unclear"] >= MAX_UNCLEAR:
        _unclear_handoff(session, conv, shipment, ctx, turn, lang)
    elif pending and pending.get("action") == "rto" and rto_unclear:
        # R-04b F7: a second unclear answer to the return question ("hmm let me check with my wife",
        # "ok I'll ask her"): the question is dropped, nothing is written, and we ask for a delivery
        # day instead (an open question, so a later stray "yes" cannot book a return).
        span = _first_last_dates(now)
        if span is None:
            turn.send("clarify", lang)
        else:
            turn.send("ask_slot", lang, first_date=span[0], last_date=span[1])
    elif pending:
        # I-01: a question or an unreadable turn while a confirm-back is open ("Kitna amount hai?",
        # "Is that the full amount?") gets the same confirm-back again, re-validated, instead of
        # the generic clarify that dropped it. It still counts toward MAX_UNCLEAR. No write.
        if pending.get("action") == "rto":
            ctx["rto_unclear"] = 1
        _repropose(session, conv, ctx, turn, lang, pending, now)
    elif expecting_prev == "city":
        ctx["expecting"] = "city"
        turn.send("ask_city", lang)
    else:
        if expecting_prev == "address":
            ctx["expecting"] = "address"  # keep reading the next turn leniently as an address
        turn.send("clarify", lang)


def _unclear_handoff(session: Session, conv: Conversation, shipment: Shipment, ctx: dict, turn: _Turn,
                     lang: str | None) -> None:
    """The MAX_UNCLEAR handoff: soft while no op exists and no human has taken over (R-04 F1)."""
    soft = not _has_ops(session, shipment) and not _taken_over(conv)
    _handoff(session, conv, "unclear", soft=soft)
    if soft:
        ctx["soft_handoff"] = True
    turn.send("handoff", lang)


def _opener(conv: Conversation, turn: _Turn, lang: str | None, now: datetime) -> None:
    key = templates.opener_key(conv.reason_code)
    span = _first_last_dates(now)
    if span is None and "first_date" in templates.template_fields(templates.TEMPLATES[key]["en"]):
        turn.send(templates.greeting_key(conv.reason_code), lang)
        return
    fields = {"first_date": span[0], "last_date": span[1]} if span else {}
    turn.send(key, lang, **fields)


def _declined(session: Session, conv: Conversation, shipment: Shipment, ctx: dict, turn: _Turn,
              lang: str | None, pending: dict, now: datetime) -> None:
    """A "no" to the open confirm-back: nothing is written. "Nothing has been changed" must be true,
    so never-sent ops are cancelled first (N1); then ask for what is needed instead."""
    if not _cancel_unsent(session, conv, shipment, "declined"):
        _handoff(session, conv, "cancel_unconfirmed")
        turn.send("handoff", lang)
        return
    ctx.pop("unsent", None)
    action = pending.get("action")
    if action == "address":
        ctx["expecting"] = "address"
        turn.send("declined_address", lang)
        return
    span = _first_last_dates(now)
    if action in ("rto", "prepaid") and span is not None:
        # Not returning / staying COD means the parcel is still wanted: ask for a delivery day.
        turn.send("declined_rto" if action == "rto" else "declined_prepaid", lang,
                  first_date=span[0], last_date=span[1])
        return
    turn.send("declined", lang)


def _reschedule(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
                u: Understanding, pending: dict | None, now: datetime) -> None:
    req = u.slot
    if req is not None and req.ambiguous:
        turn.send("clarify_slot", lang)
        return
    # Fill the missing half from the open confirm-back, else from what an earlier turn gave.
    base = (pending or {}).get("payload") if (pending or {}).get("action") == "reattempt" else ctx.get("partial")
    base = base or {}
    d = req.date if req and req.date else _iso_date(base.get("date"))
    s = req.slot if req and req.slot else base.get("slot")
    excluded = _note_excluded(ctx, u)
    if excluded and d is not None and not (req and req.date) and _day_excluded(d, excluded):
        d = None  # "can't do tomorrow" to "tomorrow evening. Correct?": the evening stays, the day goes
    if excluded and s is not None and not (req and req.slot) and (
            (None, s) in excluded or (d is not None and slots.is_excluded(d, s, excluded))):
        s = None
    if d is not None and _day_excluded(d, list(u.excluded)):
        d = None  # M3: the same turn asks for a day and rules it out: ask, never read it back
    if s is not None and ((None, s) in u.excluded or (d is not None and slots.is_excluded(d, s, u.excluded))):
        s = None
    if d is not None and s is not None:
        ctx.pop("partial", None)
        _propose(session, conv, ctx, turn, lang, d, s, now, prev=pending)
        return
    ctx["partial"] = {"date": d.isoformat() if d else None, "slot": s}
    span = _first_last_dates(now)
    if span is None or not slots.valid_options(now, excluded):
        _handoff(session, conv, "other")
        turn.send("handoff", lang)
    elif d is not None:
        result = slots.check(d, None, now)
        if result != "ok":
            alt = slots.nearest_valid(d, None, now, excluded)
            _event(session, conv, "slot_checked", {"date": d.isoformat(), "slot": None, "result": result, "alternative": _opt(alt)})
            if alt is None:
                _handoff(session, conv, "other")
                turn.send("handoff", lang)
                return
            _confirm_back(session, conv, ctx, turn, lang, alt, templates.alt_confirm_key(result), now, prev=pending)
            return
        left = [o for o in slots.valid_options(now, excluded) if o[0] == d]
        if left and left != [o for o in slots.valid_options(now) if o[0] == d]:
            turn.send("ask_slot_options", lang, options=left)  # "not in the evening": only what is left
        else:
            turn.send("ask_slot_time", lang, date=d)
    else:
        _ask_day(ctx, turn, lang, s, now)


def _excluded(ctx: dict) -> list[tuple[date | None, str | None]]:
    """What the customer ruled out so far, as `slots.is_excluded` reads it."""
    raw = ctx.get("excluded")
    pairs = [(_iso_date(x[0]), x[1]) for x in raw if isinstance(x, (list, tuple)) and len(x) == 2] if isinstance(raw, list) else []
    return [(d, s) for d, s in pairs if (d is not None or s is not None) and s in (None, *slots.SLOTS)]


def _day_excluded(d: date, excluded: list) -> bool:
    return (d, None) in excluded


def _note_excluded(ctx: dict, u: Understanding) -> list[tuple[date | None, str | None]]:
    """Add this turn's exclusions to the earlier ones; an option the customer now asks for is open again."""
    d, s = (u.slot.date, u.slot.slot) if u.slot is not None else (None, None)
    kept = [(xd, xs) for xd, xs in _excluded(ctx)
            if not ((d is not None and xd == d and (xs is None or s in (None, xs))) or (s is not None and xs == s and xd in (None, d)))]
    merged = list(dict.fromkeys(kept + list(u.excluded)))
    if merged:
        ctx["excluded"] = [[xd.isoformat() if xd else None, xs] for xd, xs in merged]
    else:
        ctx.pop("excluded", None)
    return merged


def _ask_day(ctx: dict, turn: _Turn, lang: str | None, s: str | None, now: datetime) -> None:
    """Ask for a day (and a time, when `s` is None). The range is named when it holds only days that are
    open to this customer; otherwise the open options are listed one by one."""
    everything = [o for o in slots.valid_options(now) if s in (None, o[1])]
    left = [o for o in slots.valid_options(now, _excluded(ctx)) if s in (None, o[1])]
    if left:
        in_range = [o for o in everything if left[0][0] <= o[0] <= left[-1][0]]
        if left != in_range or (left != everything and left[0][0] == left[-1][0]):
            turn.send("ask_slot_options", lang, options=left)
            return
    window = slots.valid_options(now)
    if left and left != everything:
        first, last = left[0][0], left[-1][0]
    else:
        first, last = window[0][0], window[-1][0]
    if s is not None and left:
        turn.send("ask_slot_day", lang, slot=s, first_date=first, last_date=last)
    else:
        turn.send("ask_slot", lang, first_date=first, last_date=last)


def _ask_missing(conv: Conversation, ctx: dict, turn: _Turn, lang: str | None, now: datetime,
                 expecting_address: bool = False, *, expecting_city: bool = False) -> None:
    """A bare "yes" while a day or a time is missing: spell out the valid choices instead of asking
    the same open question again (R-04 F6). While an address is being collected, ask for its missing
    part instead (R-04b F9: after "Which city?", that question again). Nothing is written from a bare "yes"."""
    if expecting_city:
        ctx["expecting"] = "city"
        turn.send("ask_city", lang)
        return
    if expecting_address:
        ctx["expecting"] = "address"
        stored = ctx.get("address") or {}
        if isinstance(stored.get("unserved"), str):
            # "Yes, correct" to "we cannot deliver to pincode X": the same answer, not "send the pincode".
            turn.send("pincode_unserviceable", lang, pincode=stored["unserved"])
            return
        turn.send("ask_pincode" if stored.get("line1") and not stored.get("pincode") else "ask_address", lang)
        return
    span = _first_last_dates(now)
    partial = ctx.get("partial") or {}
    d, s = _iso_date(partial.get("date")), partial.get("slot")
    if span is None:
        turn.send("clarify", lang)
        return
    options = slots.valid_options(now, _excluded(ctx))
    if d is not None and s is None:
        choices = [o for o in options if o[0] == d]
    elif s is not None and d is None:
        choices = [o for o in options if o[1] == s]
    else:
        choices = []
    if choices:
        turn.send("ask_slot_options", lang, options=choices)
    else:
        _ask_day(ctx, turn, lang, None, now)


def _iso_date(value) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _opt(option: tuple[date, str] | None) -> dict | None:
    return {"date": option[0].isoformat(), "slot": option[1]} if option else None


def _propose(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
             d: date, s: str, now: datetime, *, prev: dict | None = None) -> None:
    """Check (d, s) at `now`; confirm it back, or the nearest valid option, with an explicit date.
    `prev` is the confirm-back this one replaces (its retry count carries over if the payload is the
    same; a different payload cancels its never-sent ops first)."""
    result = slots.check(d, s, now)
    if result == "ok":
        _event(session, conv, "slot_checked", {"date": d.isoformat(), "slot": s, "result": result, "alternative": None})
        _confirm_back(session, conv, ctx, turn, lang, (d, s), "confirm_reattempt", now, prev=prev)
        return
    alt = slots.nearest_valid(d, s, now, _excluded(ctx)) if result != "bad_slot" else None
    _event(session, conv, "slot_checked", {"date": d.isoformat(), "slot": s, "result": result, "alternative": _opt(alt)})
    if alt is None:
        _handoff(session, conv, "other")
        turn.send("handoff", lang)
        return
    _confirm_back(session, conv, ctx, turn, lang, alt, templates.alt_confirm_key(result), now, prev=prev)


def _repropose(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
               pending: dict, now: datetime) -> None:
    """Ask the open confirm-back again (same payload, so its retry count is kept)."""
    action = pending.get("action")
    if action in PART_B_ACTIONS:
        payload = pending.get("payload")
        if not _payload_ok(action, payload):
            turn.send("clarify", lang)
            return
        # The not-ordered question is asked once; a repeat is the plain return confirm-back.
        key = _confirm_key(action, turn.shipment)
        _ask_confirm(session, conv, ctx, turn, lang, action, payload, key,
                     fields=_confirm_fields(action, payload, turn.shipment), prev=pending)
        return
    booked = _booking(pending.get("payload") or {}) if action == "reattempt" else None
    if booked is None:
        turn.send("clarify", lang)
        return
    _propose(session, conv, ctx, turn, lang, booked[0], booked[1], now, prev=pending)


def _ask_confirm(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
                 action: str, payload: dict, key: str, *, fields: dict | None = None,
                 retries: int | None = None, prev: dict | None = None) -> None:
    """Send the confirm-back `key` for (`action`, `payload`) and wait for the "yes" (C1.3 rule 4).

    N4: `retries` (the not-sent offers already made for this payload) defaults to `prev`'s count
    when `prev` has the same action and payload, else 0. N1: when `prev`, or a write of this
    conversation that never reached the TMS (`ctx["unsent"]`), is for something else, its never-sent
    ops are cancelled before the new question; if that cannot be confirmed, the conversation goes to
    ops instead (never two writes in flight)."""
    if action == "prepaid" and _prepaid_disabled(session, conv, ctx, turn, lang, prev):
        return
    same = bool(prev) and prev.get("action") == action and prev.get("payload") == payload
    if retries is None:
        retries = int(prev.get("retries") or 0) if same else 0
    # C-fix6 N3: the same confirm-back asked again (a re-ask, not the one-time not-sent retry) counts
    # toward MAX_UNCLEAR: the third identical re-ask goes to ops instead, so no loop is possible.
    asks = int(prev.get("asks") or 0) + 1 if same and key not in _RETRY_KEY.values() else 0
    if asks >= MAX_UNCLEAR:
        _unclear_handoff(session, conv, turn.shipment, ctx, turn, lang)
        return
    unsent = ctx.get("unsent")
    stale_unsent = isinstance(unsent, dict) and (unsent.get("action"), unsent.get("payload")) != (action, payload)
    if (prev and not same) or stale_unsent:
        if not _cancel_unsent(session, conv, turn.shipment, "superseded"):
            _handoff(session, conv, "cancel_unconfirmed")
            turn.send("handoff", lang)
            return
        ctx.pop("unsent", None)
    msg = turn.send(key, lang, **(fields or {}))
    if msg is None or conv.state == HANDOFF:  # opted out, or the guard replaced the text
        return
    ctx["pending"] = {"action": action, "payload": payload}
    if same and prev.get("llm"):
        ctx["pending"]["llm"] = True  # C-08: a re-ask keeps the "explicit yes needed" mark
    if retries:
        ctx["pending"]["retries"] = retries
    if asks:
        ctx["pending"]["asks"] = asks
    conv.state = AWAITING_CONFIRMATION
    _event(session, conv, "confirm_back", {"action": action, "payload": payload, "message_id": msg.id})


def _prepaid_disabled(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
                      prev: dict | None) -> bool:
    """C-11: the brand does not take online payment. True when the conversation went to ops instead
    (never-sent ops of an open or earlier confirm-back are cancelled first, N1). Soft while no op
    exists and nobody has taken over: "then cash is fine, deliver tomorrow morning" goes on."""
    if brands.for_brand(turn.shipment.brand).prepaid_enabled:
        return False
    if prev or ctx.get("unsent"):
        _cancel_unsent(session, conv, turn.shipment, "superseded")
        ctx.pop("unsent", None)
    soft = not _has_ops(session, turn.shipment) and not _taken_over(conv)
    _handoff(session, conv, PREPAID_DISABLED, soft=soft)
    if soft:
        ctx["soft_handoff"] = PREPAID_DISABLED
    turn.send("handoff", lang)
    return True


def _confirm_back(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
                  option: tuple[date, str], key: str, now: datetime, *, retries: int | None = None,
                  prev: dict | None = None) -> None:
    """Ask the customer to confirm the re-attempt `option` (explicit date and slot)."""
    d, s = option
    fields: dict = {"date": d, "slot": s}
    if key == "confirm_alt_too_far":
        span = _first_last_dates(now)
        fields["last_date"] = span[1] if span else d
    _ask_confirm(session, conv, ctx, turn, lang, "reattempt", {"date": d.isoformat(), "slot": s}, key,
                 fields=fields, retries=retries, prev=prev)


# ---------------------------------------------------------------- address, prepaid, RTO (C-05b)

def _address_fields(stored: dict) -> AddressInfo:
    invalid = stored.get("invalid")
    return AddressInfo(line1=stored.get("line1") or None, landmark=stored.get("landmark") or None,
                       pincode=stored.get("pincode") or None,
                       invalid_pincodes=tuple(str(p) for p in invalid) if isinstance(invalid, list) else ())


def _address_shown(payload: dict) -> dict:
    """The fields of the address read-back. A landmark that already says where it is ("opp City Bank") is
    shown as given, after the line: the template would write "near opp City Bank". The payload is not
    changed. Kept as it is when the joined text would be cut."""
    landmark = payload.get("landmark")
    joined = f"{payload.get('line1')}, {landmark}"
    if not landmark_has_relation(landmark) or len(joined) > templates.MAX_FIELD_LEN:
        return dict(payload)
    return {**{k: v for k, v in payload.items() if k != "landmark"}, "line1": joined}


def _one_line(value: str | None) -> str | None:
    """The form a field is written and shown in: one line, single spaces (as outbox normalises it)."""
    if not value:
        return None
    text = " ".join(str(value).split())
    return text or None


def _address_turn(session: Session, client: TmsClient, conv: Conversation, shipment: Shipment, ctx: dict,
                  turn: _Turn, lang: str | None, u: Understanding, pending: dict | None, now: datetime) -> None:
    """Collect line / landmark / pincode over turns, check the pincode with the TMS, confirm back.

    A malformed pincode (5 digits, a leading 0...) is never kept, asked about or written: the
    customer is told it is not valid and asked again. The TMS check happens here, in the turn that
    produces the confirm-back (C1.3 rule 5); the "yes" turn only writes."""
    info = u.address or AddressInfo()
    stored = ctx.get("address") if isinstance(ctx.get("address"), dict) else {}
    pending_address = bool(pending) and pending.get("action") == "address" and isinstance(pending.get("payload"), dict)
    if pending_address:
        stored = {**stored, **pending["payload"]}
    base = _address_fields(stored)
    in_pieces = not pending_address and not ctx.get("address_read")
    piece = stored.get("piece") if in_pieces and isinstance(stored.get("piece"), str) else None
    if in_pieces and base.line1 and u.line_unknown and not u.corrects and not ctx.get("piece_asked"):
        # R3 M7: "kothrud" or "Ramesh Kumar": an area or a person? Ask for the whole line once, never guess.
        ctx["piece_asked"], ctx["expecting"] = True, "address"
        turn.send("ask_address_line", lang)
        return
    if in_pieces:
        if piece and info.line1 and not base.line1:
            base = dataclasses.replace(base, line1=piece)
        info, base = _join_piece(info, base, u, refused=bool(ctx.get("line_refusals")))
    if u.pincode_only and not base.line1:
        # "Only the pincode is wrong, it should be 400013": the line we have on file stays. The read-back
        # shows it in full; without a line on file we ask for it as before.
        base = dataclasses.replace(base, line1=_line_on_file(shipment))
    read_back = pending_address or bool(ctx.get("address_read"))
    unit = unit_correction(info.line1) if base.line1 and not info.landmark else None
    fixed = None
    if read_back and base.line1 and not u.leading_yes:
        # B6: one part of the address we read back is corrected; the rest of the line stays. A correction we
        # cannot apply is asked about: the old address is never offered again after it.
        named, floor = split_unit(info.line1)
        if u.swap:
            fixed = replace_number(base.line1, u.swap)
        elif floor:
            fixed = replace_unit(base.line1, named) if named else base.line1
            fixed = set_floor(fixed, floor) if fixed else None
        if fixed is not None:
            info, unit = dataclasses.replace(info, line1=fixed), None
        elif (u.swap or u.correction or floor or (info.line1 and not unit and line_unclear(info.line1))
              or (pending_address and u.intent == ADDRESS and info.is_empty and not u.city and not u.pincode_only)):
            ctx["address"] = {k: v for k, v in stored.items() if k != "invalid"}
            _refuse_line(session, conv, ctx, turn, lang)
            return
        if u.pincode_only and not info.mentions_pincode:
            base = dataclasses.replace(base, pincode=None)  # "the pincode is wrong": not read back again
    if unit and fixed is None and not (pending_address and u.leading_yes):
        # R-08 M2: "no, it is flat 8" changes the unit number of the line we have, never the whole line.
        fixed = replace_unit(base.line1, unit)
        if fixed is None and re.search(r"\d", base.line1) and (read_back or not info.mentions_pincode):
            ctx["address"] = {k: v for k, v in stored.items() if k != "invalid"}
            _refuse_line(session, conv, ctx, turn, lang)
            return
        if fixed is not None:
            info = dataclasses.replace(info, line1=fixed)
    if info.line1 and info.mentions_pincode and fixed is None:
        # A full restatement replaces the old one; a landmark sent before any line belongs to this one (R3 M6).
        base = AddressInfo(landmark=None if base.line1 else base.landmark, invalid_pincodes=base.invalid_pincodes)
    merged = base.merge(info)
    line1, landmark = _one_line(merged.line1), _one_line(merged.landmark)
    pin = merged.pincode if merged.pincode and PINCODE_RE.fullmatch(merged.pincode) else None
    city = u.city or (stored.get("city") if isinstance(stored.get("city"), str) else None)
    ctx["address"] = {"line1": line1, "landmark": landmark, "pincode": pin, "invalid": list(merged.invalid_pincodes)}
    if in_pieces and not line1 and (piece or u.line_piece):
        new_piece = _one_line(u.line_piece)
        ctx["address"]["piece"] = (join_line(piece, new_piece) or new_piece) if piece and new_piece else piece or new_piece
        # "palm court, near metro, 400013": kept until the house number comes
    if city:
        ctx["address"]["city"] = city
        ctx["address"]["city_circle"] = stored.get("city_circle") if not u.city else None
    if u.slot_aside is not None and (u.slot_aside.date is not None or u.slot_aside.slot is not None):
        # R-04b F10: never drop a day / time given with the address; ops arrange it after the write.
        ctx["slot_aside"] = {"date": u.slot_aside.date.isoformat() if u.slot_aside.date else None,
                             "slot": u.slot_aside.slot}

    if pending_address and u.leading_yes and info.line1 and not info.mentions_pincode \
            and _one_line(info.line1) != _one_line(pending["payload"].get("line1")):
        # R-04b F2: "yes but the flat is 9B" / "haan par ..." while the address confirm-back is open is a
        # correction of one part, never a new line1: ask for the full address line again. No write.
        ctx["address"]["line1"] = _one_line(pending["payload"].get("line1"))
        _refuse_line(session, conv, ctx, turn, lang)
        return
    if line1 and line1_suspect(line1):
        # R-04b F2: a line1 that starts with a yes/no, holds an insult, or is only filler / a fragment is
        # never confirmed back (or written): ask for the address line again.
        ctx["address"]["line1"] = None
        _refuse_line(session, conv, ctx, turn, lang)
        return

    if info.invalid_pincodes and not info.pincode:
        ctx["expecting"] = "address"
        turn.send("pincode_invalid", lang, pincode=info.invalid_pincodes[-1])
        return
    if stored.get("line_unsure") and info.line1 is None:
        # B6: the line was corrected in a way we could not read; a pincode or a landmark does not settle it.
        ctx["address"]["line_unsure"] = True
        _refuse_line(session, conv, ctx, turn, lang)
        return
    if not line1:
        ctx["expecting"] = "address"
        turn.send("ask_address_line" if pin else "ask_address", lang)
        return
    if not pin:
        ctx["expecting"] = "address"
        turn.send("ask_pincode", lang)
        return
    if len(line1) > templates.MAX_FIELD_LEN or (landmark and len(landmark) > templates.MAX_FIELD_LEN):
        # The confirm-back could not show it in full, so it could not be confirmed verbatim.
        _handoff(session, conv, "other")
        turn.send("handoff", lang)
        return
    payload = {"line1": line1, "pincode": pin}
    if landmark:
        payload["landmark"] = landmark
    pending_city = pending["payload"].get("city") if pending_address else None
    if pending_city:
        payload["line1"] = drop_city_tail(line1, pending_city)
    if pending_address and u.leading_yes and {k: v for k, v in pending["payload"].items() if k != "city"} == payload:
        # "Yes, <the same address>": the confirmation itself (the pincode was checked last turn).
        _confirmed(session, client, conv, shipment, ctx, turn, lang, pending, now)
        return

    verdict = _check_pincode(session, client, conv, pin)
    if verdict is None:
        _handoff(session, conv, "tms_unavailable")
        turn.send("pincode_check_failed", lang)
        return
    if verdict != "ok":
        ctx["address"]["pincode"] = None
        if verdict != "invalid":
            ctx["address"]["unserved"] = pin
        ctx["expecting"] = "address"
        turn.send("pincode_invalid" if verdict == "invalid" else "pincode_unserviceable", lang, pincode=pin)
        return
    city = _address_city(shipment, pin, line1, ctx["address"])
    if city is None:
        # R-04b F9: another postal circle and a city we cannot tell: ask for it (an open question).
        ctx["address"].pop("city", None)
        ctx["expecting"] = "city"
        turn.send("ask_city", lang)
        return
    payload["city"] = city
    # C-fix6 N5: a last line part naming the same city is not repeated ("Kolkata, Kolkata").
    payload["line1"] = drop_city_tail(line1, city)
    ctx["address"]["city"], ctx["address"]["city_circle"] = city, pin[:2]
    ctx["address_read"] = True  # from here on a new line is a correction, not one more piece
    _ask_confirm(session, conv, ctx, turn, lang, "address", payload, "confirm_address",
                 fields=_address_shown(payload), prev=pending)


def _join_piece(info: AddressInfo, base: AddressInfo, u: Understanding, *, refused: bool) -> tuple[AddressInfo, AddressInfo]:
    """An address given in pieces keeps every piece: this turn's line (or a building name without a
    number, `u.line_piece`) joined to the line of the earlier turns, in this turn's fields. Unchanged
    when the turn corrects or restates the line. `refused`: a line was refused before, so a lone
    "the flat is 9B" stays a fragment (MAX_LINE_REFUSALS)."""
    if info.line1 and base.line1 and u.line_not_place and not u.corrects:
        return dataclasses.replace(info, line1=None), base  # "jaldi karo bhai", "Ramesh Kumar": keep our line
    new = _one_line(info.line1)
    if new and not base.line1:
        new = (None if refused else unit_piece(new)) or new  # "my flat no is 9"
        info = dataclasses.replace(info, line1=new)
    new = new or _one_line(u.line_piece)
    if not new or not base.line1 or u.corrects or line1_suspect(new):
        return info, base
    joined = join_line(base.line1, new)
    if joined is None:
        return info, base
    # The joined line is not a restatement: the landmark and pincode given earlier stay.
    return dataclasses.replace(info, line1=None), dataclasses.replace(base, line1=joined)


def _line_on_file(shipment: Shipment) -> str | None:
    """The shipment's own address line, without its city at the end, or None when there is none, it
    cannot be read back, or it carries a pincode itself."""
    line = drop_city_tail(_one_line(shipment.address_line1), shipment.address_city)
    if not line or line1_suspect(line) or re.search(r"(?<!\d)\d{3}\s?\d{3}(?!\d)", ascii_digits(line)):
        return None
    return line


def _address_city(shipment: Shipment, pin: str, line1: str, stored: dict) -> str | None:
    """R-04b F9: the city written (and shown in the confirm-back) with a new address.

    The shipment's city when the new pincode is in the same postal circle (first 2 digits) as the
    shipment's pincode; otherwise the city the customer named for this circle, the major city of the
    pincode's sorting district, or a major city named in the address line. None: ask the customer."""
    ship_pin = (shipment.address_pincode or "").strip()
    ship_city = _one_line(shipment.address_city)
    by_pin = city_for_pincode(pin)
    if ship_city and PINCODE_RE.fullmatch(ship_pin) and ship_pin[:3] == pin[:3]:
        return ship_city
    if by_pin:
        return by_pin
    if ship_city and PINCODE_RE.fullmatch(ship_pin) and ship_pin[:2] == pin[:2]:
        return ship_city
    given = stored.get("city")
    if isinstance(given, str) and given.strip() and stored.get("city_circle") in (None, pin[:2]):
        return _one_line(given)
    # C-fix6 N2: a major city named in the line, else the place named at its end ("..., Noida").
    return city_in_text(line1) or place_from_line1(line1)


def _refuse_line(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None) -> None:
    """Ask for the address line again; after MAX_LINE_REFUSALS refusals, ops take over (C-fix6 N1:
    never a loop)."""
    if isinstance(ctx.get("address"), dict) and ctx["address"].get("line1"):
        ctx["address"]["line_unsure"] = True
    ctx["line_refusals"] = int(ctx.get("line_refusals", 0) or 0) + 1
    if ctx["line_refusals"] >= MAX_LINE_REFUSALS:
        ctx.pop("expecting", None)
        _handoff(session, conv, "address_unclear")
        turn.send("handoff", lang)
        return
    ctx["expecting"] = "address"
    turn.send("ask_address_line", lang)


def _check_pincode(session: Session, client: TmsClient, conv: Conversation, pincode: str) -> str | None:
    """The TMS pincode check (cached per key by the client): "ok", "invalid", "unserviceable", or
    None when the read failed. Commits first (rule 8). Events carry no pincode value (C3.5)."""
    session.commit()
    try:
        info = client.get_pincode(pincode, deadline=Deadline(get_settings().tms_read_deadline_s))
    except TmsError as e:
        _event(session, conv, "tms_read_failed", {"call": "pincode", "status": e.status, "code": e.code,
                                                  "deadline_exceeded": bool(getattr(e, "deadline_exceeded", False))})
        _event(session, conv, "pincode_checked", {"valid": None, "serviceable": None, "error": e.code or "tms_error"})
        log.warning("pincode check failed conversation=%s status=%s code=%s", conv.id, e.status, e.code)
        return None
    except Exception as e:  # noqa: BLE001  a broken read must not crash the turn
        _event(session, conv, "tms_read_failed", {"call": "pincode", "status": None, "code": None, "deadline_exceeded": False})
        _event(session, conv, "pincode_checked", {"valid": None, "serviceable": None, "error": type(e).__name__})
        log.error("pincode check raised conversation=%s type=%s", conv.id, type(e).__name__)
        return None
    valid = info.get("valid") if isinstance(info, dict) else None
    serviceable = info.get("serviceable") if isinstance(info, dict) else None
    if not isinstance(valid, bool) or (valid and not isinstance(serviceable, bool)):
        _event(session, conv, "pincode_checked", {"valid": None, "serviceable": None, "error": "bad_shape"})
        log.warning("pincode check answer unreadable conversation=%s", conv.id)
        return None
    _event(session, conv, "pincode_checked", {"valid": valid, "serviceable": serviceable if valid else False, "error": None})
    if not valid:
        return "invalid"
    return "ok" if serviceable else "unserviceable"


def _amount(value) -> str | None:
    """The COD amount as shown in the prepaid confirm-back ("399", "1299.50"), or None."""
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    if not (0 < x < 10_000_000):
        return None
    return str(int(x)) if x == int(x) else f"{x:.2f}"


def _confirm_key(action: str, shipment: Shipment) -> str:
    if action == "address":
        return "confirm_address"
    if action == "prepaid":
        return "confirm_prepaid" if _amount(shipment.cod_amount) else "confirm_prepaid_no_amount"
    return "confirm_rto"


def _confirm_fields(action: str, payload: dict, shipment: Shipment) -> dict:
    if action == "address":
        return _address_shown(payload)
    if action == "prepaid":
        amount = _amount(shipment.cod_amount)
        return {"amount": amount} if amount else {}
    return {}


def _payload_ok(action: str, payload) -> bool:
    """Business rules on a pending payload before it is written (defence in depth)."""
    if not isinstance(payload, dict):
        return False
    if action == "address":
        city = payload.get("city")
        return (set(payload) <= {"line1", "landmark", "pincode", "city"} and bool(_one_line(payload.get("line1")))
                and isinstance(payload.get("pincode"), str) and bool(PINCODE_RE.fullmatch(payload["pincode"]))
                and (city is None or (isinstance(city, str) and bool(_one_line(city))
                                      and len(city) <= templates.MAX_FIELD_LEN))
                and not line1_suspect(payload.get("line1")))
    if action == "prepaid":
        return payload == {}
    if action == "rto":
        return set(payload) == {"reason"} and payload["reason"] in RTO_REASONS
    return False


def _prepaid_turn(session: Session, conv: Conversation, shipment: Shipment, ctx: dict, turn: _Turn,
                  lang: str | None, pending: dict | None) -> None:
    """Online payment wanted: confirm the switch back with the COD amount; the "yes" writes it."""
    _ask_confirm(session, conv, ctx, turn, lang, "prepaid", {}, _confirm_key("prepaid", shipment),
                 fields=_confirm_fields("prepaid", {}, shipment), prev=pending)


def _rto_turn(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
              pending: dict | None, reason: str) -> None:
    """A refusal or "not ordered": the return-to-seller confirm-back. "Not ordered" is asked once
    with `confirm_not_ordered` (check with family, otherwise return); never argued with after that."""
    key = "confirm_rto"
    if reason == RTO_NOT_ORDERED and not ctx.get("not_ordered_asked"):
        ctx["not_ordered_asked"] = True
        key = "confirm_not_ordered"
    _ask_confirm(session, conv, ctx, turn, lang, "rto", {"reason": reason}, key, prev=pending)


# ---------------------------------------------------------------- confirm -> write

def _confirmed(session: Session, client: TmsClient, conv: Conversation, shipment: Shipment, ctx: dict,
               turn: _Turn, lang: str | None, pending: dict, now: datetime) -> None:
    action = pending.get("action")
    if action in PART_B_ACTIONS:
        _confirmed_part_b(session, client, conv, shipment, ctx, turn, lang, pending, now)
        return
    booked = _booking(pending.get("payload") or {}) if action == "reattempt" else None
    if booked is None:
        _handoff(session, conv, "other")
        turn.send("handoff", lang)
        return
    d, s = booked
    # Re-validate at confirm time (C1.3 rule 4): a "yes" after the cut-off books nothing.
    result = slots.check(d, s, now)
    if result != "ok":
        _propose(session, conv, ctx, turn, lang, d, s, now, prev=pending)
        return
    payload = {"date": d.isoformat(), "slot": s}
    res = _execute(session, client, conv, shipment, "reattempt", payload)
    if res.ok:
        _resolve(conv, "reattempt", {"action": "reattempt", "op_id": res.op_id, "payload": payload}, RESOLVED, now)
        ctx["booked"] = payload
        ctx.pop("partial", None)
        ctx.pop("unsent", None)
        turn.send("success_reattempt", lang, date=d, slot=s)
        return
    if res.landed == "no":
        ctx["unsent"] = {"action": "reattempt", "payload": payload}
    retries = int(pending.get("retries") or 0)
    if res.status == "unconfirmed" and res.landed == "no" and retries < MAX_NOT_SENT_RETRIES:
        # Nothing reached the TMS: say so, and offer the same booking again (same payload -> same key).
        _event(session, conv, "write_not_sent", {"action": "reattempt", "op_id": res.op_id, "retries": retries})
        _confirm_back(session, conv, ctx, turn, lang, (d, s), "confirm_retry_reattempt", now, retries=retries + 1)
        return
    _write_not_ok(session, conv, turn, lang, res)


def _confirmed_part_b(session: Session, client: TmsClient, conv: Conversation, shipment: Shipment, ctx: dict,
                      turn: _Turn, lang: str | None, pending: dict, now: datetime) -> None:
    """The "yes" to an address / prepaid / RTO confirm-back: exactly one write, no read (rule 5)."""
    action, payload = pending.get("action"), pending.get("payload")
    if not _payload_ok(action, payload):
        _handoff(session, conv, "other")
        turn.send("handoff", lang)
        return
    if action == "prepaid" and _prepaid_disabled(session, conv, ctx, turn, lang, pending):
        return  # switched off while the confirm-back was open
    res = _execute(session, client, conv, shipment, action, payload)
    if res.ok:
        _resolve(conv, _ACTION_OUTCOME[action], {"action": action, "op_id": res.op_id, "payload": payload}, RESOLVED, now)
        for key in ("address", "expecting", "partial", "unsent"):
            ctx.pop(key, None)
        aside = ctx.pop("slot_aside", None)
        _send_success(turn, lang, action, res.response)
        if action == "address" and aside:
            # R-04b F10: the day / time given with the address was not booked: say so, and ops arrange it.
            turn.send("address_slot_note", lang)
            _handoff(session, conv, "slot_after_address")
        return
    if res.landed == "no":
        ctx["unsent"] = {"action": action, "payload": payload}
    retries = int(pending.get("retries") or 0)
    if res.status == "unconfirmed" and res.landed == "no" and retries < MAX_NOT_SENT_RETRIES:
        _event(session, conv, "write_not_sent", {"action": action, "op_id": res.op_id, "retries": retries})
        _ask_confirm(session, conv, ctx, turn, lang, action, payload, _RETRY_KEY[action],
                     fields=_confirm_fields(action, payload, shipment), retries=retries + 1)
        return
    _write_not_ok(session, conv, turn, lang, res)


def _link_sent(response) -> bool:
    """The TMS answer itself shows the payment link it created (never assumed)."""
    return isinstance(response, dict) and isinstance(response.get("payment_link"), str) and bool(response["payment_link"].strip())


def _send_success(turn: _Turn, lang: str | None, action: str, response) -> None:
    if action == "prepaid":
        turn.send("success_prepaid" if _link_sent(response) else "success_prepaid_mode", lang)
    elif action == "address":
        turn.send("success_address", lang)
    else:
        turn.send("success_rto", lang)


def _write_not_ok(session: Session, conv: Conversation, turn: _Turn, lang: str | None,
                  res: outbox.WritebackResult) -> None:
    """Honest reply + handoff for every non-ok result (C1.3 rule 6). Never a success template, and
    never "we have sent your request" when nothing reached the TMS (`landed="no"`)."""
    key, reason = _RESULT_REPLY.get(res.status, ("write_unconfirmed", "write_unconfirmed"))
    if res.landed == "no" and res.status in ("unconfirmed", "failed"):
        key = "write_not_sent"
    _handoff(session, conv, reason)
    turn.send(key, lang)


def _execute(session: Session, client: TmsClient, conv: Conversation, shipment: Shipment, action: str,
             payload: dict) -> outbox.WritebackResult:
    """The only TMS write path. Commits first (rule 8). A TmsError becomes a `failed` result; any
    other exception (H2) is logged with its type and frames (never its message, which may carry
    data) and becomes `unconfirmed` with `landed="unknown"`, so the honest reply and the handoff
    follow instead of a 500."""
    session.commit()
    try:
        return outbox.execute(session, client, shipment, action, payload, conversation_id=conv.id)
    except TmsError as e:
        _safe_rollback(session)
        log.warning("write raised conversation=%s action=%s code=%s", conv.id, action, e.code)
        return outbox.WritebackResult("failed", None, error="tms error", landed="unknown")
    except Exception as e:  # noqa: BLE001  H2: never let a write path crash the turn
        _safe_rollback(session)
        frames = [f"{f.filename.replace(chr(92), '/').rsplit('/', 1)[-1]}:{f.lineno}:{f.name}"
                  for f in traceback.extract_tb(e.__traceback__)][-6:]
        log.error("write raised unexpectedly conversation=%s action=%s type=%s frames=%s",
                  conv.id, action, type(e).__name__, frames)
        return outbox.WritebackResult("unconfirmed", None, error=f"unexpected error: {type(e).__name__}",
                                      landed="unknown")


def _safe_rollback(session: Session) -> None:
    try:
        session.rollback()
    except Exception as e:  # noqa: BLE001
        log.error("rollback after a write error failed type=%s", type(e).__name__)


# ================================================================ retry job hook

# Write action -> conversation outcome (C3.2). Same mapping as the outbox's ACTION_OUTCOME.
_ACTION_OUTCOME = {"reattempt": "reattempt", "address": "address_update", "prepaid": "prepaid", "rto": "rto",
                   "opt_out": "opt_out"}


def apply_retry_success(session: Session, conv: Conversation, op: WritebackOp, *, now: datetime | None = None) -> bool:
    """R-04 N3: the retry job resumed `op` and it succeeded. Record it on the conversation so the
    next customer turn confirms the booking instead of offering it again. Sends no message.

    - The outcome is set when the conversation's outcome is soft (null / handoff / no_reply), or
      already names this op; a different action outcome is never overwritten (event only).
    - A re-attempt sets `ctx["booked"]` the way `_confirmed` does.
    - Not CLOSED: the open confirm-back, the partial slot and any soft handoff are cleared, and the
      conversation becomes RESOLVED (COLLECTING, HANDOFF, AWAITING_CONFIRMATION, OPENED).
    - CLOSED (STOP / abuse): the state is never touched; only the outcome detail is recorded.

    Flushes; the caller (the retry job, under the conversation lock) commits. Returns True when the
    outcome was recorded."""
    now = _now(now)
    if op.status not in OK_STATUSES or op.conversation_id not in (None, conv.id):
        return False
    payload = _op_payload(op) or {}
    outcome = _ACTION_OUTCOME.get(op.action)
    if outcome is None:
        return False
    try:
        prev_op = json.loads(conv.outcome_json or "{}").get("op_id")
    except (TypeError, ValueError, AttributeError):
        prev_op = None
    ctx = _ctx(conv, session)
    detail = {"op_id": op.id} if op.action == "opt_out" else {"action": op.action, "op_id": op.id, "payload": payload}
    takes = conv.outcome in SOFT_OUTCOMES or prev_op == op.id or (
        conv.state == CLOSED and (conv.outcome == "closed" or (conv.outcome == outcome and prev_op is None)))
    _event(session, conv, "retry_applied", {"action": op.action, "op_id": op.id, "recorded": takes})
    if not takes:
        log.warning("retry success not recorded conversation=%s op=%s outcome=%s", conv.id, op.id, conv.outcome)
        return False
    booked = _booking(payload) if op.action == "reattempt" else None
    if booked:
        ctx["booked"] = {"date": booked[0].isoformat(), "slot": booked[1]}
        ctx.pop("partial", None)
        if conv.state != CLOSED:
            ctx["announce_booking"] = True  # the next turn confirms it (no message from here)
    elif op.action in PART_B_ACTIONS and conv.state != CLOSED:
        ctx["announce_outcome"] = op.action  # the next turn tells the customer (no message from here)
        ctx.pop("address", None)
    if conv.state == CLOSED:
        conv.outcome = outcome
        conv.outcome_json = json.dumps(detail, ensure_ascii=False)
    else:
        ctx.pop("pending", None)
        ctx.pop("soft_handoff", None)
        ctx.pop("no_reply_handoff", None)
        ctx.pop("expecting", None)
        _resolve(conv, outcome, detail, RESOLVED, now)
    _save_ctx(conv, ctx)
    session.add(conv)
    session.flush()
    log.info("retry success applied conversation=%s op=%s action=%s state=%s", conv.id, op.id, op.action, conv.state)
    return True


# ================================================================ console hand-back (R-06 F1)

def on_hand_back(session: Session, conv: Conversation, *, now: datetime | None = None) -> None:
    """The console handed the conversation back to the agent (B-10 calls this under the
    conversation lock). An answer given to ops, or a "yes" sent while paused, must never confirm a
    question asked before the takeover, so:
    - the open confirm-back is dropped and AWAITING_CONFIRMATION becomes COLLECTING (the next
      actionable turn runs confirm-back again);
    - a HANDOFF may resume like a soft handoff (still behind confirm-back) while no op of the NDR is
      unresolved (checked on the customer's next actionable turn);
    - CLOSED is never touched;
    - the no-reply silence clock restarts at `now` (R-05 M1).
    Sends no message; flushes, the caller commits."""
    now = _now(now)
    if conv.state == CLOSED:
        return
    ctx = _ctx(conv, session)
    ctx["silence_from"] = now.isoformat()  # R-05 M1: no instant reminder / handoff after a long takeover
    before = conv.state
    dropped = ctx.pop("pending", None) is not None
    ctx.pop("no_reply_handoff", None)  # the hand-back rules below replace the no_reply resume
    if conv.state == AWAITING_CONFIRMATION:
        conv.state = COLLECTING
    if conv.state == HANDOFF:
        ctx["soft_handoff"] = HAND_BACK
    _save_ctx(conv, ctx)
    session.add(conv)
    _event(session, conv, "hand_back_applied", {"from_state": before, "to_state": conv.state,
                                                "pending_dropped": dropped})
    session.flush()
    log.info("hand back applied conversation=%s from=%s to=%s", conv.id, before, conv.state)


# ================================================================ tick (C-07)

def _quiet_hours(now: datetime) -> bool:
    hour = slots.to_ist(now).hour
    return hour >= QUIET_START_HOUR or hour < QUIET_END_HOUR


def tick(session: Session, *, now: datetime | None = None) -> int:
    """Reminder / no_reply handoff pass (C-07; see the module doc). Returns the number of
    conversations it changed. Makes no TMS call and no LLM call. Commits after each conversation it
    changes; a conversation whose lock is busy is skipped (timeout 0) and seen on the next pass."""
    now = _now(now)
    after = timedelta(minutes=float(get_settings().reminder_after_min))
    ids = session.exec(
        select(Conversation.id).where(
            Conversation.state.in_(ACTIVE),  # type: ignore[attr-defined]
            Conversation.agent_paused == False,  # noqa: E712
            Conversation.taken_over_by.is_(None),  # type: ignore[union-attr]
            Conversation.last_agent_at.is_not(None),  # type: ignore[union-attr]
            # A superset: the silence anchor (_silence_since) is never older than last_agent_at. Who spoke
            # last (ops counts as ours, R-05 M1) is checked per conversation by _reminder_target.
            Conversation.last_agent_at <= now - after,  # type: ignore[operator]
        ).order_by(Conversation.last_agent_at)  # type: ignore[arg-type]
    ).all()
    session.commit()  # no read transaction held while working through the list
    changed = 0
    for cid in ids:
        try:
            with conversation_lock(cid, timeout=0):
                try:
                    if _tick_one(session, cid, now, after):
                        session.commit()
                        changed += 1
                    else:
                        session.rollback()
                except Exception as e:  # noqa: BLE001  one conversation never stops the pass
                    _safe_rollback(session)
                    error_id = uuid.uuid4().hex[:8]
                    log.error("tick failed conversation=%s error_id=%s type=%s", cid, error_id, type(e).__name__)
        except LockBusy:
            log.info("tick skipped busy conversation=%s", cid)
    return changed


def _tick_one(session: Session, cid: str, now: datetime, after: timedelta) -> bool:
    """One conversation, under its lock, on freshly read rows. True when it changed."""
    conv = session.exec(
        select(Conversation).where(Conversation.id == cid).execution_options(populate_existing=True)
    ).first()
    if conv is None:
        return False
    shipment = _reminder_target(session, conv)
    if shipment is None:
        return False
    ctx = _ctx(conv, session)
    since = _silence_since(session, conv, ctx)
    if since is None or now - since < after:
        return False
    if _reminders_sent(conv) < MAX_REMINDERS:
        if _quiet_hours(now):
            return False  # the reminder waits for the morning
        return _remind(session, conv, shipment, ctx, now)
    _no_reply_handoff(session, conv, shipment, ctx, now)
    return True


def _reminder_target(session: Session, conv: Conversation) -> Shipment | None:
    """The eligibility checks `tick` and `remind_now` share: the conversation is open (OPENED,
    COLLECTING, AWAITING_CONFIRMATION: never CLOSED, RESOLVED or HANDOFF), not paused or taken over,
    not opted out, the newest non-CLOSED one of its shipment (not superseded), and its last
    customer-visible message is ours. Returns its shipment, or None when not eligible."""
    if conv.state not in ACTIVE or _taken_over(conv):
        return None
    shipment = session.get(Shipment, conv.shipment_id)
    if shipment is None or _opted_out(session, shipment):
        return None
    if not _waiting_for_customer(session, conv) or not _newest_open(session, conv):
        return None
    return shipment


def _reminders_sent(conv: Conversation) -> int:
    """Reminders already sent; `reminder_sent_at` is the marker (MAX_REMINDERS is 1)."""
    return 0 if conv.reminder_sent_at is None else 1


def remind_now(session: Session, conv: Conversation, now: datetime | None, *, ignore_quiet_hours: bool) -> bool:
    """Send the no-reply reminder to one conversation now (B-11 demo "Non-responder follow-up",
    R-00c N3). The same path as `tick`: the `reminder` template (explicit dates, promise guard via
    `templates.render`), the `reminder` event, `reminder_sent_at`, and on `web` the open confirm-back
    is dropped (`pending_dropped`), so a later "yes" cannot confirm it.

    Eligible only under `tick`'s rules (`_reminder_target`) and while fewer than MAX_REMINDERS
    reminders were sent; the silence interval (REMINDER_AFTER_MIN) is not waited for.
    `ignore_quiet_hours` skips only the 21:00-09:00 IST check. A window with no bookable day sends
    nothing (tick would hand off instead; that stays tick's job).

    Returns True when the reminder was sent (CONTRACTS C1.1 v2.5); False means nothing changed: not
    open, paused or taken over, opted out, already reminded, not the newest open conversation, or
    the customer spoke last (a second call returns False). Makes no TMS or LLM call. The caller holds
    the conversation lock, passes a freshly loaded conversation, and commits or rolls back; this
    function only flushes."""
    now = _now(now)
    shipment = _reminder_target(session, conv)
    if shipment is None or _reminders_sent(conv) >= MAX_REMINDERS:
        return False
    if _quiet_hours(now) and not ignore_quiet_hours:
        return False
    span = _first_last_dates(now)
    if span is None:
        return False
    return _send_reminder(session, conv, shipment, _ctx(conv, session), now, span) is not None


def _waiting_for_customer(session: Session, conv: Conversation) -> bool:
    """The last customer-visible message of the conversation is ours, the agent's or an ops user's
    (R-05 M1: after takeover -> ops reply -> hand-back the last message is `ops`). Ids order them."""
    last = session.exec(
        select(Message.role).where(Message.conversation_id == conv.id,
                                   Message.role.in_(("agent", "customer", "ops")))  # type: ignore[attr-defined]
        .order_by(Message.id.desc())  # type: ignore[union-attr]
    ).first()
    return last in ("agent", "ops")


def _silence_since(session: Session, conv: Conversation, ctx: dict) -> datetime | None:
    """R-05 M1: when the customer's silence started: the latest of `last_agent_at` (the agent's last
    message, on the turn's clock), the newest ops message's `created_at` (the console's ops send does
    not move `last_agent_at`), and the hand-back time (`ctx["silence_from"]`, set by `on_hand_back`,
    so a long takeover never triggers an instant reminder or handoff). None when nothing of ours was
    ever sent."""
    newest = session.exec(
        select(func.max(Message.created_at)).where(Message.conversation_id == conv.id, Message.role == "ops")
    ).first()
    marks = [t for t in (conv.last_agent_at, newest, _aware(ctx.get("silence_from"))) if t is not None]
    return max((_as_utc(t) for t in marks), default=None)


def _aware(value) -> datetime | None:
    try:
        t = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return t if t is not None and t.tzinfo is not None else None


def _as_utc(t: datetime) -> datetime:
    """Compare stored times as aware UTC (C3.1: naive stored values are UTC)."""
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


def _newest_open(session: Session, conv: Conversation) -> bool:
    """C1.3 rule 13: only the newest non-terminal conversation of a shipment is reminded."""
    newest = session.exec(
        select(Conversation.id).where(Conversation.shipment_id == conv.shipment_id, Conversation.state != CLOSED)
        .order_by(Conversation.created_at.desc(), Conversation.id.desc())  # type: ignore[attr-defined]
    ).first()
    return newest == conv.id


def _remind(session: Session, conv: Conversation, shipment: Shipment, ctx: dict, now: datetime) -> bool:
    span = _first_last_dates(now)
    if span is None:  # no bookable day to name: ops instead of a reminder without a date
        _no_reply_handoff(session, conv, shipment, ctx, now)
        return True
    return _send_reminder(session, conv, shipment, ctx, now, span) is not None


def _send_reminder(session: Session, conv: Conversation, shipment: Shipment, ctx: dict, now: datetime,
                   span: tuple[date, date]) -> Message | None:
    """The reminder itself (shared by `tick` and `remind_now`). None when nothing was sent."""
    turn = _Turn(session, conv, shipment, now)
    msg = turn.send("reminder", _reply_lang(conv, ctx), first_date=span[0], last_date=span[1])
    if msg is None:  # opted out meanwhile
        return None
    conv.reminder_sent_at = now
    dropped = False
    if conv.state == AWAITING_CONFIRMATION and conv.channel != "eval":
        # The customer now sees a newer message than the confirm-back: a later "yes" must not
        # confirm it. The re-attempt values are kept as the partial slot. (eval: C4.7, kept.)
        pending = ctx.pop("pending", None) or {}
        dropped = True
        if pending.get("action") == "reattempt" and isinstance(pending.get("payload"), dict):
            ctx["partial"] = {"date": pending["payload"].get("date"), "slot": pending["payload"].get("slot")}
        conv.state = COLLECTING
    _save_ctx(conv, ctx)
    session.add(conv)
    detail: dict = {"message_id": msg.id}
    if dropped:
        detail["pending_dropped"] = True
    _event(session, conv, "reminder", detail)
    session.flush()
    log.info("reminder sent conversation=%s channel=%s state=%s", conv.id, conv.channel, conv.state)
    return msg


def _no_reply_handoff(session: Session, conv: Conversation, shipment: Shipment, ctx: dict, now: datetime) -> None:
    prev = conv.state
    conv.state = HANDOFF
    if conv.outcome in SOFT_OUTCOMES:
        conv.outcome = NO_REPLY
        conv.outcome_json = "{}"
    ctx["no_reply_handoff"] = {"state": prev}
    ctx.pop("soft_handoff", None)
    _save_ctx(conv, ctx)
    session.add(conv)
    msg = None
    if not _quiet_hours(now):
        turn = _Turn(session, conv, shipment, now)
        msg = turn.send("handoff", _reply_lang(conv, ctx))
    # C-07 follow-up: the note's message id (null in quiet hours or when nothing was sent), so the
    # console can mark it `delivered: false` on eval conversations.
    _event(session, conv, "handoff", {"reason": NO_REPLY, "soft": True, "message_id": msg.id if msg is not None else None})
    session.flush()
    log.info("handoff conversation=%s reason=%s from=%s", conv.id, NO_REPLY, prev)
