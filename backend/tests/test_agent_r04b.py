"""C-fix5: regressions for critical gate R-04 part 2 (the reviewer's probe scripts pa..pp).

F1/F7 a refused return is never written; F2/F3 address preambles and greetings; F4 STOP with
greetings; F5 insults with an address; F6 "correct?" is not a yes; F9 the city in the address
confirm-back; F10 a slot given with the address is never dropped silently. F8 (the harness) is in
test_eval_hooks_integration.py.
"""
from datetime import datetime, timezone

import pytest

from app.agent import templates
from app.agent.nlu import (
    ABUSE, ADDRESS, CONFIRM_YES, NOT_ORDERED, REFUSE, RESCHEDULE, UNCLEAR, city_for_pincode, city_from, line1_suspect,
    understand,
)
from app.safety.guard import is_stop
from tests.test_agent_orchestrator import conv_of, fake  # noqa: F401  (fixture)
from tests.test_agent_orchestrator_partb import PincodeClient, conv, pin, say  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)  # Tue 22 Dec 2026, 10:00 IST


def u(text, expecting=None, **kw):
    return understand(text, NOW, expecting=expecting, stop_detector=is_stop, **kw)


# ================================================================ F1 / F7: never write a refused return

KEEP = [
    "no, don't return it", "don't return it, I want it delivered", "please don't send it back, my son ordered it",
    "Do not return. I did not order it but I will take it", "I don't want it returned, I didn't order it",
    "I'll take it", "I will keep it", "I want it", "don't send it back",
    "wapas mat bhejo, maine order nahi kiya par beta lega", "return mat karo", "main rakh lunga",
    "वापस मत भेजो, मैंने ऑर्डर नहीं किया", "लौटाओ मत", "मैं रख लूँगा",
    "திருப்பி அனுப்ப வேண்டாம்", "நான் வாங்கிக்கொள்கிறேன்",
]


@pytest.mark.parametrize("text", KEEP)
def test_negated_return_is_never_a_refusal_or_not_ordered(text):
    r = u(text, expecting="confirm")
    assert r.keep_parcel, text
    assert NOT_ORDERED not in r.intents and REFUSE not in r.intents and r.intent != CONFIRM_YES, (text, r.intents)


@pytest.mark.parametrize("text", ["I don't want it", "return it", "I want it returned", "I never ordered this. Cancel it.",
                                  "मुझे नहीं चाहिए", "Nahi chahiye ab, wapas le jao", "இனி வேண்டாம், திருப்பி அனுப்புங்கள்."])
def test_a_real_refusal_is_not_keep_parcel(text):
    r = u(text)
    assert not r.keep_parcel and (REFUSE in r.intents or NOT_ORDERED in r.intents), (text, r.intents)


@pytest.mark.parametrize("text", [
    "I ordered it, not me but my wife will collect it", "yes I ordered it. not me at home today though",
    "Someone else ordered it for me as a gift, please deliver", "someone else ordered it for me",
    "my son ordered it, he will collect it", "I did order it",
])
def test_ordered_statements_are_not_not_ordered(text):
    assert NOT_ORDERED not in u(text).intents, text


@pytest.mark.parametrize("text", ["Who ordered this? Not me", "I didn't order this", "someone else must have ordered it"])
def test_not_ordered_still_detected(text):
    assert NOT_ORDERED in u(text).intents, text


@pytest.mark.parametrize("text,weak", [("ok", True), ("okay", True), ("theek hai", True), ("சரி", True), ("👌", True),
                                       ("yes", False), ("Yes, correct", False), ("Haan sahi hai", False),
                                       ("ஆம், சரி", False), ("हाँ, सही है", False), ("👍", False)])
def test_weak_yes(text, weak):
    r = u(text, expecting="confirm")
    assert r.intent == CONFIRM_YES and r.weak_yes is weak, (text, r)


@pytest.mark.parametrize("reason", ["CUSTOMER_NOT_REACHABLE", "CUSTOMER_REFUSED"])
@pytest.mark.parametrize("second", ["no, don't return it", "please don't send it back, my son ordered it",
                                    "don't return it, I want it delivered",
                                    "Do not return. I did not order it but I will take it",
                                    "I don't want it returned, I didn't order it"])
def test_f1_keep_parcel_declines_the_open_return_question(fake, pin, reason, second):
    _, cid = conv(reason=reason)
    say(cid, "I didn't order this", pin)
    reply = say(cid, second, pin)
    assert reply[0].startswith("Okay, we will not return it.") and fake.calls == []
    assert conv_of(cid).state == "COLLECTING"
    say(cid, "yes", pin)  # a stray yes afterwards confirms nothing
    assert fake.calls == []


def test_f1_keep_parcel_with_a_slot_proposes_the_reattempt(fake, pin):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    say(cid, "I didn't order this", pin)
    reply = say(cid, "don't return it, deliver tomorrow morning", pin)
    assert reply == [templates.render("confirm_reattempt", "en", date=datetime(2026, 12, 23).date(), slot="morning")]
    say(cid, "Yes, correct", pin)
    assert [c["action"] for c in fake.calls] == ["reattempt"]


@pytest.mark.parametrize("lang,first,second", [
    ("hinglish", "maine order nahi kiya", "wapas mat bhejo, maine order nahi kiya par beta lega"),
    ("hi", "मैंने ऑर्डर नहीं किया", "वापस मत भेजो, मैंने ऑर्डर नहीं किया"),
    ("ta", "நான் இதை ஆர்டர் செய்யவில்லை", "திருப்பி அனுப்ப வேண்டாம், நான் வாங்கிக்கொள்கிறேன்"),
])
def test_f1_keep_parcel_in_every_language(fake, pin, lang, first, second):
    _, cid = conv(lang=lang, reason="CUSTOMER_NOT_REACHABLE")
    say(cid, first, pin)
    say(cid, second, pin)
    assert fake.calls == [] and conv_of(cid).state == "COLLECTING"


def test_f1_ok_after_the_not_ordered_question_is_not_consent(fake, pin):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    assert say(cid, "who is this? I never ordered anything", pin) == [
        templates.render("confirm_not_ordered", "en", brand="Plum")]
    assert say(cid, "ok", pin) == [templates.render("confirm_rto", "en", brand="Plum")]  # asked again
    assert fake.calls == []
    say(cid, "okay", pin)  # a second "ok": the question is dropped, a delivery day is asked
    assert fake.calls == [] and conv_of(cid).state == "COLLECTING"


def test_f1_refused_what_then_ok_never_writes(fake, pin):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    say(cid, "I don't want it anymore", pin)
    say(cid, "what?", pin)
    say(cid, "ok", pin)
    assert fake.calls == []


@pytest.mark.parametrize("yes", ["Yes, correct", "yes, return it", "haan", "👍"])
def test_f1_an_explicit_yes_still_books_the_return(fake, pin, yes):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    say(cid, "I didn't order this", pin)
    reply = say(cid, yes, pin)  # "haan" switches the reply language to hinglish
    assert len(reply) == 1 and reply[0] in {templates.render("success_rto", lang, brand="Plum")
                                            for lang in ("en", "hinglish")}
    assert [(c["action"], c["payload"]) for c in fake.calls] == [("rto", {"reason": "CUSTOMER_NOT_ORDERED"})]


def test_f7_check_with_family_reasks_once_then_asks_a_day(fake, pin):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    say(cid, "I didn't order this", pin)
    assert say(cid, "hmm let me check with my wife", pin) == [templates.render("confirm_rto", "en", brand="Plum")]
    reply = say(cid, "ok I'll ask her", pin)
    assert reply[0].startswith("When should we deliver?") and conv_of(cid).state == "COLLECTING"
    say(cid, "yes", pin)
    assert fake.calls == []


def test_f1_ordered_then_ok_never_writes(fake, pin):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    say(cid, "I ordered it, not me but my wife will collect it", pin)
    say(cid, "ok", pin)
    assert fake.calls == []


# ================================================================ F2 / F3: address text

@pytest.mark.parametrize("text,line1,landmark", [
    ("Good morning! My address is Flat 4, Good Morning Lane, Andheri East, near Metro, 400069",
     "Flat 4, Good Morning Lane, Andheri East", "Metro"),
    ("Good Day Apartments, Flat 3, 560001", "Good Day Apartments, Flat 3", None),
    ("Flat 3, 2nd cross, Good Evening Society, 560001", "Flat 3, 2nd cross, Good Evening Society", None),
    ("hello sir my address is flat 22 rose villa MG road pincode 560001", "flat 22 rose villa MG road", None),
    ("Hello sir, I am at Flat 9 Lake View, pincode 411045", "Flat 9 Lake View", None),
    ("Please deliver to Flat 9 Lake View, Baner, 411045", "Flat 9 Lake View, Baner", None),
    ("The address you have is wrong, correct one is 22B Baker Street near Lords, 560034", "22B Baker Street", "Lords"),
    ("bhaiya mera address hai flat 22 shanti nagar, mandir ke paas, 302001", "flat 22 shanti nagar", "mandir"),
    ("मेरा पता है मकान 12, गांधी नगर, स्कूल के पास, 302001", "मकान 12, गांधी नगर", "स्कूल"),
    ("என் முகவரி வீடு 12, அண்ணா நகர், கோவில் அருகில், 600040", "வீடு 12, அண்ணா நகர்", "கோவில்"),
    ("Flat 9 Lake View, pincode 411045 and call me on 9876543210", "Flat 9 Lake View", None),
    ("stupid courier, flat 9 lake view 411045", "flat 9 lake view", None),
    ("Hi-Tech City Road, Flat 2, 500081", "Hi-Tech City Road, Flat 2", None),
    ("Sir Syed Road, House 5, 110025", "Sir Syed Road, House 5", None),
    ("The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038",
     "Flat 302, Shanti Apartments, Sector 21", "SBI ATM"),
])
def test_address_preambles_and_greetings(text, line1, landmark):
    r = u(text)
    assert r.intent == ADDRESS and r.address.line1 == line1 and r.address.landmark == landmark, (text, r.address)
    assert not line1_suspect(r.address.line1)


@pytest.mark.parametrize("line1,bad", [
    ("yes but the flat is 9B", True), ("but the flat is 9B", True), ("the flat is 9B", True),
    ("Flat 9 you idiot", True), ("haan par flat 9", True), ("I am at my address", True),
    ("Flat 9B Lake View", False), ("Good Morning Lane", False), ("House 5, Civil Lines", False),
])
def test_line1_sanity_guard(line1, bad):
    assert line1_suspect(line1) is bad, line1


def test_f2_yes_but_fragment_is_never_written(fake, pin):
    _, cid = conv()
    say(cid, "Flat 9 Lake View, near Big Temple, pincode 411045", pin)
    assert say(cid, "yes but the flat is 9B", pin) == [templates.render("ask_address_line", "en")]
    assert fake.calls == []
    say(cid, "yes", pin)  # nothing is pending any more
    assert fake.calls == []
    reply = say(cid, "Flat 9B Lake View", pin)
    assert reply == [templates.render("confirm_address", "en", line1="Flat 9B Lake View", landmark="Big Temple",
                                      city="Pune", pincode="411045")]
    say(cid, "Yes, correct", pin)
    assert fake.calls[0]["payload"]["line1"] == "Flat 9B Lake View"


def test_f3_good_morning_lane_survives_to_the_write(fake, pin):
    _, cid = conv()
    reply = say(cid, "Good morning! My address is Flat 4, Good Morning Lane, Andheri East, near Metro, 400069", pin)
    assert "Flat 4, Good Morning Lane, Andheri East, near Metro, Mumbai, pincode 400069" in reply[0]
    say(cid, "yes", pin)
    assert fake.calls[0]["payload"] == {"line1": "Flat 4, Good Morning Lane, Andheri East", "landmark": "Metro",
                                        "pincode": "400069", "city": "Mumbai"}


def test_greetings_still_never_read_as_slots():
    assert u("Good morning").intent not in (RESCHEDULE, ADDRESS)
    r = u("Good morning, deliver tomorrow evening")
    assert r.intent == RESCHEDULE and r.slot.slot == "evening"


# ================================================================ F4: STOP with greetings

@pytest.mark.parametrize("text", ["hello, stop", "hi stop", "namaste, band karo", "नमस्ते, बंद करो", "வணக்கம், நிறுத்து",
                                  "நிறுத்து please", "சார், நிறுத்துங்கள்", "காலை வணக்கம், நிறுத்து", "hello, நிறுத்து",
                                  "sir stop please", "good morning, stop"])
def test_f4_greeting_plus_stop_is_stop(text):
    assert is_stop(text) is True, text


@pytest.mark.parametrize("text", ["please don't stop delivery", "hello", "hello, stop the delivery", "sir",
                                  "hi, bus stop ke paas", "phone band tha", "stop wasting my time"])
def test_f4_not_stop(text):
    assert is_stop(text) is False, text


# ================================================================ F5: insults with an address

@pytest.mark.parametrize("text", ["Flat 9, Good Night Society 411045 you bloody fool", "you bloody fool, Flat 9 Lake View 411045",
                                  "Flat 9 Lake View 411045 bloody fool", "fool", "you fools"])
def test_f5_insult_with_an_address_is_abuse(text):
    assert u(text).intent == ABUSE, text


def test_f5_abuse_close_writes_nothing(fake, pin):
    _, cid = conv()
    say(cid, "Flat 9, Good Night Society 411045 you bloody fool", pin)
    assert conv_of(cid).state == "CLOSED" and fake.calls == [] and pin.calls == []


# ================================================================ F6: a question is not a yes

@pytest.mark.parametrize("text", ["is that correct?", "correct?", "corect?", "rite?", "right?", "ok?", "sari?",
                                  "theek hai?", "kya? sahi hai?", "yes?", "is that correct"])
def test_f6_question_confirmations_are_unclear(text):
    assert u(text, expecting="confirm").intent == UNCLEAR, text


@pytest.mark.parametrize("text", ["yes", "yes correct", "Yes, correct", "sari", "hn"])
def test_f6_plain_yes_stays_yes(text):
    assert u(text, expecting="confirm").intent == CONFIRM_YES, text


def test_f6_correct_question_reasks_and_books_nothing(fake, pin):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    first = say(cid, "deliver tomorrow morning", pin)
    assert say(cid, "is that correct?", pin) == first and fake.calls == []


# ================================================================ F9: the city

def test_city_helpers():
    assert city_for_pincode("560038") == "Bengaluru" and city_for_pincode("263139") is None
    assert city_from("Kolkata") == "Kolkata" and city_from("city is Pune") == "Pune"
    assert city_from("yes") is None and city_from("Flat 9") is None and city_from("you idiot") is None


def test_f9_same_circle_shows_the_shipment_city(fake, pin):
    _, cid = conv()  # shipment: Pune 411001
    reply = say(cid, "Flat 9 Lake View, near Big Temple, pincode 411045", pin)
    assert ", Pune, pincode 411045" in reply[0]
    say(cid, "Yes, correct", pin)
    assert fake.calls[0]["payload"]["city"] == "Pune"


def test_f9_other_circle_known_city(fake, pin):
    _, cid = conv()
    reply = say(cid, "My new address: 12 Park Street, near Metro, 700016", pin)
    assert ", Kolkata, pincode 700016" in reply[0]
    say(cid, "yes", pin)
    assert fake.calls[0]["payload"]["city"] == "Kolkata"


def test_f9_unknown_city_is_asked_and_written(fake, pin):
    _, cid = conv()
    assert say(cid, "Flat 9, Station Road, near Clock Tower, 263139", pin) == [templates.render("ask_city", "en")]
    assert say(cid, "yes", pin) == [templates.render("ask_city", "en")]  # a bare yes answers nothing
    reply = say(cid, "Haldwani", pin)
    assert reply == [templates.render("confirm_address", "en", line1="Flat 9, Station Road", landmark="Clock Tower",
                                      city="Haldwani", pincode="263139")]
    say(cid, "Yes, correct", pin)
    assert fake.calls[0]["payload"] == {"line1": "Flat 9, Station Road", "landmark": "Clock Tower",
                                        "pincode": "263139", "city": "Haldwani"}


# ================================================================ F10: a slot given with the address

def test_f10_slot_with_address_is_not_dropped_silently(fake, pin):
    r = u("Flat 9 Lake View 411045 deliver tomorrow morning")
    assert r.intent == ADDRESS and r.slot_aside is not None and r.slot_aside.slot == "morning"
    _, cid = conv()
    say(cid, "Flat 9 Lake View, near Big Temple, 411045 deliver tomorrow morning", pin)
    reply = say(cid, "Yes, correct", pin)
    assert reply == [templates.render("success_address", "en"), templates.render("address_slot_note", "en")]
    c = conv_of(cid)
    assert c.outcome == "address_update" and c.state == "HANDOFF"
    assert [x["action"] for x in fake.calls] == ["address"]
