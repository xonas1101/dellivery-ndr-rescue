"""R-08 (final review) conversation findings, one group per finding (the case ids are the
reviewer's transcripts). M1 a day given with an address; M2 corrections of one address part; M3 "my
house no is 45, ..."; M4 a discount word next to an online-payment request; M5 a yes with a harmless
remark; then the small ones."""
from datetime import date, datetime, timezone

import pytest

from app.agent import templates
from app.agent.nlu import (
    ADDRESS, CONFIRM_YES, DISCOUNT, PREPAID, RESCHEDULE, line1_suspect, understand,
)
from app.agent import nlu
from app.agent.slots import parse_request
from app.safety.guard import is_stop
from tests.test_agent_orchestrator import conv_of, events, fake  # noqa: F401  (fixture)
from tests.test_agent_orchestrator_partb import conv, pin, say  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)  # Tue 22 Dec 2026, 10:00 IST
WED, THU, FRI, SAT = (date(2026, 12, d) for d in (23, 24, 25, 26))


def u(text, expecting=None, **kw):
    return understand(text, NOW, expecting=expecting, stop_detector=is_stop, **kw)


def r(key, lang="en", **fields):
    return templates.render(key, lang, **fields)


# ================================================================ M1: address plus day in one message

@pytest.mark.parametrize("text,line1,landmark,day,slot", [
    ("tomorrow evening at B-204 Silver Oak, near metro, 400013", "B-204 Silver Oak", "metro", WED, "evening"),  # P65
    ("deliver tomorrow evening at Flat 9, Palm Court, near metro, 400013", "Flat 9, Palm Court", "metro", WED, "evening"),
    ("kal shaam ko flat 9, palm court, metro ke paas, 400013 pe bhej do", "flat 9, palm court", "metro", WED, "evening"),
    ("kal shaam ko flat 9, palm court, pe bhej do", "flat 9, palm court", None, WED, "evening"),
    ("कल शाम को मकान 9, गांधी नगर, स्टेशन के पास, 400013 पर भेजिए", "मकान 9, गांधी नगर", "स्टेशन", WED, "evening"),
    ("நாளை மாலை கதவு எண் 9, காந்தி நகர், ஸ்டேஷன் அருகில், 400013 அனுப்புங்க", "கதவு எண் 9, காந்தி நகர்", "ஸ்டேஷன்",
     WED, "evening"),
    ("Please come Friday morning to 22 Baker Street, near City Bank, 400013", "22 Baker Street", "City Bank", FRI, "morning"),
    ("can you deliver my parcel tomorrow at 5 pm to Flat 9, Palm Court, 400013", "Flat 9, Palm Court", None, WED, "evening"),
    ("Flat 9, Palm Court tomorrow evening, 400013", "Flat 9, Palm Court", None, WED, "evening"),
    ("deliver tomorrow at Silver Oak, B-204, 400013", "Silver Oak, B-204", None, WED, None),
    ("Deliver tomorrow evening. Flat 9, Palm Court, 400013", "Flat 9, Palm Court", None, WED, "evening"),
    ("Deliver tomorrow at 5pm. Flat 9, Palm Court, 400013", "Flat 9, Palm Court", None, WED, "evening"),
    ("Flat 9, Palm Court, near metro tomorrow evening, 400013", "Flat 9, Palm Court", "metro", WED, "evening"),
    ("flat 9, palm court, 400013. aur kal shaam ko bhejna", "flat 9, palm court", None, WED, "evening"),  # P59
    ("kal shaam 6 baje ke baad flat 9, palm court 400013", "flat 9, palm court", None, WED, "evening"),
    ("flat 9 kal shaam palm court 400013", "flat 9 palm court", None, WED, "evening"),
    ("Flat 9 Palm Court between 10 and 2, 400013", "Flat 9 Palm Court", None, None, "morning"),
    ("will come home tomorrow, flat 9, palm court, 400013", "flat 9, palm court", None, WED, None),
    ("deliver on 24/12 evening at Flat 9, Palm Court, 400013", "Flat 9, Palm Court", None, THU, "evening"),
    ("I'll be at Flat 9, Palm Court tomorrow evening, 400013", "Flat 9, Palm Court", None, WED, "evening"),
    ("வெள்ளிக்கிழமை காலையில் வீட்டு எண் 9, காந்தி நகர், 400013 கொண்டு வாங்க", "வீட்டு எண் 9, காந்தி நகர்", None, FRI, "morning"),
])
def test_m1_day_is_kept_out_of_the_address(text, line1, landmark, day, slot):
    x = u(text)
    assert x.intent == ADDRESS, x
    assert (x.address.line1, x.address.landmark) == (line1, landmark)
    assert x.slot_aside is not None and (x.slot_aside.date, x.slot_aside.slot) == (day, slot)


@pytest.mark.parametrize("line1", [
    "Flat 4, Good Morning Lane", "12 Monday Market Road", "Morning Star Apartments, Flat 2", "Evening Tower 5",
    "Flat 12/4, MG Road", "24/12 MG Road", "22/12, 5th Cross", "Sunday Market Road 5", "House 5, May Flower Society",
    "Flat 9, Golden Evening Homes", "Shop 3, Order Of Malta Street", "Flat 9, Morning Star",
    "Shop 4, Friday Market", "Shop 4, Shukravaar bazaar", "வீடு 5, வெள்ளி வீதி", "Flat 9, Shukrawar Peth", "मकान नंबर 12, सोमवार पेठ", "The Residency, Flat 9",
])
def test_m1_names_and_house_numbers_stay(line1):
    x = u(line1 + ", 400013")
    assert x.address.line1 == line1 and x.slot_aside is None


def test_m1_a_day_in_a_landmark_name_stays():
    x = u("Shop 4, near Friday Market, 400013")
    assert (x.address.line1, x.address.landmark) == ("Shop 4", "Friday Market") and x.slot_aside is None


def test_m1_no_slot_is_invented_from_an_absence():
    x = u("I was not home today. Flat 9, Palm Court, near metro, 400013")
    assert x.address.line1 == "Flat 9, Palm Court" and x.slot_aside is None


def test_m1_an_excluded_day_is_cut_but_never_arranged():
    x = u("Flat 9 Palm Court 400013 not tomorrow")
    assert x.address.line1 == "Flat 9 Palm Court" and x.slot_aside is None


def test_m1_do_not_deliver_there_is_never_that_address():
    x = u("don't deliver tomorrow at Flat 9, Palm Court, 400013")
    assert line1_suspect(x.address.line1)


def test_m1_flow_writes_clean_address_and_says_the_day_is_not_booked(fake, pin):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    reply = say(cid, "deliver tomorrow evening at Flat 9, Palm Court, near metro, 400013", pin)
    assert reply == [r("confirm_address", line1="Flat 9, Palm Court", landmark="metro", city="Mumbai", pincode="400013")]
    assert say(cid, "yes", pin) == [r("success_address"), r("address_slot_note")]
    assert [c["action"] for c in fake.calls] == ["address"]
    assert fake.calls[0]["payload"]["line1"] == "Flat 9, Palm Court" and conv_of(cid).state == "HANDOFF"


# ================================================================ M2: corrections

@pytest.mark.parametrize("line1,want", [
    ("flat 8", ("flat", "8", None)), ("No wait, flat 8 not 3", ("flat", "8", "3")), ("nahi flat 8", ("flat", "8", None)),
    ("the flat is 9B", ("flat", "9B", None)), ("House no. 12/3", ("house", "12/3", None)),
    ("नहीं, मकान नंबर 8", ("house", "8", None)), ("இல்லை, கதவு எண் 8", ("house", "8", None)),
    ("Flat 8, Rose Apts", None), ("flat 8 or 9", None), ("near flat 8", None), ("MG Road", None), ("not flat 8", None),
])
def test_m2_unit_correction(line1, want):
    assert nlu.unit_correction(line1) == want, line1


@pytest.mark.parametrize("first,fix,line1", [
    ("Flat 3, Rose Apts, near Lake View school, 400013", "no, it is flat 8", "Flat 8, Rose Apts"),
    ("Flat 3, Rose Apts, near Lake View school, 400013", "No wait, flat 8 not 3", "Flat 8, Rose Apts"),
    ("flat 3, rose apartment, school ke paas, 400013", "nahi flat 8 hai", "flat 8, rose apartment"),
    ("मकान 3, गांधी नगर, स्टेशन के पास, 400013", "नहीं, मकान 8 है", "मकान 8, गांधी नगर"),
    ("கதவு எண் 3, காந்தி நகர், ஸ்டேஷன் அருகில், 400013", "இல்லை, கதவு எண் 8", "கதவு எண் 8, காந்தி நகர்"),
    ("45 MG Road, near SBI, 400013", "sorry, house no is 46", "46 MG Road"),
])
def test_m2_only_the_unit_is_replaced(fake, pin, first, fix, line1):
    _, cid = conv()
    say(cid, first, pin)
    reply = say(cid, fix, pin)
    assert len(reply) == 1 and line1 in reply[0] and "400013" in reply[0]
    assert fake.calls == []
    say(cid, "yes", pin)
    assert fake.calls[0]["payload"]["line1"] == line1


def test_m2_unit_and_pincode_corrected_together(fake, pin):
    _, cid = conv()
    say(cid, "Flat 3, Rose Apts, near Lake View school, 400013", pin)
    reply = say(cid, "no, flat 8, pincode 400012", pin)
    assert reply == [r("confirm_address", line1="Flat 8, Rose Apts", landmark="Lake View school", city="Mumbai",
                       pincode="400012")]


@pytest.mark.parametrize("fix", ["no, it is block 8", "flat 8 not 5"])
def test_m2_a_unit_that_does_not_fit_is_asked_again(fake, pin, fix):
    _, cid = conv()
    say(cid, "Flat 3, Rose Apts, near Lake View school, 400013", pin)
    assert say(cid, fix, pin) == [r("ask_address_line")]
    say(cid, "yes", pin)
    assert fake.calls == []


def test_m2_digits_only_line_is_never_kept():
    for text in ("4 0 0 0 1", "12 34", "45", "4 0 0 0 1 3", "45 thanks"):
        x = u(text, expecting="address")
        assert x.address is None or x.address.line1 is None, text
    assert line1_suspect("4 0 0 0 1 3") and line1_suspect("45, 12") and not line1_suspect("45 MG Road")


@pytest.mark.parametrize("text", ["4 0 0 0 1 3", "it is 4 0 0 0 1 3", "pincode 4 0 0 0 1 3", "4-0-0-0-1-3", "४ ० ० ० १ ३"])
def test_m2_spaced_digits_are_a_pincode(text):
    x = u(text, expecting="address")
    assert x.address.pincode == "400013" and x.address.line1 is None


def test_m2_a_spaced_phone_number_is_not_a_pincode():
    x = u("9 8 7 6 5 4 3 2 1 0", expecting="address")
    assert x.address is None or x.address.is_empty


def test_m2_spaced_pincode_flow(fake, pin):  # Q19
    _, cid = conv()
    say(cid, "14 Lake Road, near Apollo Pharmacy", pin)
    reply = say(cid, "4 0 0 0 1 3", pin)
    assert reply == [r("confirm_address", line1="14 Lake Road", landmark="Apollo Pharmacy", city="Mumbai", pincode="400013")]


# ================================================================ M3: "my house no is 45, MG Road"

@pytest.mark.parametrize("text,line1", [
    ("My house no is 45, MG Road, opposite SBI bank, 400013", "house no 45, MG Road"),
    ("house number is 45, MG Road, landmark SBI bank, pincode 400013", "house number 45, MG Road"),
    ("my house number is 45 MG Road, near SBI bank, 400013", "house number 45 MG Road"),
    ("My flat is B-204, Silver Oak, near metro, 400013", "flat B-204, Silver Oak"),
    ("mera ghar number 45 hai, MG Road, SBI bank ke paas, 400013", "ghar number 45, MG Road"),
    ("मेरा मकान नंबर 45 है, एमजी रोड, एसबीआई बैंक के पास, 400013", "मकान नंबर 45, एमजी रोड"),
    ("என் வீட்டு எண் 45, எம்ஜி ரோடு, எஸ்பிஐ வங்கி அருகில், 400013", "வீட்டு எண் 45, எம்ஜி ரோடு"),
])
def test_m3_house_number_sentence_is_an_address_line(fake, pin, text, line1):
    assert u(text).address.line1 == line1
    assert not line1_suspect(line1)
    _, cid = conv()
    assert line1 in say(cid, text, pin)[0]
    say(cid, "yes", pin)
    assert fake.calls[0]["payload"]["line1"] == line1


@pytest.mark.parametrize("text", ["the flat is 9B", "my house number is 45", "the house is wrong, MG Road"])
def test_m3_a_lone_fragment_is_still_refused(text):
    x = u(text, expecting="address")
    assert x.address is None or x.address.line1 is None or line1_suspect(x.address.line1)


# ================================================================ M4: a discount word and online payment

@pytest.mark.parametrize("lang,text", [
    ("hinglish", "cash nahi hai, online pay kar dunga. 10% off milega?"),  # N24
    ("en", "give me 100 rupees off and I will pay online"),  # P48
    ("hi", "ऑनलाइन दूँगा पर कुछ छूट मिलेगी?"),  # P49
    ("ta", "ஆன்லைன்ல பண்றேன், தள்ளுபடி உண்டா?"),  # P50
])
def test_m4_no_promise_then_prepaid_confirm_back(fake, pin, lang, text):
    _, cid = conv(lang=lang, reason="COD_NOT_READY")
    assert say(cid, text, pin) == [r("no_promise", lang, brand="Plum"), r("confirm_prepaid", lang, amount="399", brand="Plum")]
    assert fake.calls == []
    say(cid, "yes", pin)
    assert [c["action"] for c in fake.calls] == ["prepaid"]


@pytest.mark.parametrize("text", [
    "okay no discount, pay online then", "no discount? fine, send the payment link", "ok without discount I will pay online",
    "discount nahi chahiye, bas link bhej do", "छूट नहीं चाहिए, ऑनलाइन पेमेंट कर दूँगा", "தள்ளுபடி வேண்டாம், ஆன்லைனில் செலுத்துகிறேன்",
])
def test_m4_a_negated_discount_is_ignored(text):
    x = u(text, reason_code="COD_NOT_READY")
    assert x.intent == PREPAID and DISCOUNT not in x.intents


@pytest.mark.parametrize("text", ["no discount?", "I won't pay online without discount", "discount nahi chahiye",
                                  "if no discount then I will not pay online"])
def test_m4_a_discount_alone_or_a_condition_still_gets_the_fixed_reply(text):
    x = u(text, reason_code="COD_NOT_READY")
    assert x.intent == DISCOUNT and PREPAID not in x.intents


def test_m4_okay_no_discount_is_asked_back_before_the_write(fake, pin):  # Q20
    _, cid = conv(reason="COD_NOT_READY")
    say(cid, "I'll pay online if you give discount", pin)
    assert say(cid, "okay no discount, pay online then", pin) == [r("confirm_prepaid", amount="399", brand="Plum")]
    assert fake.calls == []
    say(cid, "yes", pin)
    assert [x["action"] for x in fake.calls] == ["prepaid"]


def test_m4_pay_or_cancel_condition_is_not_proposed(fake, pin):
    _, cid = conv(reason="COD_NOT_READY")
    assert say(cid, "give me a discount and I will pay online, otherwise cancel it", pin) == [r("no_promise", brand="Plum")]


# ================================================================ M5: a yes with a harmless remark

YES_REMARKS = [
    "yes, thanks a lot!", "yes thank you so much", "yes I'll be home", "yes I will be there", "yes, I will be at home, thanks",
    "yes, but call before coming", "yes please call me before coming", "yes, but please call before you come",
    "haan main ghar pe rahunga", "haan ghar par hi rahungi", "haan par aane se pehle call karna",
    "haan, aane se pehle phone kar dena", "haan bas call karke aana", "ji sahi hai dhanyavaad",
    "हाँ मैं घर पर रहूँगा", "हाँ, आने से पहले फोन कर देना", "हाँ, लेकिन आने से पहले कॉल करना", "हाँ बहुत धन्यवाद",
    "ஆம் வீட்டில் இருப்பேன்", "ஆம், வரும் முன் கால் பண்ணுங்க", "ஆமா கரெக்ட்", "ஆமாம் சரியானது", "ஆம், ரொம்ப நன்றி",
]


@pytest.mark.parametrize("text", YES_REMARKS)
def test_m5_yes_with_a_harmless_remark_confirms(text):
    assert u(text, expecting="confirm", pending=(WED, "evening")).intent == CONFIRM_YES, text


NOT_YES = [
    "yes I was at home, your guy never came", "yes but Monday", "yes cancel it", "yes I won't be home", "yes but I will not be home",
    "yes, I'll be home in the morning", "yes I'll be home on Friday", "I'll be home", "yes if I'll be home", "call before coming",
    "yes thanks but no thanks", "yes will I be home?", "yes, I'll be home after 8", "yes but call before coming, not evening",
    "yes don't call before coming", "yes, I'll be home but wait", "thanks a lot", "sure, if you can come before 10 am",
    "sahi nahi hai", "haan par main ghar pe nahi rahunga", "haan agar main ghar pe rahunga", "haan ghar pe rahunga kya?",
    "haan par aane se pehle call mat karna", "haan lekin subah", "haan par time pe aana",
    "सही नहीं है", "हाँ लेकिन मैं घर पर नहीं रहूँगा", "हाँ, अगर मैं घर पर रहूँगा", "हाँ पर आने से पहले फोन मत करना",
    "சரியில்லை", "சரியானது இல்லை", "கரெக்ட் இல்லை", "ஆம் வீட்டில் இருக்க மாட்டேன்", "ஆம் வீட்டில் இருப்பேனா", "ஆமா ஆனா காலையில்",
]


@pytest.mark.parametrize("text", NOT_YES)
def test_m5_anything_else_never_confirms(text):
    assert u(text, expecting="confirm", pending=(WED, "evening")).intent != CONFIRM_YES, text


@pytest.mark.parametrize("text", NOT_YES)
def test_m5_anything_else_never_writes(fake, pin, text):
    _, cid = conv(reason="CUSTOMER_NOT_REACHABLE")
    say(cid, "tomorrow evening", pin)
    say(cid, text, pin)
    assert fake.calls == [], text


@pytest.mark.parametrize("text", ["yes I'll be home", "yes, but call before coming", "haan main ghar pe rahunga",
                                  "हाँ मैं घर पर रहूँगा", "ஆம் வீட்டில் இருப்பேன்"])
def test_m5_a_visit_remark_is_not_consent_to_a_return(fake, pin, text):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    say(cid, "I don't want it", pin)
    say(cid, text, pin)
    assert fake.calls == []


# ================================================================ minors

@pytest.mark.parametrize("text", [
    "I already paid online for this order!", "Already paid via UPI to the seller", "maine to pehle hi pay kar diya tha online",
    "मैंने ऑनलाइन पेमेंट कर दिया है", "நான் ஏற்கனவே ஆன்லைனில் பணம் செலுத்திவிட்டேன்",
    "Courier did not come, I already paid online", "I already paid online, I want a refund",
    "I already paid online, deliver tomorrow evening",
])
def test_minor_already_paid_goes_to_ops(fake, pin, text):
    _, cid = conv(reason="COD_NOT_READY")
    reply = say(cid, text, pin)
    assert reply == [r("handoff", conv_of(cid).language)] and conv_of(cid).state == "HANDOFF"
    say(cid, "yes", pin)
    assert fake.calls == []


def test_minor_already_paid_is_not_a_yes_to_the_switch(fake, pin):
    _, cid = conv(reason="COD_NOT_READY")
    say(cid, "I'll pay online", pin)
    say(cid, "yes I already paid online", pin)
    assert fake.calls == [] and conv_of(cid).state == "HANDOFF"


@pytest.mark.parametrize("text", ["I have not paid online yet, send the link", "online pay kar dunga", "will be paid online"])
def test_minor_a_future_payment_is_still_prepaid(text):
    x = u(text, reason_code="COD_NOT_READY")
    assert not x.already_paid


@pytest.mark.parametrize("text", ["can't do tomorrow or Friday", "not tomorrow or Friday", "kal ya parso nahi"])
def test_minor_every_excluded_day_is_dropped(text):
    x = u(text)
    assert x.slot is None or x.slot.date is None, x.slot


def test_minor_except_a_day():
    x = u("any day except Friday, mornings only")
    assert x.intent == RESCHEDULE and (x.slot.date, x.slot.slot) == (None, "morning")
    x = u("Friday chhod kar koi bhi din, subah")
    assert (x.slot.date, x.slot.slot) == (None, "morning")
    x = u("not tomorrow, Friday evening")
    assert (x.slot.date, x.slot.slot) == (FRI, "evening")


def test_minor_thanks_is_not_part_of_the_address():
    assert u("Flat 45, MG Road, near SBI bank, 400013. Thanks").address.line1 == "Flat 45, MG Road"
    assert u("Flat 45, MG Road, 400013, thank you").address.line1 == "Flat 45, MG Road"


@pytest.mark.parametrize("text,day,slot", [
    ("Christmas ke din dopahar mein", FRI, "afternoon"), ("on Christmas morning", FRI, "morning"),
    ("शनि को सुबह", SAT, "morning"), ("sanikizhamai madhiyam vaanga", SAT, "afternoon"),
    ("vellikkizhamai kaalai", FRI, "morning"),
])
def test_minor_day_words(text, day, slot):
    q = parse_request(text, NOW)
    assert (q.date, q.slot) == (day, slot)


@pytest.mark.parametrize("text", ["after Christmas", "before christmas day", "Christmas ke baad", "शनि मंदिर"])
def test_minor_day_words_do_not_overreach(text):
    assert parse_request(text, NOW).date is None
