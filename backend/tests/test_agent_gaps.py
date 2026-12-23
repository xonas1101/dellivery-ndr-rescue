"""The gaps the final review (R-08) left open, one group per gap: excluded days, "after 7", only the
pincode wrong, an address in pieces, paying at the door, "opp" landmarks, a day in the past, and a yes
to a pincode we cannot serve. Every group checks that nothing is written without the exact read-back."""
from datetime import date, datetime, timezone

import pytest

from app.agent import slots, templates
from app.agent.nlu import ADDRESS, CONFIRM_YES, PREPAID, RESCHEDULE, UNCLEAR, landmark_has_relation, llm_eligible, understand
from app.agent.slots import parse_request
from app.db import session_scope
from app.models import Shipment
from app.safety.guard import is_stop
from tests.test_agent_orchestrator import conv_of, fake  # noqa: F401  (fixture)
from tests.test_agent_orchestrator_partb import PincodeClient, conv, say

NOW = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)  # Tue 22 Dec 2026, 10:00 IST
TUE, WED, THU, FRI = (date(2026, 12, d) for d in (22, 23, 24, 25))
R = "CUSTOMER_NOT_REACHABLE"


@pytest.fixture
def pin():
    return PincodeClient({"744101": {"pincode": "744101", "valid": True, "serviceable": False}})


def u(text, expecting=None, **kw):
    return understand(text, NOW, expecting=expecting, stop_detector=is_stop, **kw)


def r(key, lang="en", **fields):
    return templates.render(key, lang, **{"brand": "Plum", **fields})


def options(lang, *days, slot=None):
    return r("ask_slot_options", lang, options=[o for o in slots.valid_options(NOW) if o[0] in days and slot in (None, o[1])])


def writes(fake):
    return [(c["action"], c["payload"]) for c in fake.calls]


# ================================================================ 1: days the customer ruled out

@pytest.mark.parametrize("text,lang", [
    ("can't do tomorrow or Friday", "en"), ("tomorrow and Friday won't work", "en"),
    ("kal ya Friday nahi ho payega", "hinglish"), ("kal aur Friday nahi", "hinglish"),
    ("कल या शुक्रवार को नहीं हो पाएगा", "hi"), ("நாளை அல்லது வெள்ளிக்கிழமை முடியாது", "ta"),
])
def test_1_excluded_days_are_not_offered(fake, pin, text, lang):
    _, cid = conv(lang=lang, reason=R)
    assert say(cid, text, pin) == [options(lang, TUE, THU)]
    assert say(cid, {"en": "yes", "hi": "हाँ", "hinglish": "haan", "ta": "ஆம்"}[lang], pin) == [options(lang, TUE, THU)]
    assert fake.calls == [] and conv_of(cid).state == "COLLECTING"


def test_1_a_range_is_named_when_it_holds_only_open_days(fake, pin):
    _, cid = conv(reason=R)
    assert say(cid, "can't do today or tomorrow", pin) == [r("ask_slot", first_date=THU, last_date=FRI)]


def test_1_a_list_with_commas(fake, pin):
    _, cid = conv(reason=R)
    assert say(cid, "can't do today, tomorrow or Friday", pin) == [options("en", THU)]
    _, cid = conv(reason=R)
    assert say(cid, "can't do tomorrow, Friday evening is fine", pin) == [r("confirm_reattempt", date=FRI, slot="evening")]


def test_1_no_day_left_goes_to_ops(fake, pin):
    _, cid = conv(reason=R)
    assert say(cid, "can't do today, tomorrow, Thursday or Friday", pin) == [r("handoff")]
    assert fake.calls == []


@pytest.mark.parametrize("day,no,lang", [("tomorrow evening", "can't do tomorrow", "en"), ("kal shaam ko", "kal nahi ho payega", "hinglish"),
                                         ("कल शाम को", "कल नहीं हो पाएगा", "hi"), ("நாளை மாலை", "நாளை முடியாது", "ta")])
def test_1_an_open_read_back_drops_the_day_and_keeps_the_time(fake, pin, day, no, lang):
    _, cid = conv(lang=lang, reason=R)
    say(cid, day, pin)
    assert say(cid, no, pin) == [options(lang, TUE, THU, FRI, slot="evening")]
    say(cid, "yes", pin)
    assert fake.calls == []


def test_1_the_customer_may_take_an_excluded_day_after_all(fake, pin):
    _, cid = conv(reason=R)
    say(cid, "can't do tomorrow or Friday", pin)
    assert say(cid, "evening", pin) == [options("en", TUE, THU, slot="evening")]
    assert say(cid, "Friday then", pin) == [r("confirm_reattempt", date=FRI, slot="evening")]
    say(cid, "yes", pin)
    assert writes(fake) == [("reattempt", {"date": "2026-12-25", "slot": "evening"})]


def test_1_the_nearest_option_is_never_an_excluded_day(fake, pin):
    _, cid = conv(reason=R)
    say(cid, "can't do Friday", pin)
    assert say(cid, "Saturday evening", pin) == [r("confirm_alt_too_far", date=THU, slot="evening", last_date=FRI)]


def test_1_after_a_booking_it_is_a_change_for_ops(fake, pin):
    _, cid = conv(reason=R)
    say(cid, "tomorrow evening", pin)
    say(cid, "yes", pin)
    assert say(cid, "can't do tomorrow", pin) == [r("slot_change_handoff")]
    assert len(fake.calls) == 1


@pytest.mark.parametrize("text", ["why not tomorrow?", "can't you come tomorrow?", "no tomorrow"])
def test_1_a_question_or_an_answer_word_rules_nothing_out(text):
    assert u(text).excluded == ()


@pytest.mark.parametrize("first,action", [("Flat 9, Palm Court, near metro, 400013", "confirm_address"), ("I don't want it", "confirm_rto")])
def test_1_other_open_questions_are_asked_again(fake, pin, first, action):
    _, cid = conv()
    asked = say(cid, first, pin)
    assert say(cid, "can't do tomorrow", pin) == asked and fake.calls == []


# ================================================================ 2: "after <hour>"

@pytest.mark.parametrize("text", [
    "I'm home after 7 tomorrow", "tomorrow after 6 pm", "tomorrow after 5", "tomorrow after seven", "tomorrow after office",
    "I'm home tomorrow after 8", "after 18:30 tomorrow",
    "kal 7 baje ke baad", "kal saat baje ke baad", "kal office ke baad", "kal office se aane ke baad",
    "कल 7 बजे के बाद", "कल सात बजे के बाद", "कल ऑफिस के बाद",
    "நாளை 7 மணிக்கு மேல்", "நாளை 7 மணிக்குப் பிறகு", "நாளை ஏழு மணிக்கு பிறகு", "நாளை ஆபீஸ் முடிந்த பிறகு",
])
def test_2_after_an_evening_hour_is_the_evening(fake, pin, text):
    q = parse_request(text, NOW)
    assert (q.date, q.slot, q.ambiguous) == (WED, "evening", False)
    _, cid = conv(reason=R)
    assert say(cid, text, pin) == [r("confirm_reattempt", conv_of(cid).language, date=WED, slot="evening")]
    assert fake.calls == []


@pytest.mark.parametrize("text", [
    "tomorrow after 4 pm", "tomorrow after 10 am", "tomorrow after 8", "tomorrow after 9", "tomorrow after 6 am",
    "kal 4 baje ke baad", "kal 10 baje ke baad", "कल 4 बजे के बाद", "நாளை 4 மணிக்கு மேல்",
])
def test_2_more_than_one_slot_left_is_asked(fake, pin, text):
    _, cid = conv(reason=R)
    assert say(cid, text, pin) == [r("ask_slot_time", conv_of(cid).language, date=WED)]


@pytest.mark.parametrize("text,slot", [
    ("kal subah 7 baje ke baad", "morning"), ("tomorrow after 7 in the morning", "morning"), ("kal shaam 6 baje ke baad", "evening"),
    ("tomorrow evening after 4 pm", "evening"), ("after 7 days", None), ("after 5th cross", None),
    ("lane after office building", None), ("office ke baad wali gali", None),
])
def test_2_the_slot_word_decides_and_other_afters_are_no_time(text, slot):
    assert parse_request(text, NOW).slot == slot


def test_2_the_answer_to_which_time(fake, pin):
    _, cid = conv(reason=R)
    say(cid, "tomorrow", pin)
    assert say(cid, "after 7", pin) == [r("confirm_reattempt", date=WED, slot="evening")]


def test_2_a_yes_with_a_later_hour_is_read_back_again(fake, pin):
    _, cid = conv(reason=R)
    asked = say(cid, "tomorrow evening", pin)
    assert say(cid, "yes, I'll be home after 7", pin) == asked and fake.calls == []


# ================================================================ 3: only the pincode is wrong

PIN_ONLY = [
    ("Only the pincode is wrong, it should be 400013", "en"), ("the pincode is wrong, it is 400013", "en"),
    ("address is correct, only pincode is wrong. 400013", "en"), ("pincode 411001 is wrong, it should be 400013", "en"),
    ("sirf pincode galat hai, 400013 hona chahiye", "hinglish"), ("address sahi hai, sirf pincode galat hai 400013", "hinglish"),
    ("सिर्फ पिनकोड गलत है, 400013 होना चाहिए", "hi"), ("பின்கோடு மட்டும் தவறு, 400013 தான் சரி", "ta"),
]


def on_file(sid, line1):
    with session_scope() as s:
        sh = s.get(Shipment, sid)
        sh.address_line1 = line1
        s.add(sh)


@pytest.mark.parametrize("text,lang", PIN_ONLY)
def test_3_the_line_on_file_is_read_back(fake, pin, text, lang):
    sid, cid = conv(lang=lang)
    on_file(sid, "Flat 4, Rose Villa, Pune")
    want = {"line1": "Flat 4, Rose Villa", "pincode": "400013", "city": "Mumbai"}  # the old city is dropped
    assert say(cid, text, pin) == [r("confirm_address", lang, **want)]
    assert pin.calls == ["400013"] and fake.calls == []
    say(cid, "yes", pin)
    assert writes(fake) == [("address", want)]


@pytest.mark.parametrize("text,lang", PIN_ONLY)
@pytest.mark.parametrize("line1", ["", "12 MG Road 411001"])
def test_3_without_a_usable_line_we_keep_asking(fake, pin, text, lang, line1):
    sid, cid = conv(lang=lang)
    on_file(sid, line1)
    assert say(cid, text, pin) == [r("ask_address_line", lang)] and fake.calls == []


@pytest.mark.parametrize("text", [
    "400013", "pincode is 400013", "address and pincode both wrong, 400013", "not only the pincode is wrong, 400013",
    "Only the pincode is correct, everything else is wrong, 400013", "pincode is wrong, it should be 400013 not 411001",
])
def test_3_anything_less_clear_is_asked(fake, pin, text):
    _, cid = conv()
    assert say(cid, text, pin) == [r("ask_address_line")]


def test_3_the_line_and_landmark_given_in_the_chat_win(fake, pin):
    _, cid = conv()
    say(cid, "Flat 9, Palm Court, near metro, 400012", pin)
    assert say(cid, "Only the pincode is wrong, it should be 400013", pin) == [
        r("confirm_address", line1="Flat 9, Palm Court", landmark="metro", city="Mumbai", pincode="400013")]


def test_3_the_pincode_is_still_validated(fake, pin):
    _, cid = conv()
    assert say(cid, "Only the pincode is wrong, it should be 40001", pin) == [r("pincode_invalid", pincode="40001")]
    assert pin.calls == []
    assert say(cid, "744101", pin) == [r("pincode_unserviceable", pincode="744101")]
    assert say(cid, "400013", pin) == [r("confirm_address", line1="Flat 1", city="Mumbai", pincode="400013")]
    assert fake.calls == []


def test_3_the_pincode_may_come_in_the_next_message(fake, pin):
    _, cid = conv()
    assert say(cid, "Only the pincode is wrong", pin) == [r("ask_pincode")]
    assert say(cid, "400013", pin) == [r("confirm_address", line1="Flat 1", city="Mumbai", pincode="400013")]


# ================================================================ 4: an address in pieces

@pytest.mark.parametrize("turns,line1,landmark", [
    (["mera flat no 9 hai", "palm court, metro ke paas, 400013"], "flat no 9, palm court", "metro"),
    (["my flat no is 9", "Palm Court, near metro, 400013"], "flat no 9, Palm Court", "metro"),
    (["मेरा फ्लैट नंबर 9 है", "पाम कोर्ट, मेट्रो के पास, 400013"], "फ्लैट नंबर 9, पाम कोर्ट", "मेट्रो"),
    (["என் வீட்டு எண் 9", "பாம் கோர்ட், மெட்ரோ அருகில், 400013"], "வீட்டு எண் 9, பாம் கோர்ட்", "மெட்ரோ"),
    (["flat 9", "palm court", "metro ke paas", "400013"], "flat 9, palm court", "metro"),
    (["flat 9, near metro", "Silver Oak, 400013"], "flat 9, Silver Oak", "metro"),
    (["Palm Court, near metro, 400013", "flat 9"], "flat 9, Palm Court", "metro"),
    (["flat 9", "Sector 21, 400013"], "flat 9, Sector 21", None),
    (["45 MG Road", "flat 9", "400013"], "45 MG Road, flat 9", None),
])
def test_4_every_piece_is_read_back(fake, pin, turns, line1, landmark):
    _, cid = conv()
    for t in turns[:-1]:
        say(cid, t, pin)
    want = {"line1": line1, "pincode": "400013", "city": "Mumbai", **({"landmark": landmark} if landmark else {})}
    assert say(cid, turns[-1], pin) == [r("confirm_address", conv_of(cid).language, **want)]
    assert fake.calls == []
    say(cid, "yes", pin)
    assert writes(fake) == [("address", want)]


@pytest.mark.parametrize("turns,line1", [
    (["Flat 9, Palm Court", "Flat 9, Palm Court, 400013"], "Flat 9, Palm Court"),  # said again, not doubled
    (["flat 9, palm court", "no, flat 8, rose apartment, 400013"], "flat 8, rose apartment"),  # corrected
    (["12 MG Road", "45 Park Street, 400013"], "45 Park Street"),  # another house
    (["flat 9", "flat 8", "palm court, 400013"], "flat 8, palm court"),
    (["flat 9", "jaldi karo bhai", "400013"], "flat 9"),  # not an address
    (["flat 9, palm court", "galti ho gayi, 400013"], "flat 9, palm court"),
    (["Flat 3, Rose Apts, 400012", "no", "Flat 8, Lily Apts, 400013"], "Flat 8, Lily Apts"),  # after a read-back
])
def test_4_a_restatement_or_small_talk_is_not_a_piece(fake, pin, turns, line1):
    _, cid = conv()
    for t in turns:
        reply = say(cid, t, pin)
    assert reply == [r("confirm_address", conv_of(cid).language, line1=line1, pincode="400013", city="Mumbai")]


# ================================================================ 5: paying at the door

@pytest.mark.parametrize("text", [
    "Can I pay by card at the door tomorrow evening?", "I'll pay by UPI on delivery tomorrow evening",
    "At the door, can I pay by card? tomorrow evening", "bring the card machine tomorrow evening",
    "pay by card at the door tomorrow at 5 pm", "kal shaam ko darwaze pe card se payment kar sakta hoon?",
    "kal shaam delivery ke time UPI kar dunga", "कल शाम को दरवाज़े पर कार्ड से पेमेंट कर सकता हूँ?",
    "நாளை மாலை வீட்டு வாசலில் கார்டில் பணம் கட்டலாமா?",
])
def test_5_paying_at_the_door_is_a_reattempt(fake, pin, text):
    _, cid = conv(reason="COD_NOT_READY")
    lang = u(text).lang
    assert say(cid, text, pin) == [r("confirm_reattempt", lang, date=WED, slot="evening")]
    say(cid, "yes", pin)
    assert writes(fake) == [("reattempt", {"date": "2026-12-23", "slot": "evening"})]


@pytest.mark.parametrize("text", [
    "I'll pay by card now", "Can I pay online instead of cash on delivery?", "I don't have cash at the door, send UPI link",
    "UPI link bhej do", "delivery se pehle online pay kar dunga", "ऑनलाइन पेमेंट कर दूँगा", "ஆன்லைனில் பணம் செலுத்துகிறேன்",
])
def test_5_a_real_switch_is_still_a_switch(text):
    assert u(text, reason_code="COD_NOT_READY").intent == PREPAID


def test_5_a_yes_with_payment_at_the_door_does_not_confirm_the_switch(fake, pin):
    _, cid = conv(reason="COD_NOT_READY")
    asked = say(cid, "I'll pay online", pin)
    assert say(cid, "yes I'll pay by UPI at the door", pin) == asked and fake.calls == []


def test_5_without_a_day_nothing_is_assumed(fake, pin):
    x = u("Can I pay by card at the door?", reason_code="COD_NOT_READY")
    assert x.intent == UNCLEAR and not llm_eligible(x, "Can I pay by card at the door?", None)


def test_5_the_door_is_no_part_of_an_address():
    x = u("flat 9, palm court, 400013, will pay by card at the door tomorrow evening")
    assert x.intent == ADDRESS and x.address.line1 == "flat 9, palm court"
    assert (x.slot_aside.date, x.slot_aside.slot) == (WED, "evening")


# ================================================================ 6: "opp. City Bank"

@pytest.mark.parametrize("text,lang,line1,landmark", [
    ("Flat 9, Palm Court, opp. City Bank, 400013", "en", "Flat 9, Palm Court", "opp City Bank"),
    ("Flat 9, Palm Court, behind City Bank, 400013", "en", "Flat 9, Palm Court", "behind City Bank"),
    ("flat 9, palm court, city bank ke saamne, 400013", "hinglish", "flat 9, palm court", "city bank ke saamne"),
    ("फ्लैट 9, पाम कोर्ट, सिटी बैंक के सामने, 400013", "hi", "फ्लैट 9, पाम कोर्ट", "सिटी बैंक के सामने"),
    ("வீட்டு எண் 9, பாம் கோர்ட், சிட்டி பேங்க் எதிரில், 400013", "ta", "வீட்டு எண் 9, பாம் கோர்ட்", "சிட்டி பேங்க் எதிரில்"),
])
def test_6_the_landmark_is_read_back_as_given_and_written_unchanged(fake, pin, text, lang, line1, landmark):
    _, cid = conv(lang=lang)
    shown = [r("confirm_address", lang, line1=f"{line1}, {landmark}", city="Mumbai", pincode="400013")]
    assert say(cid, text, pin) == shown
    assert say(cid, "?", pin) == shown  # asked again
    say(cid, "yes", pin)
    assert writes(fake) == [("address", {"line1": line1, "landmark": landmark, "pincode": "400013", "city": "Mumbai"})]


def test_6_a_plain_landmark_keeps_near():
    assert not landmark_has_relation("City Bank") and not landmark_has_relation("Oppo store") and not landmark_has_relation(None)


# ================================================================ 7: a day in the past

@pytest.mark.parametrize("text,day", [
    ("kal aaya tha kya courier? main ghar pe tha. parso shaam ko bhejo", THU), ("jo kal aaya tha wo parso shaam ko bhejo", THU),
    ("कल आया था क्या कूरियर? मैं घर पर था। परसों शाम को भेजो", THU), ("parso aaya tha, kal shaam bhej do", WED),
    ("Nobody came on Monday, send it on Thursday evening", THU), ("I was home today, come tomorrow evening", WED),
    ("you didn't come on Friday, come tomorrow evening", WED), ("he came yesterday morning, send tomorrow evening", WED),
    ("வெள்ளிக்கிழமை யாரும் வரவில்லை, நாளை மாலை அனுப்புங்க", WED), ("இன்று வந்தீங்களா? நாளை மாலை அனுப்புங்க", WED),
    # still requests
    ("kal shaam bhejo main ghar pe tha", WED), ("main ghar pe tha kal shaam ko bhejo", WED), ("maine kal shaam bola tha", WED),
    ("I told you to come on Friday evening", FRI), ("if you came tomorrow evening it would be great", WED),
    ("send it Friday evening nobody came today", FRI), ("kal shaam ko aa gaya to theek hai", WED),
])
def test_7_only_the_requested_day_counts(text, day):
    x = u(text)
    assert x.intent == RESCHEDULE and (x.slot.date, x.slot.slot, x.slot.ambiguous) == (day, "evening", False)


@pytest.mark.parametrize("text", ["kal aaya tha kya courier?", "kal koi nahi aaya", "कल कोई नहीं आया", "nobody came on Friday",
                                  "வெள்ளிக்கிழமை யாரும் வரவில்லை"])
def test_7_a_past_day_alone_is_no_request(text):
    x = u(text)
    assert (x.slot.date, x.slot.slot, x.excluded) == (None, None, ())


def test_7_the_day_is_not_carried_to_the_new_time(fake, pin):
    _, cid = conv(reason=R)
    assert say(cid, "kal subah nahi aaya, shaam ko bhejo", pin) == [
        r("ask_slot_day", "hinglish", slot="evening", first_date=TUE, last_date=FRI)]


# ================================================================ 8: a yes to a pincode we cannot serve

@pytest.mark.parametrize("yes,lang", [("Yes, correct", "en"), ("Haan sahi hai", "hinglish"), ("हाँ, सही है", "hi"), ("ஆம், சரி", "ta")])
def test_8_the_same_answer_again_then_ops(fake, pin, yes, lang):
    _, cid = conv(lang=lang)
    say(cid, "Flat 9, Palm Court, near metro, 744101", pin)
    again = [r("pincode_unserviceable", lang, pincode="744101")]
    assert say(cid, yes, pin) == again and say(cid, yes, pin) == again
    assert say(cid, yes, pin) == [r("handoff", lang)] and fake.calls == []


def test_8_a_served_pincode_goes_on(fake, pin):
    _, cid = conv()
    say(cid, "Flat 9, Palm Court, near metro, 744101", pin)
    say(cid, "Yes, correct", pin)
    assert say(cid, "400013", pin) == [r("confirm_address", line1="Flat 9, Palm Court", landmark="metro", city="Mumbai", pincode="400013")]
    assert u("Yes, correct").intent == CONFIRM_YES
