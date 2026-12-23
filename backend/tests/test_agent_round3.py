"""Blind review round 3 (R-08c): fixes that narrow the round 2 rules. One group per finding (B3, M1-M7), each
with near misses. Now is Wed 23 Dec 2026, 10:00 IST."""
from datetime import date, datetime, timezone

import pytest

from app.agent import templates
from app.agent.nlu import REFUSE, understand
from app.safety.guard import is_stop
from tests.test_agent_orchestrator import conv_of, fake  # noqa: F401  (fixture)
from tests.test_agent_orchestrator import say as _say
from tests.test_agent_orchestrator_partb import PincodeClient, conv

NOW = datetime(2026, 12, 23, 4, 30, tzinfo=timezone.utc)  # Wed 23 Dec 2026, 10:00 IST
WED, THU, FRI, SAT = (date(2026, 12, d) for d in (23, 24, 25, 26))
R = "CUSTOMER_NOT_REACHABLE"


@pytest.fixture
def pin():
    return PincodeClient()


def say(cid, text, pin):
    return _say(cid, text, NOW, pin)


def u(text, expecting=None, **kw):
    return understand(text, NOW, expecting=expecting, stop_detector=is_stop, **kw)


def r(key, lang="en", **fields):
    return templates.render(key, lang, **{"brand": "Plum", **fields})


def writes(fake):
    return [(c["action"], c["payload"]) for c in fake.calls]


def booked(d, s):
    return [("reattempt", {"date": d.isoformat(), "slot": s})]


# ================================================================ B3: the negator comes last

KEEP = ["return kar do mat", "return karo mat", "return kariye mat", "return kar do nahi", "return karo na", "return kr do mat bhai",
        "wapas bhej do mat", "wapas kar do mat", "cancel kar do mat", "रिटर्न करो मत", "रिटर्न कर दो मत", "रिटर्न कर दो मत।", "रिटर्न करो ना",
        "रिटर्न कीजिए नहीं", "वापस भेज दो मत", "return vendam", "illa return vendam", "ரிட்டர்ன் வேண்டாம்"]


@pytest.mark.parametrize("text", KEEP)
def test_b3_a_trailing_negator_never_confirms_the_return(fake, pin, text):
    _, cid = conv(reason=R)
    say(cid, "mujhe nahi chahiye", pin)
    say(cid, text, pin)
    assert fake.calls == [] and u(text).keep_parcel


@pytest.mark.parametrize("text", [
    "return kar do", "return karo", "return kar do bhai", "return kar do, nahi chahiye", "return kar do nahi chahiye", "return karo mat bhejo",
    "return kar do nahi to complaint karunga", "रिटर्न कर दो", "रिटर्न कर दो।", "रिटर्न कर दो नहीं चाहिए", "वापस भेज दो", "return kar do nahi lena",
    "return pannidunga", "ரிட்டர்ன் பண்ணிடுங்க",
])
def test_b3_near_misses_still_return(fake, pin, text):
    _, cid = conv(reason=R)
    say(cid, "mujhe nahi chahiye", pin)
    say(cid, text, pin)
    assert [a for a, _ in writes(fake)] == ["rto"]


# ================================================================ M1: a past "kal" rules nothing out

@pytest.mark.parametrize("text,slot", [
    ("कल घर पर कोई नहीं था। कल सुबह भेजिए", "morning"), ("मैं कल घर पर नहीं था। कल शाम को ले आइए", "evening"),
    ("कल मैं नहीं मिला। कल दोपहर को भेज दीजिए", "afternoon"), ("कल हम घर पर नहीं थे। कल शाम को आइए", "evening"),
    ("कल घर में कोई नहीं था, कल सुबह भेजिए", "morning"), ("कल कूरियर आया था। कल शाम को भेजो", "evening"),
    ("Kal ghar pe koi nahi tha. Kal subah bhejo", "morning"), ("kal main bahar tha. kal shaam ko bhejo", "evening"),
])
def test_m1_tomorrow_is_booked(fake, pin, text, slot):
    _, cid = conv(reason=R)
    say(cid, text, pin)
    assert fake.calls == []
    say(cid, "haan", pin)
    assert writes(fake) == booked(THU, slot)


@pytest.mark.parametrize("text", ["कल घर पर कोई नहीं था।", "मैं कल घर पर नहीं था।", "कल मैं नहीं मिला।", "kal ghar pe koi nahi tha."])
def test_m1_a_past_day_excludes_nothing(text):
    q = u(text)
    assert q.excluded == () and (q.slot is None or q.slot.date is None)


@pytest.mark.parametrize("text,day", [
    ("कल घर पर कोई नहीं है।", THU), ("मैं कल घर पर नहीं हूँ। परसों शाम को भेजिए", THU), ("कल मत आना।", THU), ("कल नहीं, परसों सुबह", THU),
    ("कल मैं बाहर रहूँगा।", THU), ("kal ghar pe koi nahi hai, friday shaam ko bhejo", THU), ("kal nahi, parso", THU), ("not tomorrow, friday evening", THU),
    ("நாளை வேண்டாம், வெள்ளி மாலை", THU), ("I am away tomorrow, friday evening please", THU), ("parso mat aana, kal shaam bhejo", FRI),
])
def test_m1_a_future_absence_still_excludes(text, day):
    q = u(text)
    assert (day, None) in q.excluded and (q.slot is None or q.slot.date != day)


# ================================================================ M2: a condition is not a yes

@pytest.mark.parametrize("text", [
    "haan mummy ghar pe hogi to de dena", "हाँ भाई घर पर होगा तो दे देना", "haan ghar pe rahunga to aana", "haan bhai ghar pe hoga to",
    "haan wife ghar pe hogi tab bhej dena", "haan agar ghar pe rahunga", "haan ghar pe rahunga toh aana", "हाँ घर पर रहूँगा तो आना", "हाँ अगर घर पर रहूँगा",
    "yes if i will be home", "yes, unless i will be out", "aama veetla iruppen na vaanga", "ஆமா வீட்ல இருந்தா வாங்க", "aama veetla irundha vaanga",
])
def test_m2_a_condition_does_not_book(fake, pin, text):
    _, cid = conv(reason=R)
    say(cid, "tomorrow evening", pin)
    say(cid, text, pin)
    assert fake.calls == []


@pytest.mark.parametrize("text", [
    "haan mummy ghar pe hogi", "haan ghar pe rahunga", "haan main ghar pe hi rahunga, bhej dena", "हाँ भाई घर पर होगा", "हाँ मैं घर पर रहूँगा",
    "yes, I will be home", "yes my wife will be home", "aama veetla iruppen", "ஆமா, வீட்ல இருப்பேன்", "haan, aane se pehle call kar dena",
    "yes, please call before coming", "haan bhej do", "हाँ, मम्मी घर पर होगी।",
])
def test_m2_near_misses_still_book(fake, pin, text):
    _, cid = conv(reason=R)
    say(cid, "tomorrow evening", pin)
    say(cid, text, pin)
    assert writes(fake) == booked(THU, "evening")


# ================================================================ M3: a bare "vendam"

@pytest.mark.parametrize("text", ["cash vendam gpay pannuren", "கேஷ் வேண்டாம் ஜிபே பண்றேன்", "cash vendam, online la pay pannuren"])
def test_m3_cash_vendam_offers_prepaid(fake, pin, text):
    _, cid = conv(reason="COD_NOT_READY", lang="ta")
    say(cid, text, pin)
    say(cid, "aama", pin)
    assert [a for a, _ in writes(fake)] == ["prepaid"]


@pytest.mark.parametrize("text", [
    "ippo vendam", "bag vendam", "இப்போ வேண்டாம்", "cash vendam", "கேஷ் வேண்டாம்", "கேஷ் வேண்டாம் ஜிபே பண்றேன்", "cash vendam gpay pannuren", "return vendam",
    "ரிட்டர்ன் வேண்டாம்", "call vendam", "tension vendam", "address maatha vendam", "பை வேண்டாம்", "innaikku vendam", "phone panna vendam", "order ippo vendam",
])
def test_m3_something_else_is_refused(fake, pin, text):
    assert REFUSE not in u(text).intents
    _, cid = conv(reason=R)
    say(cid, text, pin)
    say(cid, "aama", pin)
    assert "rto" not in [a for a, _ in writes(fake)]


@pytest.mark.parametrize("text", [
    "vendam", "enakku vendam", "indha order vendam", "parcel vendam", "vendam return pannidunga", "enakku indha parcel vendam", "vendam sir", "order vendaam",
    "வேண்டாம்", "எனக்கு வேண்டாம்", "எனக்கு இந்த பார்சல் வேண்டாம்", "இந்த ஆர்டர் வேண்டாம்", "எனக்கு இப்போ இது வேண்டாம்", "இனி வேண்டாம், திருப்பி அனுப்புங்கள்.",
])
def test_m3_near_misses_still_refuse(text):
    assert REFUSE in u(text).intents


# ================================================================ M4: nothing was paid

@pytest.mark.parametrize("text", [
    "payment is done on delivery right?", "is payment done?", "payment done online possible?", "I will get payment done online", "payment done?",
    "kya payment ho gaya", "i want to get the payment done", "payment is done on delivery",
    "i have sent the money to my son, he will pay you tomorrow evening", "मैंने बेटे को पैसे दे दिए हैं, कल शाम आइए", "amma kitta panam kuduthutten, naalai maalai vaanga",
    "maine beti ko paise de diye hai, kal shaam aana", "i gave the money to the guard", "maine apne bhai ko paise de diye hai", "அம்மா கிட்ட பணம் கொடுத்துட்டேன்",
])
def test_m4_not_paid(text):
    assert not u(text, reason_code="COD_NOT_READY").already_paid


@pytest.mark.parametrize("text", [
    "i have sent the money to my son, he will pay you tomorrow evening", "मैंने बेटे को पैसे दे दिए हैं, कल शाम आइए",
    "amma kitta panam kuduthutten, naalai maalai vaanga", "maine beti ko paise de diye hai, kal shaam aana",
])
def test_m4_money_left_at_home_books_the_day(fake, pin, text):
    _, cid = conv(reason="COD_NOT_READY")
    say(cid, text, pin)
    say(cid, "haan", pin)
    assert writes(fake) == booked(THU, "evening")


@pytest.mark.parametrize("text", [
    "payment is done", "payment done, why are you asking for cash?", "I already paid online, why cash?", "i have paid online why are you asking again?", "payment done online",
    "maine online pay kar diya", "maine payment kar diya hai, phir cash kyu?", "मैंने पेमेंट कर दिया है।", "delivery boy ko gpay kar diya", "i sent the money to the delivery boy",
    "delivery wale bhai ko paise de diye", "bhaiya ko gpay kar diya", "gpay panniten", "ஜிபே பண்ணிட்டேன்", "did gpay yesterday", "you can check, i have paid", "I will not pay again. Payment is done.",
])
def test_m4_near_misses_are_paid(text):
    assert u(text, reason_code="COD_NOT_READY").already_paid


# ================================================================ M5: where the customer is, and the day asked for

@pytest.mark.parametrize("text,d,s", [
    ("Main Friday tak bahar hoon, Saturday dopahar ko bhej dena", SAT, "afternoon"), ("मैं शुक्रवार तक बाहर हूँ, शनिवार दोपहर को भेज दीजिए", SAT, "afternoon"),
    ("வெள்ளிக்கிழமை வரை ஊர்ல இல்ல, சனிக்கிழமை மதியம் அனுப்புங்க", SAT, "afternoon"), ("I will be back tomorrow night. Friday morning works", FRI, "morning"),
    ("कल सुबह मैं ऑफिस में रहूँगा, शाम को भेजिए", THU, "evening"), ("kal subah office mein rahunga, shaam ko bhejo", THU, "evening"),
    ("25th is christmas so come on 24th morning", THU, "morning"), ("kal subah aana mat bhulna", THU, "morning"), ("don't forget, tomorrow morning", THU, "morning"),
    # near misses: the day or time is the request
    ("I will be back tomorrow, deliver in the evening", THU, "evening"), ("I will be home tomorrow evening", THU, "evening"), ("I'll be back by Friday, Friday evening is fine", FRI, "evening"),
    ("kal subah office mein rahunga, wahi bhej do", THU, "morning"), ("Friday shaam tak bhej do", FRI, "evening"), ("kal shaam tak bhej dena", THU, "evening"),
    ("शुक्रवार शाम तक भेज दीजिए", FRI, "evening"), ("I am back on Friday evening", FRI, "evening"), ("come on 25th morning", FRI, "morning"),
    ("kal shaam ko aana, mat bhulna", THU, "evening"),
])
def test_m5_the_day_asked_for(fake, pin, text, d, s):
    _, cid = conv(reason=R)
    say(cid, text, pin)
    assert fake.calls == []
    say(cid, "yes", pin)
    assert writes(fake) == booked(d, s)


def test_m5_away_until_a_day_rules_out_the_days_before_it():
    assert {d for d, _ in u("main friday tak bahar hoon").excluded} == {WED, THU, FRI}


def test_minor_not_before_friday_evening(fake, pin):
    _, cid = conv(reason=R)
    assert say(cid, "not before friday evening", pin) == [r("ask_slot_day", slot="evening", first_date=FRI, last_date=SAT)]


# ================================================================ M6: the landmark came first

@pytest.mark.parametrize("first,second,landmark", [
    ("Please add landmark: opposite Axis Bank", "Plot 45, Sector 22, Gurgaon 122015", "opposite Axis Bank"),
    ("landmark is SBI ATM", "Flat 9, Palm Court, Mumbai 400013", "SBI ATM"),
    ("Please add landmark: opposite Axis Bank", "Plot 45, Sector 22, near City Mall, Gurgaon 122015", "City Mall"),
])
def test_m6_the_landmark_is_written(fake, pin, first, second, landmark):
    _, cid = conv()
    say(cid, first, pin)
    assert landmark in say(cid, second, pin)[0]
    say(cid, "yes", pin)
    assert writes(fake)[0][1]["landmark"] == landmark


def test_m6_a_full_restatement_still_drops_the_old_landmark(fake, pin):
    _, cid = conv()
    say(cid, "Flat 9, Palm Court, near metro", pin)
    assert "metro" not in say(cid, "Flat 45, Sector 22, Mumbai 400013", pin)[0]


@pytest.mark.parametrize("turns", [
    # a landmark of an address that was then replaced, before or after the read-back
    ["Flat 9, Palm Court, near metro", "Flat 45, Sector 22, Mumbai 400013"],
    ["Flat 9, Palm Court, near metro, 400013", "Flat 45, Sector 22, Mumbai 400013"],
    ["Flat 9, Palm Court, 400013", "near metro", "Flat 45, Sector 22, Mumbai 400013"],
    ["near metro, Flat 9, Palm Court", "Flat 45, Sector 22, Mumbai 400013"],
    ["Please add landmark: metro", "Flat 9, Palm Court, 400013", "Flat 45, Sector 22, Mumbai 400013"],
    # a landmark replaced by a newer one
    ["Please add landmark: metro", "Flat 45, Sector 22, near SBI, Mumbai 400013"],
    ["Please add landmark: metro", "landmark is SBI ATM", "Flat 45, Sector 22, Mumbai 400013"],
    ["Please add landmark: metro", "Flat 45, Sector 22, Mumbai 400013", "landmark is SBI ATM"],
    ["फ्लैट 9, पाम कोर्ट, metro के पास, 400013", "फ्लैट 45, गांधी नगर, मुंबई 400013"],
    ["flat 9 palm court near metro 400013", "flat 45 sector 22 mumbai 400013"],
])
def test_m6_an_old_landmark_is_not_carried_over(fake, pin, turns):
    _, cid = conv()
    for t in turns:
        reply = say(cid, t, pin)
    assert "metro" not in reply[0] and "45" in reply[0] and fake.calls == []


# ================================================================ M7: chat is no piece of the address

@pytest.mark.parametrize("line,chat,code", [
    ("Flat 9, Palm Court", "please hurry up", "400013"), ("flat 9 palm court", "kitna time lagega", "400013"), ("flat 9 palm court", "ruko bhejta hu", "400013"),
    ("फ्लैट 9, पाम कोर्ट", "रुको बताता हूँ", "400013"), ("வீட்டு எண் 9, காந்தி தெரு", "கொஞ்சம் இருங்க", "600042"), ("Flat 9, Palm Court", "Ramesh Kumar", "400013"),
    ("flat 9 palm court", "pin yaad nahi", "400013"), ("Flat 9, Palm Court", "wait", "400013"), ("Flat 9, Palm Court", "wait 5 minutes", "400013"),
    ("Flat 9, Palm Court", "i am checking", "400013"), ("flat 9 palm court", "ek minute", "400013"), ("Flat 9, Palm Court", "mummy se puchta hu", "400013"),
])
def test_m7_chat_is_not_written(fake, pin, line, chat, code):
    _, cid = conv()
    say(cid, line, pin)
    say(cid, chat, pin)
    assert f"{line}, " in say(cid, code, pin)[0]
    say(cid, "yes", pin)
    assert writes(fake)[0][1]["line1"] == line


def test_m7_a_name_that_could_be_an_area_is_asked_about_once(fake, pin):
    _, cid = conv()
    say(cid, "14 lotus lane", pin)
    assert say(cid, "kothrud", pin) == [r("ask_address_line")]
    assert say(cid, "14 lotus lane, kothrud", pin) == [r("ask_pincode")]
    assert "14 lotus lane, kothrud, " in say(cid, "411038", pin)[0]


@pytest.mark.parametrize("piece", ["2nd floor", "B wing", "Palm Court", "tower 3", "Gandhi Nagar", "MG Road", "sector 22", "lotus society", "Silver Oak building", "kothrud pune", "पाम कोर्ट"])
def test_m7_near_misses_are_joined(fake, pin, piece):
    _, cid = conv()
    say(cid, "flat 9", pin)
    say(cid, piece, pin)
    assert f"flat 9, {piece}" in say(cid, "411038", pin)[0]


def test_m7_a_landmark_piece_is_kept(fake, pin):
    _, cid = conv()
    say(cid, "Flat 9, Palm Court", pin)
    say(cid, "near metro", pin)
    assert "metro" in say(cid, "400013", pin)[0]


@pytest.mark.parametrize("text", ["my name is Asha, not Ayesha", "mera naam Asha hai"])
def test_minor_a_name_after_the_read_back_keeps_the_address(fake, pin, text):
    _, cid = conv()
    say(cid, "Flat 9, Shanti Kunj, Thane 400601", pin)
    assert "Flat 9, Shanti Kunj, Thane" in say(cid, text, pin)[0] and fake.calls == []


@pytest.mark.parametrize("text, writes", [("nahi return karo", False), ("नहीं वापस कर दो", False), ("nahi wapas bhej do", False),
                                          ("haan return karo", True), ("nahi chahiye, return karo", True)])
def test_an_unclear_answer_to_the_return_question_is_asked_again(text, writes):
    u = understand(text, NOW, expecting="confirm", pending_action="rto")
    assert (u.return_ask or u.strong_leading_yes) is writes


def test_nahi_return_karo_writes_nothing_until_a_clear_yes(fake, pin):
    _, cid = conv(reason=R)
    say(cid, "mujhe nahi chahiye", pin)
    say(cid, "nahi return karo", pin)
    assert fake.calls == []
    say(cid, "haan", pin)
    assert [a for a, _ in writes(fake)] == ["rto"]


def test_a_long_run_of_blanks_is_read_like_one(fake, pin):
    _, cid = conv(reason=R)
    say(cid, "mujhe nahi" + " " * 3000 + "chahiye", pin)
    say(cid, "haan", pin)
    assert [a for a, _ in writes(fake)] == ["rto"]
