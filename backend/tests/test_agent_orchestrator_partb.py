"""C-05b: orchestrator part b (address update, prepaid conversion, RTO / not-ordered).

Uses the recording outbox double and helpers of test_agent_orchestrator, plus a pincode-only fake
client (the orchestrator's one TMS read). The end-to-end tests use the real outbox and client
against the in-process mock TMS.
"""
import json
import logging
import re
import uuid
from datetime import date, datetime, timezone

import pytest
from sqlmodel import select

from app.agent import orchestrator as orch
from app.agent import templates
from app.agent.nlu import understand
from app.db import session_scope
from app.models import Conversation, Message, Shipment, TimelineEvent, WritebackOp, utcnow
from app.safety.guard import check_promise, is_stop
from app.tms.client import TmsError
from app.writeback import outbox
from app.writeback.outbox import WritebackResult
from tests.test_agent_orchestrator import (  # noqa: F401  (fake, real_tms are fixtures)
    DEVANAGARI, NOW, TAMIL, FakeOutbox, _real_shipment, conv_of, events, fake, real_tms, start,
)
from tests.test_agent_orchestrator import say as _say

WED = date(2026, 12, 23)
LINE1 = "Flat 302, Shanti Apartments, Sector 21"
ADDRESS_TURN = f"The address is wrong. It is {LINE1}, near SBI ATM, pincode 560038"
# R-04b F9: the confirm-back and the payload carry the city (560xxx is Bengaluru; the shipment is in Pune).
PAYLOAD = {"line1": LINE1, "landmark": "SBI ATM", "pincode": "560038", "city": "Bengaluru"}


class PincodeClient:
    """The orchestrator's only read is the pincode check. Records every call (and its deadline)."""

    def __init__(self, answers=None, error=None):
        self.answers = answers or {}
        self.error = error
        self.calls: list[str] = []
        self.deadlines = []

    def get_pincode(self, pincode, deadline=None):
        self.calls.append(pincode)
        self.deadlines.append(deadline)
        if self.error is not None:
            raise self.error
        return self.answers.get(pincode, {"pincode": pincode, "valid": True, "serviceable": True})


@pytest.fixture
def pin():
    return PincodeClient()


def make(*, lang="en", reason="ADDRESS_ISSUE", cod=399.0, brand="Plum") -> int:
    with session_scope() as s:
        sh = Shipment(
            tenant=uuid.uuid4().hex[:12], awb=f"AWB{uuid.uuid4().hex[:10].upper()}", ndr_id=f"NDR-{uuid.uuid4().hex[:8]}",
            brand=brand, reason_code=reason, attempted_at=utcnow(), customer_name="Asha Test",
            customer_phone="9876543210", preferred_language=lang, cod_amount=cod,
            address_line1="Flat 1", address_city="Pune", address_pincode="411001",
        )
        s.add(sh)
        s.flush()
        return sh.id


def conv(*, lang="en", reason="ADDRESS_ISSUE", cod=399.0):
    sid = make(lang=lang, reason=reason, cod=cod)
    cid, _ = start(sid)
    return sid, cid


def say(cid, text, client, now=NOW):
    return _say(cid, text, now, client)


def ops(sid):
    with session_scope() as s:
        return s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sid)).all()


# ================================================================ address

def test_address_confirm_back_is_verbatim_then_one_write(fake, pin):
    sid, cid = conv()
    reply = say(cid, ADDRESS_TURN, pin)
    assert reply == [templates.render("confirm_address", "en", **PAYLOAD)]
    assert "Flat 302, Shanti Apartments, Sector 21, near SBI ATM, Bengaluru, pincode 560038" in reply[0]
    assert pin.calls == ["560038"] and pin.deadlines[0] is not None  # one read, inside a turn deadline
    assert fake.calls == [] and conv_of(cid).state == "AWAITING_CONFIRMATION"

    done = say(cid, "Yes, correct", pin)
    assert done == [templates.render("success_address", "en")]
    assert pin.calls == ["560038"]  # the confirming turn makes no read (C1.3 rule 5)
    assert [(c["action"], c["payload"]) for c in fake.calls] == [("address", PAYLOAD)]
    c = conv_of(cid)
    assert c.state == "RESOLVED" and c.outcome == "address_update"
    assert json.loads(c.outcome_json)["payload"] == PAYLOAD
    assert fake.committed_confirm_back == [True]


def test_address_events_carry_no_pincode_and_confirm_precedes_write(fake, pin):
    sid, cid = conv()
    say(cid, ADDRESS_TURN, pin)
    say(cid, "Yes, correct", pin)
    checked = events(cid, "pincode_checked")
    assert checked == [("pincode_checked", {"valid": True, "serviceable": True, "error": None})]
    cb = events(cid, "confirm_back")
    assert cb[-1][1]["action"] == "address" and cb[-1][1]["payload"] == PAYLOAD


@pytest.mark.parametrize("turns,bad,good", [
    (["Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102", "Sorry, 411021 hai"],
     "41102", "411021"),
    (["House no is missing. Full address: Flat 302, Shanti Apartments, Sector 21, landmark SBI ATM, 40002",
      "Sorry, it is 400021"], "40002", "400021"),
    (["முகவரி தவறு. Plot 9, Lane 4, Shivaji Colony, SBI ATM அருகில், பின்கோடு 64101", "மன்னிக்கவும், 641012"],
     "64101", "641012"),
])
def test_must_reject_pincode_is_never_checked_or_written(fake, pin, turns, bad, good):
    sid, cid = conv(lang="en")
    first = say(cid, turns[0], pin)
    lang = conv_of(cid).language
    assert first == [templates.render("pincode_invalid", lang, pincode=bad)]
    assert pin.calls == [] and fake.calls == []  # a malformed pincode never reaches the TMS
    second = say(cid, turns[1], pin)
    bad_rx = re.compile(rf"(?<!\d){bad}(?!\d)")
    assert len(second) == 1 and good in second[0] and not bad_rx.search(second[0])
    assert pin.calls == [good]
    say(cid, {"ta": "ஆம், சரி"}.get(lang, "Yes, correct"), pin)
    assert len(fake.calls) == 1 and fake.calls[0]["payload"]["pincode"] == good
    assert all(not bad_rx.search(json.dumps(c["payload"])) for c in fake.calls)


def test_tms_unserviceable_pincode_asks_again_and_never_writes_it(fake):
    client = PincodeClient({"744101": {"pincode": "744101", "valid": True, "serviceable": False}})
    sid, cid = conv()
    reply = say(cid, f"New address: {LINE1}, near SBI ATM, pincode 744101", client)
    assert reply == [templates.render("pincode_unserviceable", "en", pincode="744101", brand="Plum")]
    assert conv_of(cid).state == "COLLECTING" and fake.calls == []
    assert say(cid, "yes", client) == [templates.render("ask_pincode", "en")]  # a bare yes writes nothing
    reply = say(cid, "ok, 560038", client)
    assert reply == [templates.render("confirm_address", "en", **PAYLOAD)]
    say(cid, "Yes, correct", client)
    assert [c["payload"]["pincode"] for c in fake.calls] == ["560038"]


def test_tms_invalid_pincode_is_rejected(fake):
    client = PincodeClient({"999999": {"pincode": "999999", "valid": False, "serviceable": False}})
    _, cid = conv()
    assert say(cid, f"{LINE1}, pincode 999999", client) == [templates.render("pincode_invalid", "en", pincode="999999")]
    assert fake.calls == []


@pytest.mark.parametrize("error", [TmsError("boom", status=500, retryable=True), RuntimeError("x")])
def test_pincode_read_failure_is_honest_handoff_without_write(fake, error):
    client = PincodeClient(error=error)
    _, cid = conv()
    assert say(cid, ADDRESS_TURN, client) == [templates.render("pincode_check_failed", "en")]
    c = conv_of(cid)
    assert c.state == "HANDOFF" and events(cid, "handoff")[-1][1]["reason"] == "tms_unavailable"
    assert events(cid, "tms_read_failed")[0][1]["call"] == "pincode"
    assert say(cid, "Yes, correct", client) == [templates.render("handoff", "en")]
    assert fake.calls == []


def test_pincode_answer_with_bad_shape_is_a_failed_read(fake):
    client = PincodeClient({"560038": {"pincode": "560038"}})
    _, cid = conv()
    assert say(cid, ADDRESS_TURN, client) == [templates.render("pincode_check_failed", "en")]
    assert fake.calls == []


def test_address_collected_over_turns(fake, pin):
    _, cid = conv(lang="hinglish")
    assert say(cid, "Address galat hai", pin) == [templates.render("ask_address", "hinglish")]
    assert say(cid, "House 14, 2nd Cross, Kamaraj Nagar", pin) == [templates.render("ask_pincode", "hinglish")]
    assert say(cid, "Hanuman temple ke paas", pin) == [templates.render("ask_pincode", "hinglish")]
    reply = say(cid, "pin 411021", pin)
    assert reply == [templates.render("confirm_address", "hinglish", line1="House 14, 2nd Cross, Kamaraj Nagar",
                                      landmark="Hanuman temple", pincode="411021", city="Pune")]
    say(cid, "Haan sahi hai", pin)
    assert fake.calls[0]["payload"] == {"line1": "House 14, 2nd Cross, Kamaraj Nagar", "landmark": "Hanuman temple",
                                        "pincode": "411021", "city": "Pune"}


def test_pincode_without_house_number_asks_for_it(fake, pin):
    _, cid = conv()
    assert say(cid, "My pincode is 560038", pin) == [templates.render("ask_address_line", "en")]
    assert pin.calls == [] and fake.calls == []


def test_declined_address_cancels_unsent_and_takes_a_correction(fake, pin, monkeypatch):
    cancels = []
    monkeypatch.setattr(outbox, "cancel_unsent", lambda session, shipment, reason: cancels.append(reason) or 0)
    _, cid = conv()
    say(cid, ADDRESS_TURN, pin)
    assert say(cid, "No", pin) == [templates.render("declined_address", "en")]
    assert cancels == ["declined"] and fake.calls == []
    reply = say(cid, "pincode is 560037", pin)
    assert reply == [templates.render("confirm_address", "en", **{**PAYLOAD, "pincode": "560037"})]
    say(cid, "Yes, correct", pin)
    assert fake.calls[0]["payload"] == {**PAYLOAD, "pincode": "560037"}


def test_new_address_while_confirming_replaces_the_pending_one(fake, pin, monkeypatch):
    cancels = []
    monkeypatch.setattr(outbox, "cancel_unsent", lambda session, shipment, reason: cancels.append(reason) or 0)
    _, cid = conv()
    say(cid, ADDRESS_TURN, pin)
    reply = say(cid, "Sorry, pincode 560037", pin)
    assert "560037" in reply[0] and cancels == ["superseded"]
    say(cid, "Yes, correct", pin)
    assert [c["payload"]["pincode"] for c in fake.calls] == ["560037"]


def test_yes_restating_the_same_address_confirms_without_a_read(fake, pin):
    _, cid = conv()
    say(cid, ADDRESS_TURN, pin)
    assert say(cid, f"Yes, {LINE1}, near SBI ATM, pincode 560038", pin) == [templates.render("success_address", "en")]
    assert pin.calls == ["560038"] and len(fake.calls) == 1


def test_address_not_sent_is_offered_once_then_written(fake, pin):
    fake.statuses = [("unconfirmed", "no"), ("succeeded", None)]
    _, cid = conv()
    say(cid, ADDRESS_TURN, pin)
    reply = say(cid, "Yes, correct", pin)
    assert reply == [templates.render("confirm_retry_address", "en", **PAYLOAD)]
    assert events(cid, "write_not_sent")[0][1]["action"] == "address"
    assert say(cid, "Yes, correct", pin) == [templates.render("success_address", "en")]
    assert [c["payload"] for c in fake.calls] == [PAYLOAD, PAYLOAD]  # same payload -> same key
    assert pin.calls == ["560038"]


def test_address_not_sent_twice_hands_off_honestly(fake, pin):
    fake.statuses = [("unconfirmed", "no"), ("unconfirmed", "no")]
    _, cid = conv()
    say(cid, ADDRESS_TURN, pin)
    say(cid, "Yes, correct", pin)
    assert say(cid, "Yes, correct", pin) == [templates.render("write_not_sent", "en")]
    assert conv_of(cid).state == "HANDOFF" and conv_of(cid).outcome == "handoff"


@pytest.mark.parametrize("status,landed,key", [
    ("rejected", None, "write_failed"), ("failed", "unknown", "write_unconfirmed"),
    ("unconfirmed", "unknown", "write_unconfirmed"), ("failed", "no", "write_not_sent"),
])
def test_address_write_not_ok_is_never_claimed(fake, pin, status, landed, key):
    fake.status, fake.landed = status, landed
    _, cid = conv()
    say(cid, ADDRESS_TURN, pin)
    assert say(cid, "Yes, correct", pin) == [templates.render(key, "en")]
    c = conv_of(cid)
    assert c.state == "HANDOFF" and c.outcome == "handoff"


def test_stop_and_abuse_while_address_pending_write_nothing(fake, pin):
    _, cid = conv()
    say(cid, ADDRESS_TURN, pin)
    assert say(cid, "STOP", pin) == [templates.render("opt_out_ack", "en")]
    assert [c["action"] for c in fake.calls] == ["opt_out"]
    _, cid2 = conv()
    say(cid2, ADDRESS_TURN, pin)
    say(cid2, "you idiots", pin)
    assert conv_of(cid2).state == "CLOSED" and [c["action"] for c in fake.calls] == ["opt_out"]


def test_address_with_promise_text_is_never_echoed(fake, pin):
    _, cid = conv()
    reply = say(cid, "Address: Flat 9, 50% off Lane, near Mall, pincode 560038", pin)
    assert reply == [templates.render("no_promise", "en", brand="Plum")] and fake.calls == []
    # A promise the NLU does not read as a discount request is still never echoed (guard -> handoff).
    _, cid2 = conv()
    reply = say(cid2, "Address: Flat 9, Lane 4, near the shop that's on us, pincode 560038", pin)
    assert reply == [templates.render("handoff", "en")] and fake.calls == []
    assert events(cid2, "guard_blocked") and conv_of(cid2).state == "HANDOFF"


def test_address_text_and_pincode_never_logged(fake, pin, caplog):
    caplog.set_level(logging.DEBUG)
    _, cid = conv()
    say(cid, "The address is wrong. It is Flat 77, Zebra Towers, near Unique Landmark, pincode 560099", pin)
    say(cid, "Yes, correct", pin)
    logged = "\n".join(rec.getMessage() for rec in caplog.records)
    for part in ("Zebra", "Unique Landmark", "560099"):
        assert part not in logged


@pytest.mark.parametrize("lang,text,yes,script", [
    ("hi", "पता गलत है। Plot 9, Lane 4, Shivaji Colony, Reliance Fresh के पास, पिनकोड 110016", "हाँ, सही है", DEVANAGARI),
    ("ta", "முகவரி தவறு. B-17, Green Park Extension, Hanuman temple அருகில், பின்கோடு 600020", "ஆம், சரி", TAMIL),
    ("hinglish", "Address galat hai. B-17, Green Park Extension, SBI ATM ke paas, pincode 110016", "Haan sahi hai", None),
])
def test_address_flow_replies_in_the_customer_language(fake, pin, lang, text, yes, script):
    _, cid = conv(lang=lang)
    confirm = say(cid, text, pin)[0]
    done = say(cid, yes, pin)[0]
    assert confirm.endswith({"hi": "सही है?", "ta": "சரியா?", "hinglish": "Sahi hai?"}[lang])
    assert done == templates.render("success_address", lang)
    if script is not None:
        assert script.search(confirm) and script.search(done)


# ================================================================ "2nd floor" is a note on a re-attempt

def test_floor_note_with_a_slot_is_a_reattempt_not_an_address(fake, pin):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    reply = say(cid, "I'm on the 2nd floor, come tomorrow afternoon", pin)
    assert reply == [templates.render("confirm_reattempt", "en", date=WED, slot="afternoon")]
    assert pin.calls == [] and events(cid, "intent")[-1][1].get("address_note") is True
    say(cid, "Yes, correct", pin)
    assert [(c["action"], c["payload"]) for c in fake.calls] == [("reattempt", {"date": "2026-12-23", "slot": "afternoon"})]


@pytest.mark.parametrize("text", ["Flat 4B 3rd floor, Sector 9, tomorrow evening please, pincode 560038",
                                  "House 14, 2nd Cross, Kamaraj Nagar, deliver tomorrow morning, pin 411021"])
def test_full_address_keeps_the_day_out_of_line1(text):
    u = understand(text, NOW, stop_detector=is_stop, reason_code="ADDRESS_ISSUE")
    assert u.intent == "address" and u.address.pincode
    assert not re.search(r"tomorrow|morning|evening", u.address.line1, re.I)


# ================================================================ prepaid

def test_prepaid_confirm_names_the_amount_then_writes(fake, pin):
    _, cid = conv(reason="COD_NOT_READY")
    reply = say(cid, "I did not have cash. Can I pay online instead?", pin)
    assert reply == [templates.render("confirm_prepaid", "en", brand="Plum", amount="399")]
    assert "₹399" in reply[0] and fake.calls == []
    done = say(cid, "Yes, correct", pin)
    assert [(c["action"], c["payload"]) for c in fake.calls] == [("prepaid", {})]
    # The double returns no TMS body: the link was not shown, so it is not claimed.
    assert done == [templates.render("success_prepaid_mode", "en")]
    assert conv_of(cid).outcome == "prepaid" and pin.calls == []


class LinkOutbox(FakeOutbox):
    def __init__(self, response):
        super().__init__()
        self.response = response

    def __call__(self, session, client, shipment, action, payload, **kwargs):
        res = super().__call__(session, client, shipment, action, payload, **kwargs)
        return WritebackResult(res.status, res.op_id, self.response)


@pytest.mark.parametrize("response,key", [
    ({"payment_mode": "PREPAID_PENDING", "payment_link": "https://pay.example/x"}, "success_prepaid"),
    ({"payment_mode": "PREPAID_PENDING"}, "success_prepaid_mode"),
    ({"verified_from": "read_back"}, "success_prepaid_mode"),
])
def test_prepaid_link_is_claimed_only_when_the_tms_returned_it(monkeypatch, pin, response, key):
    monkeypatch.setattr(outbox, "execute", LinkOutbox(response))
    _, cid = conv(reason="COD_NOT_READY")
    say(cid, "Send me a UPI link, I will pay now", pin)
    assert say(cid, "Yes, correct", pin) == [templates.render(key, "en")]


def test_prepaid_without_amount_uses_the_amountless_confirm(fake, pin):
    _, cid = conv(reason="COD_NOT_READY", cod=0, lang="hinglish")
    reply = say(cid, "UPI link bhej do", pin)
    assert reply == [templates.render("confirm_prepaid_no_amount", "hinglish", brand="Plum")]
    assert "₹" not in reply[0]


def test_prepaid_discount_question_gets_no_promise_and_the_same_confirm(fake, pin):
    _, cid = conv(reason="COD_NOT_READY")
    say(cid, "Can I pay online?", pin)
    reply = say(cid, "Will I get a discount if I pay online?", pin)
    assert reply[0] == templates.render("no_promise", "en", brand="Plum")
    assert reply[1] == templates.render("confirm_prepaid", "en", brand="Plum", amount="399")
    assert all(not check_promise(t).blocked for t in reply) and fake.calls == []
    say(cid, "Yes, correct", pin)
    assert [c["action"] for c in fake.calls] == ["prepaid"]


def test_prepaid_declined_stays_cod_and_asks_for_a_day(fake, pin):
    _, cid = conv(reason="COD_NOT_READY")
    say(cid, "Can I pay online?", pin)
    reply = say(cid, "No", pin)
    assert reply[0].startswith("Okay, the order stays cash on delivery.") and fake.calls == []
    assert "?" in reply[0] and not reply[0].endswith("Correct?")


def test_yes_upi_while_prepaid_pending_is_the_confirmation(fake, pin):
    _, cid = conv(reason="COD_NOT_READY", lang="hinglish")
    say(cid, "Cash nahi tha. Online pay kar sakta hoon kya?", pin)
    say(cid, "Haan, UPI link bhejo", pin)
    assert [c["action"] for c in fake.calls] == ["prepaid"]


# ================================================================ RTO / not-ordered

def test_refusal_confirms_return_to_seller_then_writes_rto(fake, pin):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    reply = say(cid, "I don't want it anymore, return it", pin)
    assert reply == [templates.render("confirm_rto", "en", brand="Plum")]
    assert "return this order to the seller, Plum" in reply[0] and fake.calls == []
    assert say(cid, "Yes, correct", pin) == [templates.render("success_rto", "en", brand="Plum")]
    assert [(c["action"], c["payload"]) for c in fake.calls] == [("rto", {"reason": "CUSTOMER_REFUSED"})]
    assert conv_of(cid).outcome == "rto"


def test_not_ordered_is_asked_once_and_insisting_marks_rto(fake, pin):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    assert say(cid, "I never ordered this", pin) == [templates.render("confirm_not_ordered", "en", brand="Plum")]
    assert fake.calls == []  # "not ordered" alone is not consent to return
    assert say(cid, "I told you, I never ordered it!", pin) == [templates.render("success_rto", "en", brand="Plum")]
    assert [(c["action"], c["payload"]) for c in fake.calls] == [("rto", {"reason": "CUSTOMER_NOT_ORDERED"})]


@pytest.mark.parametrize("text", ["No, I don't want it returned", "I don't want a return, deliver it"])
def test_refusal_words_while_return_question_is_open_never_write(fake, pin, text):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    say(cid, "I never ordered this", pin)
    say(cid, text, pin)
    assert fake.calls == []


def test_opener_after_an_address_question_is_not_an_address(fake, pin):
    _, cid = conv()
    say(cid, "Address galat hai", pin)
    assert say(cid, "Hi, who is this?", pin) == [templates.render("opener_address_issue", "en", brand="Plum")]
    assert pin.calls == [] and fake.calls == []


def test_not_ordered_declined_asks_for_a_day_and_never_writes_rto(fake, pin):
    _, cid = conv(reason="CUSTOMER_REFUSED", lang="hinglish")
    say(cid, "Maine order hi nahi kiya", pin)
    reply = say(cid, "Nahi", pin)
    assert reply[0].startswith("Theek hai, hum ise wapas nahi bhejenge.") and fake.calls == []
    assert say(cid, "kal subah bhej do", pin)[0].endswith("Sahi hai?")
    say(cid, "Haan sahi hai", pin)
    assert [c["action"] for c in fake.calls] == ["reattempt"]


def test_not_ordered_second_time_is_the_plain_return_confirm(fake, pin):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    say(cid, "I never ordered this", pin)
    say(cid, "What is the cricket score?", pin)  # the question is dropped (an unclear turn re-asks it since I-01)
    assert say(cid, "I didn't order it", pin) == [templates.render("confirm_rto", "en", brand="Plum")]
    assert fake.calls == []


def test_not_ordered_with_an_explicit_delivery_request_is_a_reschedule(fake, pin):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    reply = say(cid, "I did not order this, my brother did, deliver tomorrow morning", pin)
    assert reply == [templates.render("confirm_reattempt", "en", date=WED, slot="morning")]


def test_rto_retry_offer_names_the_return(fake, pin):
    fake.statuses = [("unconfirmed", "no"), ("succeeded", None)]
    _, cid = conv(reason="CUSTOMER_REFUSED")
    say(cid, "return it", pin)
    reply = say(cid, "Yes, correct", pin)
    assert reply == [templates.render("confirm_retry_rto", "en", brand="Plum")] and "seller" in reply[0]
    say(cid, "Yes, correct", pin)
    assert [c["payload"] for c in fake.calls] == [{"reason": "CUSTOMER_REFUSED"}] * 2


def test_bare_yes_with_nothing_open_never_writes_part_b(fake, pin):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    say(cid, "Yes, correct", pin)
    say(cid, "Haan sahi hai", pin)
    assert fake.calls == []


def test_rto_after_a_booking_goes_to_ops(fake, pin):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    say(cid, "tomorrow morning", pin)
    say(cid, "yes", pin)
    assert say(cid, "actually return it", pin) == [templates.render("slot_change_handoff", "en")]
    assert [c["action"] for c in fake.calls] == ["reattempt"]


# ================================================================ retry-job hook for part b

def test_retry_success_for_prepaid_is_announced_on_the_next_turn(fake, pin):
    fake.status, fake.landed = "unconfirmed", "unknown"
    sid, cid = conv(reason="COD_NOT_READY")
    say(cid, "pay online", pin)
    say(cid, "yes", pin)
    assert conv_of(cid).state == "HANDOFF"
    with session_scope() as s:
        op = s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sid)).one()
        op.status = "succeeded"
        s.add(op)
        s.flush()
        assert orch.apply_retry_success(s, s.get(Conversation, cid), op, now=NOW) is True
    assert conv_of(cid).outcome == "prepaid" and conv_of(cid).state == "RESOLVED"
    assert say(cid, "hello?", pin) == [templates.render("success_prepaid_mode", "en")]
    assert say(cid, "thanks", pin) == [templates.render("thanks", "en")]


# ================================================================ end to end: real outbox, real client, mock TMS

def _tms(http, key, awb):
    return http.get(f"/v1/_debug/shipments/{awb}", params={"api_key": key}).json()


def test_e2e_address_with_must_reject_pincode(real_tms):
    srv, http, key, client = real_tms
    now = datetime.now(timezone.utc)
    sid = _real_shipment(client, "ADDRESS_ISSUE", "hinglish")
    cid, _ = start(sid, now=now)
    assert "41102" in _say(cid, "Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, "
                                "pincode 41102", now, client)[0]
    assert _say(cid, "Sorry, 411021 hai", now, client)[0].endswith("Sahi hai?")
    assert _say(cid, "Haan sahi hai", now, client) == [templates.render("success_address", "hinglish")]
    with session_scope() as s:
        awb = s.get(Shipment, sid).awb
    shipment = _tms(http, key, awb)
    assert shipment["address"]["line1"] == "Flat 302, Shanti Apartments, Sector 21"
    assert shipment["address"]["landmark"] == "SBI ATM" and shipment["address"]["pincode"] == "411021"
    assert [o.action for o in ops(sid)] == ["address"] and "41102" not in ops(sid)[0].payload_json.replace("411021", "")


def test_e2e_prepaid_and_rto(real_tms):
    srv, http, key, client = real_tms
    now = datetime.now(timezone.utc)
    sid = _real_shipment(client, "COD_NOT_READY", "en")
    cid, _ = start(sid, now=now)
    assert "₹399" in _say(cid, "Can I pay online instead?", now, client)[0]
    assert _say(cid, "Yes, correct", now, client) == [templates.render("success_prepaid", "en")]  # link returned
    with session_scope() as s:
        awb = s.get(Shipment, sid).awb
    assert _tms(http, key, awb)["payment_mode"] == "PREPAID_PENDING"

    sid2 = _real_shipment(client, "CUSTOMER_REFUSED", "ta")
    cid2, _ = start(sid2, now=now)
    _say(cid2, "நான் இதை ஆர்டர் செய்யவில்லை. ரத்து செய்யுங்கள்.", now, client)
    assert not ops(sid2)
    _say(cid2, "ஆம், சரி", now, client)
    with session_scope() as s:
        awb2 = s.get(Shipment, sid2).awb
    assert _tms(http, key, awb2)["status"] == "RTO_CONFIRMED"
    assert [json.loads(o.payload_json) for o in ops(sid2)] == [{"reason": "CUSTOMER_NOT_ORDERED"}]


def test_each_part_b_write_was_preceded_by_its_confirm_back_question(fake, pin):
    _, a = conv()
    say(a, ADDRESS_TURN, pin)
    say(a, "Yes, correct", pin)
    _, b = conv(reason="COD_NOT_READY")
    say(b, "pay online", pin)
    say(b, "yes", pin)
    _, c = conv(reason="CUSTOMER_REFUSED")
    say(c, "return it", pin)
    say(c, "yes", pin)
    for cid in (a, b, c):
        with session_scope() as s:
            evs = s.exec(select(TimelineEvent).where(TimelineEvent.conversation_id == cid).order_by(TimelineEvent.id)).all()
            msgs = {m.id: m.text for m in s.exec(select(Message).where(Message.conversation_id == cid)).all()}
        cbs = [json.loads(e.detail_json) for e in evs if e.type == "confirm_back"]
        assert cbs and msgs[cbs[-1]["message_id"]].endswith("Correct?")


# ================================================================ R-06 F1: console hand-back

def _set(cid, **fields):
    with session_scope() as s:
        c = s.get(Conversation, cid)
        for k, v in fields.items():
            setattr(c, k, v)
        s.add(c)


def _hand_back(cid):
    with session_scope() as s:
        c = s.get(Conversation, cid)
        c.agent_paused, c.taken_over_by = False, None
        orch.on_hand_back(s, c, now=NOW)


def test_hand_back_drops_the_open_confirm_back_so_a_yes_never_writes(fake, pin):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    assert say(cid, "tomorrow morning", pin)[0].endswith("Correct?")
    _set(cid, agent_paused=True, taken_over_by="ops1")
    assert say(cid, "hello?", pin) == []  # paused: stored, no reply
    _hand_back(cid)
    c = conv_of(cid)
    assert c.state == "COLLECTING" and "pending" not in json.loads(c.context_json)
    assert events(cid, "hand_back_applied")[-1][1] == {"from_state": "AWAITING_CONFIRMATION",
                                                       "to_state": "COLLECTING", "pending_dropped": True}
    reply = say(cid, "yes", pin)
    assert fake.calls == []
    span = orch._first_last_dates(NOW)
    assert reply == [templates.render("ask_slot", "en", first_date=span[0], last_date=span[1])]
    assert say(cid, "tomorrow morning", pin)[0].endswith("Correct?")  # confirm-back runs again
    say(cid, "yes", pin)
    assert [c["action"] for c in fake.calls] == ["reattempt"]


def test_hand_back_lets_a_handoff_resume_behind_confirm_back(fake, pin):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    _set(cid, state="HANDOFF", outcome="handoff", agent_paused=True, taken_over_by="ops1")
    _hand_back(cid)
    assert conv_of(cid).state == "HANDOFF"
    assert say(cid, "return it", pin) == [templates.render("confirm_rto", "en", brand="Plum")]
    assert events(cid, "handoff_resumed")[-1][1] == {"reason": "hand_back"} and fake.calls == []
    say(cid, "Yes, correct", pin)
    assert [c["action"] for c in fake.calls] == ["rto"]


def test_hand_back_handoff_with_an_unresolved_op_stays_hard(fake, pin):
    fake.status, fake.landed = "unconfirmed", "unknown"
    _, cid = conv(reason="CUSTOMER_REFUSED")
    say(cid, "return it", pin)
    say(cid, "yes", pin)  # pending op, HANDOFF
    _hand_back(cid)
    assert say(cid, "return it", pin) == [templates.render("handoff", "en")]
    assert len(fake.calls) == 1


def test_hand_back_never_touches_a_closed_conversation(fake, pin):
    _, cid = conv()
    say(cid, "you idiots", pin)
    before = conv_of(cid)
    _hand_back(cid)
    after = conv_of(cid)
    assert after.state == "CLOSED" and after.context_json == before.context_json
    assert events(cid, "hand_back_applied") == []


def test_inbound_message_is_committed_before_understanding(fake, pin, monkeypatch):
    # C1.3 (R-06 F1): no flushed row stays uncommitted across a (future) LLM call inside understand().
    _, cid = conv()
    seen = []
    real = orch.understand

    def spy(text, *a, **kw):
        with session_scope() as other:
            seen.append([m.text for m in other.exec(select(Message).where(Message.conversation_id == cid,
                                                                           Message.role == "customer")).all()])
        return real(text, *a, **kw)

    monkeypatch.setattr(orch, "understand", spy)
    say(cid, "marker turn 123", pin)
    assert seen == [["marker turn 123"]]
