"""Conversation orchestrator (CONTRACTS C1): one NDR conversation, rules first, confirm -> write.

Entry points (C1.1): `start_conversation`, `handle_customer_message`, `tick` (stub until C-07).

Part a (C-05a) covers: the re-attempt flow, confirm-back before every write with the slot
re-validated against IST `now` when the "yes" arrives, STOP (opt-out write + `OptOut` row + one
acknowledgement, then silence), abuse (terminal close, no delivery-outcome write), discount
requests (no-promise reply), off-topic (redirect), honest replies and a handoff for every non-ok
write result, and the RESOLVED / HANDOFF / CLOSED semantics of C4.5. Address, prepaid, RTO and
not-ordered are C-05b: until then those intents are handed to ops (`_part_b`).

Rules this module relies on:
- Every reply is a reviewed template rendered by `templates.render`, which runs the promise guard;
  a blocked text is replaced by the handoff template (C1.3 rule 2). The LLM never writes replies.
- Every TMS write goes through `outbox.execute` (module attribute, so tests can swap it) and
  success is claimed only when `result.ok` (C1.3 rule 3). Part a makes no TMS reads.
- `confirm_yes` is acted on only in AWAITING_CONFIRMATION, and only while the last agent message
  was that confirm-back: any other reply clears the pending action, so a stray "yes" can never
  confirm something older than the last question.
- The session is committed before every TMS call (C1.3 rule 8).
- Customer text, `line1` and `landmark` are never logged (R-03 F12): logs carry ids, intents and
  states only.
- Handoffs are hard (holding reply only, never a write), except a handoff after MAX_UNCLEAR unclear
  turns made while no op exists for the NDR and no human has taken over (R-04 F1, lead decision):
  that one is soft, and a later actionable turn (a slot, address, prepaid, refuse, not-ordered)
  resumes COLLECTING and is handled normally. STOP and abuse win in every state anyway.
- A write that never reached the TMS (`unconfirmed`, `landed="no"`) is not terminal the first
  time: the same confirm-back is offered again (`confirm_retry_reattempt`) and a "yes" re-runs
  `outbox.execute` with the same payload, hence the same Idempotency-Key (lead decision, C-fix4).
  The offer is made at most once per pending payload: `pending["retries"]` survives every re-ask
  of the same payload (R-04 N4).
- A never-sent op must not be booked behind the customer's back (R-04 N1): when the customer
  declines a confirm-back, when a different slot is proposed instead, on STOP and on the abuse
  close, `outbox.cancel_unsent` marks the NDR's never-sent ops `rejected` first (committed before,
  rule 8). If that cannot be confirmed, a decline goes to ops instead of "nothing has changed".
- `apply_retry_success` is the retry job's hook when a resumed write succeeds (R-04 N3).
"""
from __future__ import annotations

import json
import logging
import traceback
import uuid
from datetime import date, datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.agent import slots, templates
from app.agent.lang import LANGUAGES, UNDETERMINED, detect_language, normalize_language
from app.agent.nlu import (
    ABUSE, ADDRESS, CONFIRM_NO, CONFIRM_YES, DISCOUNT, NOT_ORDERED, OFF_TOPIC, OPENER, PREPAID, REFUSE,
    RESCHEDULE, UNCLEAR, Understanding, understand,
)
from app.config import get_settings
from app.models import Conversation, Message, OptOut, Shipment, WritebackOp, utcnow
from app.safety.guard import is_stop
from app.safety.pii import phone_hmac
from app.timeline import add_event
from app.tms import adapter
from app.tms.client import TmsClient, TmsError
from app.writeback import outbox

log = logging.getLogger("agent")

__all__ = ["start_conversation", "handle_customer_message", "tick", "apply_retry_success"]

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
# A write that never reached the TMS is offered again this many times before the handoff.
MAX_NOT_SENT_RETRIES = 1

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


def _store_agent(session: Session, conv: Conversation, text: str, lang: str | None) -> Message:
    msg = Message(conversation_id=conv.id, role="agent", text=text, language=lang)
    session.add(msg)
    conv.last_agent_at = utcnow()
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

    def __init__(self, session: Session, conv: Conversation, shipment: Shipment):
        self.session, self.conv, self.shipment = session, conv, shipment
        self.texts: list[str] = []
        self.last_message: Message | None = None

    def send(self, key: str, lang: str | None, *, stop_ack: bool = False, **fields) -> Message | None:
        """Render `key` and store it as an agent message, unless the AWB is opted out (C1.3 rule 2;
        `stop_ack` is the single exception). A guard-blocked text becomes the handoff template."""
        if not stop_ack and _opted_out(self.session, self.shipment):
            return None
        fields.setdefault("brand", self.shipment.brand or "Dellivery")
        try:
            text = templates.render(key, lang, **_fields_for(key, fields))
        except templates.PromiseBlockedError as e:
            _event(self.session, self.conv, "guard_blocked", {"reasons": list(e.reasons)})
            log.warning("guard blocked conversation=%s template=%s", self.conv.id, key)
            text = templates.render("handoff", lang)
            _handoff(self.session, self.conv, "guard_blocked")
        msg = _store_agent(self.session, self.conv, text, lang)
        self.texts.append(text)
        self.last_message = msg
        return msg


def _fields_for(key: str, fields: dict) -> dict:
    """Only the fields the template uses (extra fields could carry data a template never shows)."""
    used: set[str] = set()
    for text in templates.TEMPLATES[key].values():
        used |= templates.template_fields(text)
    derived = {"when": ("date", "slot"), "slot_label": ("slot",), "address": ("line1", "landmark", "city", "pincode")}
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
    turn = _Turn(session, conv, shipment)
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
    text = text if isinstance(text, str) else ""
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

    turn = _Turn(session, conv, shipment)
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

    pending = ctx.get("pending") if conv.state == AWAITING_CONFIRMATION else None
    expecting = "confirm" if pending else ("address" if ctx.get("expecting") == "address" else None)
    pending_slot = _booking(pending["payload"]) if pending and pending.get("action") == "reattempt" else None
    u = understand(text, now, lang_context=lang_ctx, expecting=expecting, pending=pending_slot,
                   reason_code=shipment.reason_code, stop_detector=is_stop)
    inbound.language = u.lang if u.lang in LANGUAGES else None
    _update_language(conv, ctx, inbound.language)
    session.add(inbound)
    session.flush()
    _event(session, conv, "intent", {"intent": u.intent, "language": u.lang, "source": "rules", "message_id": inbound.id})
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

    _save_ctx(conv, ctx)
    session.add(conv)
    session.flush()
    return turn.texts


def _resumable(session: Session, conv: Conversation, shipment: Shipment, ctx: dict, u: Understanding) -> bool:
    """R-04 F1: a soft (unclear) handoff resumes on an actionable turn, while no op exists for the
    NDR, no human has taken over, and no action outcome was recorded since."""
    return (bool(ctx.get("soft_handoff")) and conv.outcome in SOFT_OUTCOMES and not _taken_over(conv)
            and bool(RESUME_INTENTS.intersection(u.intents)) and not _has_ops(session, shipment))


def _resume(session: Session, conv: Conversation, ctx: dict) -> None:
    ctx.pop("soft_handoff", None)
    ctx["unclear"] = 0
    conv.state = COLLECTING
    if conv.outcome == "handoff":
        conv.outcome = None
        conv.outcome_json = "{}"
    session.add(conv)
    _event(session, conv, "handoff_resumed", {"reason": "unclear"})
    log.info("soft handoff resumed conversation=%s", conv.id)


def _detected(text: str, lang_ctx: str | None) -> str | None:
    found = detect_language(text, lang_ctx)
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


def _resolved_turn(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
                   u: Understanding, now: datetime) -> None:
    booked = _booking(ctx.get("booked") or {})
    announce = ctx.pop("announce_booking", None)
    if u.intent == DISCOUNT:
        turn.send("no_promise", lang)
        return
    if announce and booked and u.intent not in RESUME_INTENTS:
        # N3: the retry job booked it while the customer waited: confirm it, never offer it again.
        _repeat_booking(session, conv, turn, lang, booked)
        return
    if u.intent == RESCHEDULE and booked:
        want_date = (u.slot.date if u.slot else None) or booked[0]
        want_slot = (u.slot.slot if u.slot else None) or booked[1]
        if (want_date, want_slot) == booked:
            _repeat_booking(session, conv, turn, lang, booked)
            return
        _handoff(session, conv, "slot_change_after_booking")
        turn.send("slot_change_handoff", lang)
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
    conv.state = COLLECTING  # OPENED means no customer turn yet (C3.2); a confirm-back sets it again
    if u.intent not in (UNCLEAR, OPENER):
        ctx["unclear"] = 0
    slot_in_turn = (RESCHEDULE in u.intents and u.slot is not None
                    and (u.slot.date is not None or u.slot.slot is not None))

    if u.intent == CONFIRM_YES and pending:
        _confirmed(session, client, conv, shipment, ctx, turn, lang, pending, now)
    elif u.intent == CONFIRM_NO and pending:
        # "Nothing has been changed" must be true: cancel any never-sent op first (N1).
        if _cancel_unsent(session, conv, shipment, "declined"):
            turn.send("declined", lang)
        else:
            _handoff(session, conv, "cancel_unconfirmed")
            turn.send("handoff", lang)
    elif u.intent == UNCLEAR and pending and u.leading_yes:
        # "yes, but ..." with nothing usable: ask the same confirm-back again (re-validated). No write.
        _repropose(session, conv, ctx, turn, lang, pending, now)
    elif u.intent == RESCHEDULE:
        _reschedule(session, conv, ctx, turn, lang, u, pending, now)
    elif u.intent == DISCOUNT:
        # Never a promise. A slot in the same turn, or an open confirm-back, carries on after the
        # no-promise reply (R-04 F6), except on a prompt-injection turn (off_topic alongside).
        turn.send("no_promise", lang)
        if OFF_TOPIC not in u.intents and conv.state != HANDOFF:
            if slot_in_turn:
                _reschedule(session, conv, ctx, turn, lang, u, pending, now)
            elif pending:
                _repropose(session, conv, ctx, turn, lang, pending, now)
    elif u.intent == OFF_TOPIC:
        turn.send("redirect", lang)
    elif u.intent in (ADDRESS, PREPAID, REFUSE, NOT_ORDERED):
        _part_b(session, conv, turn, lang)
    elif u.intent == CONFIRM_YES:
        # A bare "yes" with no open confirm-back is never acted on: offer what is missing.
        _ask_missing(conv, ctx, turn, lang, now)
    elif u.intent == OPENER:
        # "Hi, who is this?" / "mera parcel kab aayega?": the NDR reason and its ask (R-04 F1).
        if pending:
            _repropose(session, conv, ctx, turn, lang, pending, now)
        else:
            _opener(conv, turn, lang, now)
    else:  # unclear, or a bare "no" with nothing pending
        ctx["unclear"] = int(ctx.get("unclear", 0)) + 1
        if ctx["unclear"] >= MAX_UNCLEAR:
            soft = not _has_ops(session, shipment) and not _taken_over(conv)
            _handoff(session, conv, "unclear", soft=soft)
            if soft:
                ctx["soft_handoff"] = True
            turn.send("handoff", lang)
        else:
            turn.send("clarify", lang)


def _opener(conv: Conversation, turn: _Turn, lang: str | None, now: datetime) -> None:
    key = templates.opener_key(conv.reason_code)
    span = _first_last_dates(now)
    if span is None and "first_date" in templates.template_fields(templates.TEMPLATES[key]["en"]):
        turn.send(templates.greeting_key(conv.reason_code), lang)
        return
    fields = {"first_date": span[0], "last_date": span[1]} if span else {}
    turn.send(key, lang, **fields)


def _part_b(session: Session, conv: Conversation, turn: _Turn, lang: str | None) -> None:
    """Address, prepaid, RTO and not-ordered flows arrive in C-05b. Until then: hand to ops."""
    _handoff(session, conv, "other")
    turn.send("handoff", lang)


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
    if d is not None and s is not None:
        ctx.pop("partial", None)
        _propose(session, conv, ctx, turn, lang, d, s, now, prev=pending)
        return
    ctx["partial"] = {"date": d.isoformat() if d else None, "slot": s}
    span = _first_last_dates(now)
    if span is None:
        _handoff(session, conv, "other")
        turn.send("handoff", lang)
    elif d is not None:
        result = slots.check(d, None, now)
        if result != "ok":
            alt = slots.nearest_valid(d, None, now)
            _event(session, conv, "slot_checked", {"date": d.isoformat(), "slot": None, "result": result, "alternative": _opt(alt)})
            if alt is None:
                _handoff(session, conv, "other")
                turn.send("handoff", lang)
                return
            _confirm_back(session, conv, ctx, turn, lang, alt, templates.alt_confirm_key(result), now, prev=pending)
            return
        turn.send("ask_slot_time", lang, date=d)
    elif s is not None:
        turn.send("ask_slot_day", lang, slot=s, first_date=span[0], last_date=span[1])
    else:
        turn.send("ask_slot", lang, first_date=span[0], last_date=span[1])


def _ask_missing(conv: Conversation, ctx: dict, turn: _Turn, lang: str | None, now: datetime) -> None:
    """A bare "yes" while a day or a time is missing: spell out the valid choices instead of asking
    the same open question again (R-04 F6). Nothing is booked from a bare "yes"."""
    span = _first_last_dates(now)
    partial = ctx.get("partial") or {}
    d, s = _iso_date(partial.get("date")), partial.get("slot")
    if span is None:
        turn.send("clarify", lang)
        return
    options = slots.valid_options(now)
    if d is not None and s is None:
        choices = [o for o in options if o[0] == d]
    elif s is not None and d is None:
        choices = [o for o in options if o[1] == s]
    else:
        choices = []
    if choices:
        turn.send("ask_slot_options", lang, options=choices)
    else:
        turn.send("ask_slot", lang, first_date=span[0], last_date=span[1])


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
    alt = slots.nearest_valid(d, s, now) if result != "bad_slot" else None
    _event(session, conv, "slot_checked", {"date": d.isoformat(), "slot": s, "result": result, "alternative": _opt(alt)})
    if alt is None:
        _handoff(session, conv, "other")
        turn.send("handoff", lang)
        return
    _confirm_back(session, conv, ctx, turn, lang, alt, templates.alt_confirm_key(result), now, prev=prev)


def _repropose(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
               pending: dict, now: datetime) -> None:
    booked = _booking(pending.get("payload") or {}) if pending.get("action") == "reattempt" else None
    if booked is None:
        turn.send("clarify", lang)
        return
    _propose(session, conv, ctx, turn, lang, booked[0], booked[1], now, prev=pending)


def _confirm_back(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
                  option: tuple[date, str], key: str, now: datetime, *, retries: int | None = None,
                  prev: dict | None = None) -> None:
    """Ask the customer to confirm `option`. N4: `retries` (the not-sent offers already made for
    this payload) defaults to `prev`'s count when `prev` has the same payload, else 0. N1: when
    `prev` had a different payload, its never-sent ops are cancelled before the new question; if
    that cannot be confirmed, the conversation goes to ops instead (no second booking in flight)."""
    d, s = option
    payload = {"date": d.isoformat(), "slot": s}
    same = bool(prev) and prev.get("action") == "reattempt" and prev.get("payload") == payload
    if retries is None:
        retries = int(prev.get("retries") or 0) if same else 0
    if prev and not same and not _cancel_unsent(session, conv, turn.shipment, "superseded"):
        _handoff(session, conv, "cancel_unconfirmed")
        turn.send("handoff", lang)
        return
    fields: dict = {"date": d, "slot": s}
    if key == "confirm_alt_too_far":
        span = _first_last_dates(now)
        fields["last_date"] = span[1] if span else d
    msg = turn.send(key, lang, **fields)
    if msg is None or conv.state == HANDOFF:  # opted out, or the guard replaced the text
        return
    ctx["pending"] = {"action": "reattempt", "payload": payload}
    if retries:
        ctx["pending"]["retries"] = retries
    conv.state = AWAITING_CONFIRMATION
    _event(session, conv, "confirm_back", {"action": "reattempt", "payload": payload, "message_id": msg.id})


# ---------------------------------------------------------------- confirm -> write

def _confirmed(session: Session, client: TmsClient, conv: Conversation, shipment: Shipment, ctx: dict,
               turn: _Turn, lang: str | None, pending: dict, now: datetime) -> None:
    if pending.get("action") != "reattempt":
        _part_b(session, conv, turn, lang)
        return
    booked = _booking(pending.get("payload") or {})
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
        turn.send("success_reattempt", lang, date=d, slot=s)
        return
    retries = int(pending.get("retries") or 0)
    if res.status == "unconfirmed" and res.landed == "no" and retries < MAX_NOT_SENT_RETRIES:
        # Nothing reached the TMS: say so, and offer the same booking again (same payload -> same key).
        _event(session, conv, "write_not_sent", {"action": "reattempt", "op_id": res.op_id, "retries": retries})
        _confirm_back(session, conv, ctx, turn, lang, (d, s), "confirm_retry_reattempt", now, retries=retries + 1)
        return
    _write_not_ok(session, conv, turn, lang, res)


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
    if conv.state == CLOSED:
        conv.outcome = outcome
        conv.outcome_json = json.dumps(detail, ensure_ascii=False)
    else:
        ctx.pop("pending", None)
        ctx.pop("soft_handoff", None)
        ctx.pop("expecting", None)
        _resolve(conv, outcome, detail, RESOLVED, now)
    _save_ctx(conv, ctx)
    session.add(conv)
    session.flush()
    log.info("retry success applied conversation=%s op=%s action=%s state=%s", conv.id, op.id, op.action, conv.state)
    return True


# ================================================================ tick

def tick(session: Session, *, now: datetime | None = None) -> int:
    """Reminder/handoff pass (C-07). Stub: changes nothing."""
    return 0
