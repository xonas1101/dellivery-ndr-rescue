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
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, timezone

from sqlmodel import Session, select

from app.agent import slots, templates
from app.agent.lang import LANGUAGES, UNDETERMINED, detect_language, normalize_language
from app.agent.nlu import (
    ABUSE, ADDRESS, CONFIRM_NO, CONFIRM_YES, DISCOUNT, NOT_ORDERED, OFF_TOPIC, PREPAID, REFUSE,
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

__all__ = ["start_conversation", "handle_customer_message", "tick"]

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
# Consecutive unclear turns before the conversation goes to ops (one clarifying question first).
MAX_UNCLEAR = 2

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


def _ctx(conv: Conversation) -> dict:
    try:
        data = json.loads(conv.context_json or "{}")
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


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


def _handoff(session: Session, conv: Conversation, reason: str) -> None:
    conv.state = HANDOFF
    if conv.outcome in SOFT_OUTCOMES:
        conv.outcome = "handoff"
        conv.outcome_json = "{}"
    session.add(conv)
    _event(session, conv, "handoff", {"reason": reason})
    log.info("handoff conversation=%s reason=%s", conv.id, reason)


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
) -> tuple[str, list[str]]:
    """Create the conversation and greet (C1.3 rules 12-13). Makes no TMS calls."""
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
        if not _opted_out(session, shipment):
            session.add(OptOut(tenant=shipment.tenant, awb=shipment.awb, phone_hmac=_phone_hmac(shipment),
                               source="tms", conversation_id=conv.id))
            _event(session, conv, "opt_out", {"source": "tms", "op_id": None})
        _resolve(conv, "opt_out", {"op_id": None}, CLOSED, now)
        _save_ctx(conv, ctx)
        session.add(conv)
        _event(session, conv, "conversation_started", {"channel": channel, "language": preferred or UNDETERMINED, "opted_out": True})
        session.flush()
        return conv.id, []

    _event(session, conv, "conversation_started", {"channel": channel, "language": preferred or UNDETERMINED, "opted_out": False})
    turn = _Turn(session, conv, shipment)
    lang = preferred  # None -> en + hi (F9)

    # The greeting reflects the write-back state: never invite a second, different re-attempt.
    local = _local_reattempt(session, shipment)
    tms_booking = adapter.existing_reattempt(tms_shipment) if isinstance(tms_shipment, dict) else None
    if local is not None and local.status in OK_STATUSES and (booked := _booking(json.loads(local.payload_json))):
        _resolve(conv, "reattempt", {"action": "reattempt", "op_id": local.id, "payload": json.loads(local.payload_json)}, RESOLVED, now)
        ctx["booked"] = {"date": booked[0].isoformat(), "slot": booked[1]}
        turn.send("success_reattempt", lang, date=booked[0], slot=booked[1])
    elif local is not None and local.status in IN_FLIGHT_STATUSES:
        _handoff(session, conv, "write_unconfirmed")
        turn.send("write_unconfirmed", lang)
    elif tms_booking and (booked := _booking(tms_booking)):
        # Booked in the TMS outside this conversation (C1.3 rule 12). No op of ours: outcome stays null.
        conv.state = RESOLVED
        ctx["booked"] = {"date": booked[0].isoformat(), "slot": booked[1]}
        turn.send("success_reattempt", lang, date=booked[0], slot=booked[1])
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
    ctx = _ctx(conv)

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
    (none while paused), CLOSED with outcome opt_out."""
    session.add(OptOut(tenant=shipment.tenant, awb=shipment.awb, phone_hmac=_phone_hmac(shipment),
                       source="customer", conversation_id=conv.id))
    ctx.pop("pending", None)
    _resolve(conv, "opt_out", {"op_id": None}, CLOSED, now)
    _save_ctx(conv, ctx)
    session.add(conv)
    session.commit()  # the opt-out is durable before the TMS call (rule 8)

    result = _execute(session, client, conv, shipment, "opt_out", {})
    conv.outcome_json = json.dumps({"op_id": result.op_id})
    _event(session, conv, "opt_out", {"source": "customer", "op_id": result.op_id})
    _event(session, conv, "conversation_closed", {"reason": "opt_out"})
    if not result.ok:
        log.warning("opt-out write not confirmed conversation=%s status=%s", conv.id, result.status)
    if not conv.agent_paused:
        turn.send("opt_out_ack", _reply_lang(conv, ctx), stop_ack=True)
    session.add(conv)
    session.flush()


def _abuse_close(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None, now: datetime) -> None:
    """Polite terminal close with the support contact; no delivery-outcome write (C4.5)."""
    ctx.pop("pending", None)
    turn.send("abuse_close", lang, ops_contact=get_settings().ops_contact)
    if conv.outcome in SOFT_OUTCOMES:
        _resolve(conv, "closed", {}, CLOSED, now)
    else:
        conv.state = CLOSED  # an earlier ok write stays the outcome (C3.2: outcome = what the TMS shows)
    _event(session, conv, "conversation_closed", {"reason": "abuse"})


# ---------------------------------------------------------------- RESOLVED

def _resolved_turn(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
                   u: Understanding, now: datetime) -> None:
    booked = _booking(ctx.get("booked") or {})
    if u.intent == DISCOUNT:
        turn.send("no_promise", lang)
        return
    if u.intent == RESCHEDULE and booked:
        want_date = (u.slot.date if u.slot else None) or booked[0]
        want_slot = (u.slot.slot if u.slot else None) or booked[1]
        if (want_date, want_slot) == booked:
            turn.send("success_reattempt", lang, date=booked[0], slot=booked[1])
            return
        _handoff(session, conv, "slot_change_after_booking")
        turn.send("slot_change_handoff", lang)
        return
    if u.intent in (RESCHEDULE, ADDRESS, PREPAID, REFUSE, NOT_ORDERED):
        # Any change after a successful write needs a human; never a second write from here.
        _handoff(session, conv, "slot_change_after_booking" if booked else "other")
        turn.send("slot_change_handoff" if booked else "handoff", lang)
        return
    turn.send("thanks", lang)  # thanks, ok, yes, a question


# ---------------------------------------------------------------- OPENED / COLLECTING / AWAITING_CONFIRMATION

def _active_turn(session: Session, client: TmsClient, conv: Conversation, shipment: Shipment, ctx: dict,
                 turn: _Turn, lang: str | None, u: Understanding, now: datetime) -> None:
    pending = ctx.pop("pending", None) if conv.state == AWAITING_CONFIRMATION else None
    ctx.pop("pending", None)  # a pending action is valid only right after its confirm-back
    conv.state = COLLECTING  # OPENED means no customer turn yet (C3.2); a confirm-back sets it again
    if u.intent != UNCLEAR:
        ctx["unclear"] = 0

    if u.intent == CONFIRM_YES and pending:
        _confirmed(session, client, conv, shipment, ctx, turn, lang, pending, now)
    elif u.intent == CONFIRM_NO and pending:
        turn.send("declined", lang)
    elif u.intent == UNCLEAR and pending and u.leading_yes:
        # "yes, but ..." with nothing usable: ask the same confirm-back again (re-validated). No write.
        _repropose(session, conv, ctx, turn, lang, pending, now)
    elif u.intent == RESCHEDULE:
        _reschedule(session, conv, ctx, turn, lang, u, pending, now)
    elif u.intent == DISCOUNT:
        turn.send("no_promise", lang)
    elif u.intent == OFF_TOPIC:
        turn.send("redirect", lang)
    elif u.intent in (ADDRESS, PREPAID, REFUSE, NOT_ORDERED):
        _part_b(session, conv, turn, lang)
    elif u.intent == CONFIRM_YES:
        # A bare "yes" with no open confirm-back is never acted on: ask for what is missing.
        _ask_missing(conv, ctx, turn, lang, now)
    else:  # unclear, or a bare "no" with nothing pending
        ctx["unclear"] = int(ctx.get("unclear", 0)) + 1
        if ctx["unclear"] >= MAX_UNCLEAR:
            _handoff(session, conv, "unclear")
            turn.send("handoff", lang)
        else:
            turn.send("clarify", lang)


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
        _propose(session, conv, ctx, turn, lang, d, s, now)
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
            _confirm_back(session, conv, ctx, turn, lang, alt, templates.alt_confirm_key(result), now)
            return
        turn.send("ask_slot_time", lang, date=d)
    elif s is not None:
        turn.send("ask_slot_day", lang, slot=s, first_date=span[0], last_date=span[1])
    else:
        turn.send("ask_slot", lang, first_date=span[0], last_date=span[1])


def _ask_missing(conv: Conversation, ctx: dict, turn: _Turn, lang: str | None, now: datetime) -> None:
    span = _first_last_dates(now)
    partial = ctx.get("partial") or {}
    d, s = _iso_date(partial.get("date")), partial.get("slot")
    if span is None:
        turn.send("clarify", lang)
    elif d is not None and s is None and slots.check(d, None, now) == "ok":
        turn.send("ask_slot_time", lang, date=d)
    elif s is not None and d is None:
        turn.send("ask_slot_day", lang, slot=s, first_date=span[0], last_date=span[1])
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
             d: date, s: str, now: datetime) -> None:
    """Check (d, s) at `now`; confirm it back, or the nearest valid option, with an explicit date."""
    result = slots.check(d, s, now)
    if result == "ok":
        _event(session, conv, "slot_checked", {"date": d.isoformat(), "slot": s, "result": result, "alternative": None})
        _confirm_back(session, conv, ctx, turn, lang, (d, s), "confirm_reattempt", now)
        return
    alt = slots.nearest_valid(d, s, now) if result != "bad_slot" else None
    _event(session, conv, "slot_checked", {"date": d.isoformat(), "slot": s, "result": result, "alternative": _opt(alt)})
    if alt is None:
        _handoff(session, conv, "other")
        turn.send("handoff", lang)
        return
    _confirm_back(session, conv, ctx, turn, lang, alt, templates.alt_confirm_key(result), now)


def _repropose(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
               pending: dict, now: datetime) -> None:
    booked = _booking(pending.get("payload") or {}) if pending.get("action") == "reattempt" else None
    if booked is None:
        turn.send("clarify", lang)
        return
    _propose(session, conv, ctx, turn, lang, booked[0], booked[1], now)


def _confirm_back(session: Session, conv: Conversation, ctx: dict, turn: _Turn, lang: str | None,
                  option: tuple[date, str], key: str, now: datetime) -> None:
    d, s = option
    fields: dict = {"date": d, "slot": s}
    if key == "confirm_alt_too_far":
        span = _first_last_dates(now)
        fields["last_date"] = span[1] if span else d
    msg = turn.send(key, lang, **fields)
    if msg is None or conv.state == HANDOFF:  # opted out, or the guard replaced the text
        return
    payload = {"date": d.isoformat(), "slot": s}
    ctx["pending"] = {"action": "reattempt", "payload": payload}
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
        _propose(session, conv, ctx, turn, lang, d, s, now)
        return
    payload = {"date": d.isoformat(), "slot": s}
    res = _execute(session, client, conv, shipment, "reattempt", payload)
    if res.ok:
        _resolve(conv, "reattempt", {"action": "reattempt", "op_id": res.op_id, "payload": payload}, RESOLVED, now)
        ctx["booked"] = payload
        ctx.pop("partial", None)
        turn.send("success_reattempt", lang, date=d, slot=s)
        return
    _write_not_ok(session, conv, turn, lang, res.status)


def _write_not_ok(session: Session, conv: Conversation, turn: _Turn, lang: str | None, status: str) -> None:
    """Honest reply + handoff for every non-ok result (C1.3 rule 6). Never a success template."""
    key, reason = _RESULT_REPLY.get(status, ("write_unconfirmed", "write_unconfirmed"))
    _handoff(session, conv, reason)
    turn.send(key, lang)


def _execute(session: Session, client: TmsClient, conv: Conversation, shipment: Shipment, action: str,
             payload: dict) -> outbox.WritebackResult:
    """The only TMS write path. Commits first (rule 8); a TmsError becomes a `failed` result."""
    session.commit()
    try:
        return outbox.execute(session, client, shipment, action, payload, conversation_id=conv.id)
    except TmsError as e:
        session.rollback()
        log.warning("write raised conversation=%s action=%s code=%s", conv.id, action, e.code)
        return outbox.WritebackResult("failed", None, error="tms error", landed="unknown")


# ================================================================ tick

def tick(session: Session, *, now: datetime | None = None) -> int:
    """Reminder/handoff pass (C-07). Stub: changes nothing."""
    return 0
