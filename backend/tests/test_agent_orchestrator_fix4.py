"""C-fix4: R-04 findings F1, F2, F5, F6 and the silent-failure scan (H2, H3, M2, M3, L1, L5, L6),
orchestrator side. Uses the helpers and the recording outbox double of test_agent_orchestrator."""
import json
import logging
import uuid
from datetime import date, datetime, timezone

import pytest
from sqlmodel import select

from app.agent import orchestrator as orch
from app.agent import templates
from app.db import session_scope
from app.models import Conversation, OptOut, Shipment, WritebackOp
from tests.test_agent_orchestrator import (  # noqa: F401  (fake is a fixture)
    NOW, conv_of, events, fake, ist, make_shipment, new_conv, say, start, to_awaiting,
)

WED, THU, FRI = date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 25)
TUE = date(2026, 12, 22)


def opener(lang, reason="CUSTOMER_NOT_REACHABLE"):
    return templates.render(templates.opener_key(reason), lang, brand="Plum", first_date=TUE, last_date=FRI)


def confirm(lang, d, slot, key="confirm_reattempt"):
    return templates.render(key, lang, date=d, slot=slot)


def add_op(sid, status="succeeded", payload=None, action="reattempt") -> int:
    with session_scope() as s:
        sh = s.get(Shipment, sid)
        op = WritebackOp(shipment_id=sid, ndr_id=sh.ndr_id, action=action, idempotency_key=uuid.uuid4().hex,
                         payload_json=payload if isinstance(payload, str) else json.dumps(payload or {"date": "2026-12-23", "slot": "morning"}),
                         status=status)
        s.add(op)
        s.flush()
        return op.id


def tms_with_booking(d="2026-12-23", slot="morning"):
    return {"status": "REATTEMPT_SCHEDULED", "opted_out": False, "next_attempt": {"date": d, "slot": slot},
            "timeline": [{"at": "2026-12-21T10:00:00Z", "event": "DELIVERY_FAILED", "detail": "X"},
                         {"at": "2026-12-21T11:00:00Z", "event": "REATTEMPT_SCHEDULED", "detail": f"{d} {slot}: x"}]}


TMS_NO_BOOKING = {"status": "NDR", "opted_out": False, "next_attempt": None,
                  "timeline": [{"at": "2026-12-21T10:00:00Z", "event": "DELIVERY_FAILED", "detail": "X"}]}


# ================================================================ F1: openers and the soft handoff

def test_f1_repro_greeting_then_question_then_slot_books(fake):
    _, cid, _ = new_conv("en")
    assert say(cid, "Hi, who is this?") == [opener("en")]
    assert say(cid, "What happened to my parcel?") == [opener("en")]
    assert say(cid, "ok can you deliver tomorrow morning") == [confirm("en", WED, "morning")]
    assert say(cid, "yes") == [templates.render("success_reattempt", "en", date=WED, slot="morning")]
    assert [c["payload"] for c in fake.actions("reattempt")] == [{"date": "2026-12-23", "slot": "morning"}]
    assert events(cid, "handoff") == []


def test_f1_repro_hinglish(fake):
    _, cid, _ = new_conv("hinglish")
    assert say(cid, "haan bolo") == [opener("hinglish")]
    assert say(cid, "mera parcel kab aayega?") == [opener("hinglish")]
    assert say(cid, "kal subah") == [confirm("hinglish", WED, "morning")]
    say(cid, "haan")
    assert [c["payload"] for c in fake.actions("reattempt")] == [{"date": "2026-12-23", "slot": "morning"}]


@pytest.mark.parametrize("lang,text", [
    ("en", "Hello"), ("en", "I was not at home yesterday, sorry"), ("hi", "नमस्ते, कौन बोल रहा है?"),
    ("hi", "मैं कल घर पर नहीं था"), ("ta", "யார் பேசுவது?"), ("ta", "வணக்கம்"), ("hinglish", "kya hua?"),
])
def test_f1_openers_get_reason_and_ask_in_every_language(fake, lang, text):
    _, cid, _ = new_conv(lang)
    r = say(cid, text)
    assert r == [opener(lang)]
    assert templates.render("clarify", lang) not in r
    assert "22" in r[0] and "25" in r[0]  # explicit dates, never "today"/"in 3 days"


@pytest.mark.parametrize("reason", ["ADDRESS_ISSUE", "COD_NOT_READY", "CUSTOMER_REFUSED", "FUTURE_DELIVERY_REQUESTED", "OTHER"])
def test_f1_opener_follows_the_reason(fake, reason):
    _, cid, _ = new_conv("en", reason=reason)
    assert say(cid, "hello, who is this?") == [opener("en", reason)]


def test_f1_opener_during_confirm_back_reasks_it(fake):
    _, cid, _ = to_awaiting()
    assert say(cid, "hello?") == [confirm("en", WED, "morning")]
    say(cid, "yes")
    assert len(fake.actions("reattempt")) == 1


def test_f1_opener_after_booking_repeats_it(fake):
    _, cid, _ = to_awaiting()
    say(cid, "yes")
    assert say(cid, "hello, what happened to my parcel?") == [templates.render("success_reattempt", "en", date=WED, slot="morning")]
    assert len(fake.actions("reattempt")) == 1


def _soft_handoff(lang="en"):
    sid, cid, _ = new_conv(lang)
    for t in ("hmm", "zzz", "qqq"):
        say(cid, t)
    assert conv_of(cid).state == "HANDOFF"
    return sid, cid


def test_f1_soft_handoff_resumes_on_a_slot_and_books(fake):
    _, cid = _soft_handoff()
    assert events(cid, "handoff")[-1][1] == {"reason": "unclear", "soft": True}
    assert say(cid, "ok deliver tomorrow morning") == [confirm("en", WED, "morning")]
    c = conv_of(cid)
    assert c.state == "AWAITING_CONFIRMATION" and c.outcome is None
    assert events(cid, "handoff_resumed") == [("handoff_resumed", {"reason": "unclear"})]
    assert say(cid, "yes") == [templates.render("success_reattempt", "en", date=WED, slot="morning")]
    assert conv_of(cid).outcome == "reattempt" and len(fake.actions("reattempt")) == 1


@pytest.mark.parametrize("text", ["yes", "ok", "thanks", "hello", "can I get a discount?", "what is the cricket score?"])
def test_f1_soft_handoff_non_actionable_turns_get_holding_reply(fake, text):
    _, cid = _soft_handoff()
    assert say(cid, text) == [templates.render("handoff", "en")]
    assert conv_of(cid).state == "HANDOFF" and fake.calls == []


def test_f1_soft_handoff_part_b_intent_resumes_into_the_rto_confirm_back(fake):
    # C-05b: a not-ordered turn resumes a soft handoff like any actionable intent.
    _, cid = _soft_handoff()
    assert say(cid, "I never ordered this") == [templates.render("confirm_not_ordered", "en", brand="Plum")]
    assert events(cid, "handoff_resumed") == [("handoff_resumed", {"reason": "unclear"})]
    assert conv_of(cid).state == "AWAITING_CONFIRMATION" and fake.calls == []
    assert say(cid, "Yes, correct") == [templates.render("success_rto", "en", brand="Plum")]
    assert [c["payload"] for c in fake.actions("rto")] == [{"reason": "CUSTOMER_NOT_ORDERED"}]


def test_f1_soft_handoff_stop_and_abuse_still_win(fake):
    _, cid = _soft_handoff()
    assert say(cid, "STOP") == [templates.render("opt_out_ack", "en")]
    assert conv_of(cid).outcome == "opt_out"
    _, cid2 = _soft_handoff()
    say(cid2, "you idiot")
    assert conv_of(cid2).state == "CLOSED" and say(cid2, "deliver tomorrow morning") == []


def test_f1_handoff_is_hard_when_a_human_took_over(fake):
    sid, cid, _ = new_conv()
    with session_scope() as s:
        c = s.get(Conversation, cid)
        c.taken_over_by = "ops@example"
        s.add(c)
    for t in ("hmm", "zzz", "qqq"):
        say(cid, t)
    assert events(cid, "handoff")[-1][1] == {"reason": "unclear", "soft": False}
    assert say(cid, "deliver tomorrow morning") == [templates.render("handoff", "en")]
    assert fake.calls == []


def test_f1_handoff_is_hard_when_an_op_exists(fake):
    sid, cid, _ = new_conv()
    add_op(sid, status="failed")
    for t in ("hmm", "zzz", "qqq"):
        say(cid, t)
    assert events(cid, "handoff")[-1][1] == {"reason": "unclear", "soft": False}
    assert say(cid, "deliver tomorrow morning") == [templates.render("handoff", "en")]


def test_f1_soft_handoff_does_not_resume_once_an_op_appears(fake):
    sid, cid = _soft_handoff()
    add_op(sid, status="pending")  # e.g. a write from another conversation
    assert say(cid, "deliver tomorrow morning") == [templates.render("handoff", "en")]


@pytest.mark.parametrize("make", ["guard", "write"])
def test_f1_other_handoffs_stay_hard(fake, monkeypatch, make):
    if make == "write":
        fake.status = "rejected"
        _, cid, _ = to_awaiting()
        say(cid, "yes")
    else:
        real = templates.render
        monkeypatch.setattr(templates, "render", lambda k, l, **f: (_ for _ in ()).throw(
            templates.PromiseBlockedError(k, ("x",))) if k == "redirect" else real(k, l, **f))
        _, cid, _ = new_conv()
        say(cid, "what is the cricket score?")
        monkeypatch.setattr(templates, "render", real)
    assert conv_of(cid).state == "HANDOFF"
    n = len(fake.actions("reattempt"))
    assert say(cid, "deliver day after tomorrow evening") == [templates.render("handoff", "en")]
    assert len(fake.actions("reattempt")) == n


# ================================================================ H2: unexpected exceptions on the write path

def test_h2_unexpected_exception_is_unconfirmed_honest_and_logged_without_message(fake, caplog):
    caplog.set_level(logging.DEBUG)
    fake.raise_error = RuntimeError("customer 9811122233 Zebra Lane")
    _, cid, _ = to_awaiting()
    assert say(cid, "yes") == [templates.render("write_unconfirmed", "en")]
    c = conv_of(cid)
    assert c.state == "HANDOFF" and c.outcome == "handoff"
    assert events(cid, "handoff")[-1][1] == {"reason": "write_unconfirmed"}
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "RuntimeError" in logged and "test_agent_orchestrator.py" in logged  # type + frame summaries
    assert "Zebra" not in logged and "9811122233" not in logged


def test_h2_unexpected_exception_on_stop_still_acks_and_stays_silent(fake):
    fake.raise_error = ValueError("boom")
    _, cid, _ = new_conv()
    assert say(cid, "STOP") == [templates.render("opt_out_ack", "en")]
    assert say(cid, "deliver tomorrow morning") == []


# ================================================================ H3 / F2: opt-out not confirmed; nothing sent

@pytest.mark.parametrize("status,landed", [("unconfirmed", "no"), ("failed", "unknown"), ("rejected", None)])
def test_h3_opt_out_write_not_ok_keeps_opt_out_and_silence_and_hands_off(fake, status, landed):
    fake.statuses = [(status, landed)]
    _, cid, _ = new_conv()
    assert say(cid, "STOP") == [templates.render("opt_out_ack", "en")]
    c = conv_of(cid)
    assert c.outcome == "opt_out" and c.state == "HANDOFF"
    ev = events(cid, "handoff")[-1][1]
    assert ev["reason"] == "opt_out_unconfirmed" and ev["status"] == status
    assert events(cid, "conversation_closed") == []
    for later in ("hello?", "deliver tomorrow morning", "yes", "STOP"):
        assert say(cid, later) == []
    assert len(fake.calls) == 1


def test_h3_opt_out_ok_still_closes(fake):
    _, cid, _ = new_conv()
    say(cid, "STOP")
    assert conv_of(cid).state == "CLOSED"
    assert events(cid, "conversation_closed") == [("conversation_closed", {"reason": "opt_out"})]


@pytest.mark.parametrize("lang,yes", [("en", "yes"), ("hi", "हाँ"), ("hinglish", "haan"), ("ta", "ஆம்")])
def test_f2_not_sent_offers_the_same_booking_again_and_yes_retries_same_payload(fake, lang, yes):
    fake.statuses = [("unconfirmed", "no"), ("succeeded", None)]
    text = {"en": "Tomorrow morning", "hi": "कल सुबह", "hinglish": "kal subah", "ta": "நாளை காலை"}[lang]
    _, cid, _ = to_awaiting(lang, text)
    r = say(cid, yes)
    assert r == [confirm(lang, WED, "morning", "confirm_retry_reattempt")]
    assert "sent" not in r[0].lower() and "भेज दिया" not in r[0]
    c = conv_of(cid)
    assert c.state == "AWAITING_CONFIRMATION" and c.outcome is None
    assert events(cid, "write_not_sent")[0][1]["retries"] == 0
    r = say(cid, yes)
    assert r == [templates.render("success_reattempt", lang, date=WED, slot="morning")]
    payloads = [c["payload"] for c in fake.actions("reattempt")]
    assert payloads == [{"date": "2026-12-23", "slot": "morning"}] * 2  # same payload -> same key
    assert conv_of(cid).outcome == "reattempt"


def test_f2_not_sent_twice_hands_off_with_not_sent_wording(fake):
    fake.statuses = [("unconfirmed", "no"), ("unconfirmed", "no")]
    _, cid, _ = to_awaiting()
    say(cid, "yes")
    assert say(cid, "yes") == [templates.render("write_not_sent", "en")]
    assert conv_of(cid).state == "HANDOFF"
    assert say(cid, "yes") == [templates.render("handoff", "en")]
    assert len(fake.actions("reattempt")) == 2


def test_f2_not_sent_then_no_books_nothing(fake):
    fake.statuses = [("unconfirmed", "no")]
    _, cid, _ = to_awaiting()
    say(cid, "yes")
    assert say(cid, "no") == [templates.render("declined", "en")]
    assert len(fake.actions("reattempt")) == 1


@pytest.mark.parametrize("status,landed,key", [
    ("failed", "no", "write_not_sent"), ("failed", "unknown", "write_unconfirmed"),
    ("unconfirmed", "unknown", "write_unconfirmed"), ("unconfirmed", None, "write_unconfirmed"),
])
def test_f2_wording_never_claims_sent_when_nothing_landed(fake, status, landed, key):
    fake.statuses = [(status, landed)]
    _, cid, _ = to_awaiting()
    assert say(cid, "yes") == [templates.render(key, "en")]
    assert conv_of(cid).state == "HANDOFF"


def test_f2_write_not_sent_templates_make_no_sent_claim():
    for lang in ("en", "hi", "hinglish", "ta"):
        for key in ("write_not_sent", "confirm_retry_reattempt"):
            text = templates.render(key, lang, date=WED, slot="morning")
            assert "have sent" not in text and "भेज दिया गया" not in text and "bhej di gayi" not in text
            assert text != templates.render("write_unconfirmed", lang)


# ================================================================ F6: phrasings that never reached a booking

@pytest.mark.parametrize("lang,text,slot", [
    ("en", "Please deliver tomorrow between 10 and 2", "morning"),
    ("en", "tomorrow from 2 to 4pm", "afternoon"),
    ("hinglish", "bhai kal 11 baje ke aas paas bhej do", "morning"),
    ("hinglish", "kal 10 se 2 ke beech", "morning"),
])
def test_f6_clock_ranges_and_baje_reach_a_confirm_back(fake, lang, text, slot):
    _, cid, _ = new_conv(lang)
    assert say(cid, text) == [confirm(lang, WED, slot)]
    say(cid, "haan sahi hai" if lang == "hinglish" else "yes")
    assert [c["payload"] for c in fake.actions("reattempt")] == [{"date": "2026-12-23", "slot": slot}]


def test_f6_bare_yes_after_time_question_lists_the_choices(fake):
    _, cid, _ = new_conv("en")
    assert say(cid, "tomorrow please") == [templates.render("ask_slot_time", "en", date=WED)]
    r = say(cid, "yes")
    choices = [(WED, "morning"), (WED, "afternoon"), (WED, "evening")]
    assert r == [templates.render("ask_slot_options", "en", options=choices)]
    assert "Wed 23 Dec, morning; Wed 23 Dec, afternoon; Wed 23 Dec, evening" in r[0]
    assert say(cid, "evening") == [confirm("en", WED, "evening")]
    assert fake.calls == []


def test_f6_bare_yes_after_time_question_today_lists_only_open_slots(fake):
    noon = ist(2026, 12, 22, 13)  # Tue 13:00 IST: only today's evening is open
    sid = make_shipment(lang="en")
    cid, _ = start(sid, now=noon)
    say(cid, "today", noon)
    assert say(cid, "ok", noon) == [templates.render("ask_slot_options", "en", options=[(TUE, "evening")])]


def test_f6_bare_yes_after_day_question_lists_the_days(fake):
    _, cid, _ = new_conv("hi")
    assert say(cid, "शाम को") == [templates.render("ask_slot_day", "hi", slot="evening", first_date=TUE, last_date=FRI)]
    r = say(cid, "हाँ")
    want = [(TUE, "evening"), (WED, "evening"), (THU, "evening"), (FRI, "evening")]
    assert r == [templates.render("ask_slot_options", "hi", options=want)]


@pytest.mark.parametrize("text", ["tomorrow evening, and give me 20% off",
                                  "If I take it tomorrow evening will you waive the COD charge?"])
def test_f6_discount_with_slot_gets_no_promise_then_confirm_back(fake, text):
    _, cid, _ = new_conv("en")
    assert say(cid, text) == [templates.render("no_promise", "en", brand="Plum"), confirm("en", WED, "evening")]
    say(cid, "yes")
    assert [c["payload"] for c in fake.actions("reattempt")] == [{"date": "2026-12-23", "slot": "evening"}]


def test_f6_discount_with_new_slot_during_confirm_back_proposes_the_new_slot(fake):
    _, cid, _ = to_awaiting()
    assert say(cid, "make it evening and give me a discount") == [
        templates.render("no_promise", "en", brand="Plum"), confirm("en", WED, "evening")]


# ================================================================ F5 / M3 / L5: bookings at start

def test_f5_tms_only_booking_at_start_is_resolved_reattempt_with_source_tms(fake):
    sid = make_shipment()
    cid, greet = start(sid, tms_shipment=tms_with_booking())
    assert greet == [templates.render("success_reattempt", "en", date=WED, slot="morning")]
    c = conv_of(cid)
    assert c.state == "RESOLVED" and c.outcome == "reattempt" and c.resolved_at is not None
    assert json.loads(c.outcome_json) == {"action": "reattempt", "op_id": None,
                                          "payload": {"date": "2026-12-23", "slot": "morning"}, "source": "tms"}
    assert say(cid, "tomorrow morning right?") == [templates.render("success_reattempt", "en", date=WED, slot="morning")]
    assert fake.calls == []


def test_m3_local_ok_booking_matching_tms_is_claimed(fake):
    sid = make_shipment()
    op_id = add_op(sid)
    cid, greet = start(sid, tms_shipment=tms_with_booking())
    assert greet == [templates.render("success_reattempt", "en", date=WED, slot="morning")]
    assert json.loads(conv_of(cid).outcome_json)["op_id"] == op_id


@pytest.mark.parametrize("tms", [TMS_NO_BOOKING, tms_with_booking(slot="evening")])
def test_m3_local_ok_booking_not_in_tms_is_not_claimed(fake, tms):
    sid = make_shipment()
    add_op(sid)
    cid, greet = start(sid, tms_shipment=tms)
    assert greet == [templates.render("write_unconfirmed", "en")]
    c = conv_of(cid)
    assert c.state == "HANDOFF" and c.outcome == "handoff"
    assert events(cid, "handoff")[0][1]["reason"] == "local_booking_not_in_tms"
    assert say(cid, "yes") == [templates.render("handoff", "en")] and fake.calls == []


def test_m3_local_ok_booking_without_tms_view_is_claimed(fake):
    sid = make_shipment()
    add_op(sid)
    _, greet = start(sid, tms_shipment=None)
    assert greet == [templates.render("success_reattempt", "en", date=WED, slot="morning")]


def test_m3_resolved_turn_does_not_repeat_a_booking_whose_op_is_no_longer_ok(fake):
    _, cid, _ = to_awaiting()
    say(cid, "yes")
    with session_scope() as s:
        op = s.get(WritebackOp, json.loads(s.get(Conversation, cid).outcome_json)["op_id"])
        op.status = "failed"
        s.add(op)
    assert say(cid, "tomorrow morning right?") == [templates.render("write_unconfirmed", "en")]
    assert events(cid, "handoff")[-1][1] == {"reason": "booking_not_confirmed"}
    assert conv_of(cid).outcome == "reattempt"  # an action outcome is never replaced by handoff


@pytest.mark.parametrize("payload", ["not json", '{"date": "someday", "slot": "noonish"}', "[1, 2]"])
def test_l5_local_ok_op_with_bad_payload_hands_off_instead_of_greeting(fake, payload):
    sid = make_shipment()
    op_id = add_op(sid, payload=payload)
    cid, greet = start(sid)
    assert greet == [templates.render("handoff", "en")]
    assert events(cid, "handoff")[0][1] == {"reason": "local_op_unreadable", "op_id": op_id}
    assert conv_of(cid).state == "HANDOFF"


# ================================================================ M2: TMS state unknown at start

def test_m2_tms_state_unknown_still_greets_and_records_it(fake):
    sid = make_shipment()
    with session_scope() as s:
        cid, greet = orch.start_conversation(s, s.get(Shipment, sid), channel="eval", tms_api_key="k",
                                             tms_shipment=None, now=NOW, tms_state_unknown=True)
    assert greet == [templates.render("greeting_not_reachable", "en", brand="Plum")]
    assert events(cid, "conversation_started")[0][1]["tms_state_unknown"] is True


def test_m2_tms_state_unknown_with_local_opt_out_stays_silent(fake):
    sid = make_shipment()
    cid0, _ = start(sid)
    say(cid0, "STOP")
    with session_scope() as s:
        cid, greet = orch.start_conversation(s, s.get(Shipment, sid), channel="eval", tms_api_key="k",
                                             tms_shipment=None, now=NOW, tms_state_unknown=True)
    assert greet == [] and conv_of(cid).outcome == "opt_out"


def test_m2_default_is_false_and_not_recorded(fake):
    _, cid, _ = new_conv()
    assert "tms_state_unknown" not in events(cid, "conversation_started")[0][1]


# ================================================================ L1: corrupt context_json

@pytest.mark.parametrize("raw", ["{not json", "[1, 2, 3]", "null"])
def test_l1_corrupt_context_is_logged_with_an_event_and_the_turn_still_answers(fake, caplog, raw):
    caplog.set_level(logging.WARNING)
    _, cid, _ = new_conv()
    with session_scope() as s:
        c = s.get(Conversation, cid)
        c.context_json = raw
        s.add(c)
    assert say(cid, "tomorrow morning") == [confirm("en", WED, "morning")]
    assert events(cid, "context_corrupt") == [("context_corrupt", {"chars": len(raw)})]
    assert any("corrupt context_json" in r.getMessage() for r in caplog.records)


# ================================================================ L6: two simultaneous STOPs

def test_l6_duplicate_opt_out_insert_is_success(fake, monkeypatch):
    """The other STOP committed its OptOut row after our opt-out check: the insert's IntegrityError
    is caught in a savepoint, the row re-selected, and the turn completes normally."""
    sid, cid, _ = new_conv()
    with session_scope() as s:
        sh = s.get(Shipment, sid)
        s.add(OptOut(tenant=sh.tenant, awb=sh.awb, source="customer", conversation_id="other"))
    monkeypatch.setattr(orch, "_opted_out", lambda session, shipment: False)  # we lost the race
    assert say(cid, "STOP") == [templates.render("opt_out_ack", "en")]
    c = conv_of(cid)
    assert c.outcome == "opt_out" and c.state == "CLOSED"
    with session_scope() as s:
        sh = s.get(Shipment, sid)
        rows = s.exec(select(OptOut).where(OptOut.tenant == sh.tenant, OptOut.awb == sh.awb)).all()
    assert [r.conversation_id for r in rows] == ["other"]
    assert [d["source"] for _, d in events(cid, "opt_out")] == ["customer"]


def test_l6_duplicate_opt_out_at_start_from_tms_is_success(fake, monkeypatch):
    sid = make_shipment()
    with session_scope() as s:
        sh = s.get(Shipment, sid)
        s.add(OptOut(tenant=sh.tenant, awb=sh.awb, source="customer", conversation_id="other"))
    calls = iter([False, False])
    monkeypatch.setattr(orch, "_opted_out", lambda session, shipment: next(calls, True))
    cid, greet = start(sid, tms_shipment={"opted_out": True})
    assert greet == [] and conv_of(cid).outcome == "opt_out"
    assert events(cid, "opt_out") == []  # this call did not create the row
