"""C-fix6: regressions for the R-04 part 2 re-check (reviewer probes q1..q8).

N1 "No. 12" / "Yes Bank Building" / "Ji Nagar" address lines, and the address-line re-ask cap;
N2 the city from the address line, city answers, a bare yes to "Which city?"; N3 a leading yes plus a
refusal is the yes to the return question, and identical re-asks are capped; N4 a yes plus a question
about the visit books and answers honestly; N5 address polish ("Kolkata, Kolkata", "I am at home",
"Please Society"). Also two STOP spellings (q7).
"""
from datetime import date, datetime, timezone

import pytest

from app.agent import templates
from app.agent.lang import detect_language
from app.agent.nlu import (
    ADDRESS, CONFIRM_YES, REFUSE, city_from, drop_city_tail, line1_suspect, place_from_line1, same_city, understand,
)
from app.safety.guard import is_stop
from tests.test_agent_orchestrator import conv_of, events, fake  # noqa: F401  (fixture)
from tests.test_agent_orchestrator_partb import PincodeClient, conv, pin, say  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)  # Tue 22 Dec 2026, 10:00 IST
TOMORROW = date(2026, 12, 23)


def u(text, expecting=None, **kw):
    return understand(text, NOW, expecting=expecting, stop_detector=is_stop, **kw)


def handoff_reasons(cid):
    return [d.get("reason") for _, d in events(cid, "handoff")]


# ================================================================ N1: "No. 12", "Yes Bank Building", "Ji Nagar"

@pytest.mark.parametrize("line1", [
    "No 12, 3rd Cross, Indiranagar", "No 12 MG Road", "No. 5, Anna Salai", "No 5, அண்ணா சாலை",
    "Yes Bank Building, 2nd floor, Andheri", "Ok Plaza, Shop 3", "Ji Nagar, House 3", "Okay Towers, Flat 2",
    "Hello Towers, Flat 9", "Thank You Nagar, House 5",
])
def test_n1_names_and_house_numbers_are_not_suspect(line1):
    assert line1_suspect(line1) is False, line1


@pytest.mark.parametrize("line1", ["No, flat 9", "yes but flat 9", "ok flat 9", "Yes Flat 9", "no the flat is 9B",
                                   "haan par flat 9", "yes bank building"])  # lower-case "yes bank": a yes
def test_n1_yes_no_starts_stay_suspect(line1):
    assert line1_suspect(line1) is True, line1


@pytest.mark.parametrize("text,line1,city", [
    ("No. 12, 3rd Cross, Indiranagar, 560038", "No 12, 3rd Cross, Indiranagar", "Bengaluru"),
    ("No 12 MG Road 560001", "No 12 MG Road", "Bengaluru"),
    ("Yes Bank Building, 2nd floor, Andheri 400053", "Yes Bank Building, 2nd floor, Andheri", "Mumbai"),
    ("Ok Plaza, Shop 3, 411001", "Ok Plaza, Shop 3", "Pune"),
    ("Ji Nagar, House 3, 302001", "Ji Nagar, House 3", "Jaipur"),
])
def test_n1_confirm_back_and_write(fake, pin, text, line1, city):
    _, cid = conv()
    reply = say(cid, text, pin)
    assert reply == [templates.render("confirm_address", "en", line1=line1, city=city, pincode=text[-6:])], reply
    say(cid, "yes", pin)
    assert fake.calls[0]["payload"]["line1"] == line1


def test_n1_tamil_preamble_with_no(fake, pin):
    _, cid = conv(lang="ta")
    reply = say(cid, "முகவரி: No. 5, அண்ணா சாலை, 600002", pin)
    assert reply == [templates.render("confirm_address", "ta", line1="No 5, அண்ணா சாலை", city="Chennai",
                                      pincode="600002")]
    say(cid, "ஆமாம்", pin)
    assert fake.calls[0]["payload"]["line1"] == "No 5, அண்ணா சாலை"


def test_n1_ji_nagar_keeps_the_language():
    assert detect_language("Ji Nagar, House 3, 302001", "en") == "en"
    assert detect_language("haan ji, kal bhej do", "en") == "hinglish"


def test_n1_ji_nagar_reply_stays_english(fake, pin):
    _, cid = conv()
    reply = say(cid, "Ji Nagar, House 3, 302001", pin)
    assert reply[0].startswith("We will deliver to this address: Ji Nagar, House 3")


def test_n1_address_line_refusals_are_capped(fake, pin):
    _, cid = conv()
    assert say(cid, "yes but the flat is 9B, 411045", pin) == [templates.render("ask_address_line", "en")]
    assert say(cid, "the flat is 9B", pin) == [templates.render("handoff", "en")]
    assert conv_of(cid).state == "HANDOFF" and "address_unclear" in handoff_reasons(cid)
    assert fake.calls == []


def test_n1_yes_but_correction_counts_toward_the_cap(fake, pin):
    _, cid = conv()
    say(cid, "Flat 9 Lake View, near Big Temple, pincode 411045", pin)
    assert say(cid, "yes but the flat is 9B", pin) == [templates.render("ask_address_line", "en")]
    assert say(cid, "haan par flat 9B hai", pin) == [templates.render("handoff", "hinglish")]
    assert "address_unclear" in handoff_reasons(cid) and fake.calls == []


# ================================================================ N2: the city

@pytest.mark.parametrize("line1,city", [
    ("Flat 3, Sector 62, Noida", "Noida"), ("12 Station Road, Howrah", "Howrah"),
    ("House 4, Kavi Nagar, Ghaziabad", "Ghaziabad"), ("Flat 1, Rose Villa, Kalyan", "Kalyan"),
    ("House 9, Village Rampur, Tehsil Sadar", None), ("Flat 3, Sector 62", None), ("Flat 9, Station Road", None),
    ("Flat 5, Hiranandani Estate, Thane West", None), ("Noida", None),
])
def test_n2_place_from_line1(line1, city):
    assert place_from_line1(line1) == city


@pytest.mark.parametrize("text,city", [
    ("Noida", "Noida"), ("it's in Noida, UP", "Noida"), ("Noida mein hai", "Noida"), ("it is in Howrah, West Bengal", "Howrah"),
    ("city is Pune", "Pune"), ("haan", None), ("yes", None), ("haan sahi hai", None),
])
def test_n2_city_answers(text, city):
    assert city_from(text) == city


@pytest.mark.parametrize("text,line1,city", [
    ("Flat 3, Sector 62, Noida 201301", "Flat 3, Sector 62", "Noida"),
    ("12 Station Road, Howrah 711101", "12 Station Road", "Howrah"),
    ("House 4, Kavi Nagar, Ghaziabad 201002", "House 4, Kavi Nagar", "Ghaziabad"),
    ("Flat 1, Rose Villa, Kalyan 421301", "Flat 1, Rose Villa", "Kalyan"),
])
def test_n2_city_taken_from_the_line_before_asking(fake, pin, text, line1, city):
    _, cid = conv()
    reply = say(cid, text, pin)
    assert reply == [templates.render("confirm_address", "en", line1=line1, city=city, pincode=text[-6:])]
    say(cid, "yes", pin)
    assert fake.calls[0]["payload"] == {"line1": line1, "pincode": text[-6:], "city": city}


def test_n2_it_is_in_city_state_answer(fake, pin):
    _, cid = conv()
    assert say(cid, "Flat 3, Sector 62, 201301", pin) == [templates.render("ask_city", "en")]
    reply = say(cid, "it's in Noida, UP", pin)
    assert reply == [templates.render("confirm_address", "en", line1="Flat 3, Sector 62", city="Noida", pincode="201301")]
    say(cid, "yes", pin)
    assert fake.calls[0]["payload"]["city"] == "Noida"


@pytest.mark.parametrize("lang,yes", [("en", "yes"), ("hinglish", "haan")])
def test_n2_bare_yes_to_which_city_hands_off_after_three(fake, pin, lang, yes):
    _, cid = conv(lang=lang)
    assert say(cid, "Flat 3, Sector 62, 201301", pin) == [templates.render("ask_city", lang)]
    assert say(cid, yes, pin) == [templates.render("ask_city", lang)]
    assert say(cid, yes, pin) == [templates.render("ask_city", lang)]
    assert say(cid, yes, pin) == [templates.render("handoff", lang)]
    assert conv_of(cid).state == "HANDOFF" and "unclear" in handoff_reasons(cid) and fake.calls == []


def test_n2_bare_yes_to_the_address_question_hands_off_after_three(fake, pin):
    _, cid = conv()
    say(cid, "Flat 9 Lake View", pin)  # no pincode: asked for it
    say(cid, "yes", pin)
    say(cid, "yes", pin)
    assert say(cid, "yes", pin) == [templates.render("handoff", "en")]
    assert fake.calls == []


# ================================================================ N3: yes + refusal to the return question

YES_REFUSALS = [
    ("CUSTOMER_REFUSED", "en", "I don't want it anymore", "Yes. Do not deliver it."),
    ("CUSTOMER_REFUSED", "en", "I don't need this, cancel it", "yes, cancel it"),
    ("CUSTOMER_REFUSED", "en", "I don't want it anymore", "no need to deliver, yes return"),
    ("CUSTOMER_REFUSED", "en", "I don't want it anymore", "sure, no problem"),
    ("CUSTOMER_NOT_REACHABLE", "en", "I didn't order this", "yes, don't deliver it"),
    ("CUSTOMER_NOT_REACHABLE", "hinglish", "maine order nahi kiya", "haan wapas kar do, mujhe nahi chahiye"),
    ("CUSTOMER_REFUSED", "hi", "मुझे नहीं चाहिए", "हाँ, वापस कर दो"),
    ("CUSTOMER_REFUSED", "ta", "எனக்கு வேண்டாம்", "ஆம், டெலிவரி செய்ய வேண்டாம்"),
]


@pytest.mark.parametrize("reason,lang,first,second", YES_REFUSALS)
def test_n3_yes_plus_refusal_books_the_return(fake, pin, reason, lang, first, second):
    _, cid = conv(lang=lang, reason=reason)
    say(cid, first, pin)
    say(cid, second, pin)
    assert [c["action"] for c in fake.calls] == ["rto"] and conv_of(cid).state == "RESOLVED"


@pytest.mark.parametrize("second", ["don't return it, deliver it", "yes, don't cancel it", "Yes, don't cancel, I want it",
                                    "ok, cancel it", "haan, cancel mat karo", "ok"])
def test_n3_keep_or_weak_never_books_the_return(fake, pin, second):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    say(cid, "I don't want it anymore", pin)
    say(cid, second, pin)
    assert fake.calls == [], second


@pytest.mark.parametrize("text", ["yes, don't cancel it", "Yes, don't cancel, deliver it", "haan, cancel mat karo",
                                  "हाँ, कैंसल मत करो", "ஆம், ரத்து செய்ய வேண்டாம்"])
def test_n3_dont_cancel_keeps_the_parcel(text):
    r = u(text, expecting="confirm")
    assert r.keep_parcel and REFUSE not in r.intents, (text, r.intents)


def test_n3_strong_leading_yes_flag():
    assert u("yes, cancel it").strong_leading_yes and u("haan wapas kar do").strong_leading_yes
    assert not u("ok, cancel it").strong_leading_yes and not u("cancel it").strong_leading_yes


def test_n3_return_already_done_repeats_the_outcome(fake, pin):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    say(cid, "I don't want it anymore", pin)
    say(cid, "Yes. Do not deliver it.", pin)
    assert say(cid, "Yes, do not deliver it, return it.", pin) == [templates.render("success_rto", "en", brand="Plum")]
    assert [c["action"] for c in fake.calls] == ["rto"] and conv_of(cid).state == "RESOLVED"


def test_n3_identical_reasks_are_capped(fake, pin):
    """The same confirm-back asked again and again (here: the customer repeating the same slot) goes
    to ops on the third re-ask: no loop is possible."""
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    first = say(cid, "deliver tomorrow morning", pin)
    assert say(cid, "tomorrow morning", pin) == first
    assert say(cid, "tomorrow morning please", pin) == first
    assert say(cid, "tomorrow morning", pin) == [templates.render("handoff", "en")]
    assert conv_of(cid).state == "HANDOFF" and fake.calls == []


def test_n3_two_reasks_then_yes_still_books(fake, pin):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    first = say(cid, "deliver tomorrow morning", pin)
    assert say(cid, "tomorrow morning", pin) == first
    assert say(cid, "is that correct?", pin) == first
    say(cid, "Yes, correct", pin)
    assert [c["action"] for c in fake.calls] == ["reattempt"]


# ================================================================ N4: yes + a question about the visit

@pytest.mark.parametrize("lang,text", [
    ("en", "Yes correct, what time will he come?"), ("hinglish", "haan sahi hai, kitne baje aayega?"),
    ("en", "yes. will you call before coming?"), ("ta", "ஆம், சரி. எத்தனை மணிக்கு வருவீர்கள்?"),
    ("hi", "हाँ सही है, कितने बजे आएंगे?"),
])
def test_n4_yes_plus_question_books_and_answers(fake, pin, lang, text):
    _, cid = conv(lang=lang, reason="CUSTOMER_NOT_REACHABLE")
    say(cid, "kal subah" if lang != "en" else "deliver tomorrow morning", pin)
    reply = say(cid, text, pin)
    assert reply == [templates.render("success_reattempt", lang, date=TOMORROW, slot="morning"),
                     templates.render("visit_time_info", lang, date=TOMORROW, slot="morning")], reply
    assert [c["action"] for c in fake.calls] == ["reattempt"]


@pytest.mark.parametrize("text", ["हाँ सही है?", "ok?", "ok, what time?", "yes, no?", "Yes, but can you not come?",
                                  "yes, can you come in the evening instead?", "Yes, can I pay online?",
                                  "yes, who won the match?"])
def test_n4_not_a_yes_plus_visit_question(text):
    r = u(text, expecting="confirm", pending=(TOMORROW, "morning"))
    assert not r.followup_question, (text, r)


def test_n4_followup_only_for_a_reattempt_confirm_back():
    assert u("Yes correct, what time will he come?", expecting="confirm", pending=(TOMORROW, "morning")).followup_question
    assert not u("Yes correct, what time will he come?", expecting="confirm", pending=None).followup_question


def test_n4_template_promises_nothing():
    for lang in ("en", "hi", "hinglish", "ta"):
        text = templates.render("visit_time_info", lang, date=TOMORROW, slot="morning")
        assert "23" in text and not text.rstrip().endswith("?")
    assert "visit_time_info" not in templates.YES_NO_KEYS


def test_n4_no_info_line_when_the_write_fails(fake, pin):
    from tests.test_agent_orchestrator import FakeOutbox  # noqa: F401
    fake.status = "rejected"
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    say(cid, "deliver tomorrow morning", pin)
    reply = say(cid, "Yes correct, what time will he come?", pin)
    assert templates.render("visit_time_info", "en", date=TOMORROW, slot="morning") not in reply


# ================================================================ N5: address polish

def test_n5_same_city_and_tail():
    assert same_city("Gurgaon", "Gurugram") and same_city("Bangalore", "Bengaluru") and same_city("bombay", "Mumbai")
    assert same_city("Madras", "Chennai") and not same_city("Navi Mumbai", "Mumbai") and not same_city("", "")
    assert drop_city_tail("12 Park Street, Kolkata", "Kolkata") == "12 Park Street"
    assert drop_city_tail("House 12, DLF Phase 2, Gurgaon", "Gurugram") == "House 12, DLF Phase 2"
    assert drop_city_tail("B-12, Vashi, Navi Mumbai", "Mumbai") == "B-12, Vashi, Navi Mumbai"
    assert drop_city_tail("Kolkata", "Kolkata") == "Kolkata"


def test_n5_no_kolkata_kolkata(fake, pin):
    _, cid = conv()
    reply = say(cid, "12 Park Street, Kolkata 700016", pin)
    assert reply == [templates.render("confirm_address", "en", line1="12 Park Street", city="Kolkata", pincode="700016")]
    say(cid, "yes", pin)
    assert fake.calls[0]["payload"] == {"line1": "12 Park Street", "pincode": "700016", "city": "Kolkata"}


def test_n5_restating_the_address_with_its_city_confirms(fake, pin):
    _, cid = conv()
    say(cid, "12 Park Street, Kolkata 700016", pin)
    say(cid, "Yes, 12 Park Street, Kolkata 700016", pin)
    assert [c["action"] for c in fake.calls] == ["address"]


@pytest.mark.parametrize("text,line1", [
    ("I am at home, flat 9 lake view 411045", "flat 9 lake view"),
    ("deliver to flat 9 lake view, 411045, I will be at home", "flat 9 lake view"),
    ("Flat 9 Lake View 411045, ok?", "Flat 9 Lake View"),
    ("Please Society, Flat 1, 411045", "Please Society, Flat 1"),
    ("Flat 12, Amar Apartments, Sorry Lane 560001", "Flat 12, Amar Apartments, Sorry Lane"),
    ("Please, flat 9 lake view 411045", "flat 9 lake view"),
    ("sorry, flat 9, lake view 411045", "flat 9, lake view"),
])
def test_n5_address_text_polish(text, line1):
    r = u(text)
    assert r.intent == ADDRESS and r.address.line1 == line1, (text, r.address)
    assert not line1_suspect(r.address.line1)


# ================================================================ q7: STOP spellings

@pytest.mark.parametrize("text", ["ok stop", "okay, stop", "vanakkam, niruthu", "niruthunga"])
def test_q7_more_stop_spellings(text):
    assert is_stop(text) is True


@pytest.mark.parametrize("text", ["ok, stop by tomorrow", "hi, bus stop", "hello full stop", "ok"])
def test_q7_still_not_stop(text):
    assert is_stop(text) is False


def test_confirm_yes_unchanged_for_plain_yes():
    assert u("Yes, correct", expecting="confirm").intent == CONFIRM_YES
