"""Blind review round 2 (R-08b): wrong writes and stuck customers. One group per finding (B3-B6, M1-M7).
Now is Wed 23 Dec 2026, 10:00 IST, the clock of the review."""
from datetime import date, datetime, timezone

import pytest

from app.agent import slots, templates
from app.agent.nlu import ABUSE, CONFIRM_YES, NOT_ORDERED, REFUSE, understand
from app.agent.slots import parse_request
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


def back(cid, d, s):
    return [r("confirm_reattempt", conv_of(cid).language, date=d, slot=s)]


# ================================================================ B3: the day after tomorrow

@pytest.mark.parametrize("text", [
    "naalai marunaal", "naalaiku marunaal", "nalai marunal", "naalai maru naal", "naalaikku maru naalaiku", "naalai marunaalaiku",
    "நாளை மறுநாள்", "நாளை மறு நாள்", "நாளைக்கு மறுநாள்", "நாளைக்கு மறு நாள்", "நாளைக்கு அடுத்த நாள்",
    "kal ke agle din", "kal ke baad wale din", "kal se agle din", "kal ke dusre din",
    "कल के अगले दिन", "कल के बाद वाले दिन", "the day after tomorrow", "day after tomorrow", "parso", "परसों",
])
@pytest.mark.parametrize("tail,slot", [("", None), (" morning", "morning")])
def test_b3_two_days_ahead(text, tail, slot):
    q = parse_request(text + tail, NOW)
    assert (q.date, q.slot, q.ambiguous) == (FRI, slot, False)


@pytest.mark.parametrize("text,day", [("thursday ke agle din", FRI), ("गुरुवार के अगले दिन", FRI), ("the day after thursday", FRI),
                                      ("naalai", THU), ("நாளைக்கு", THU), ("kal", THU)])
def test_b3_the_day_after_a_named_day(text, day):
    assert parse_request(text, NOW).date == day


@pytest.mark.parametrize("text", ["kal ke baad", "कल के बाद", "after tomorrow", "நாளைக்கு அப்புறம்", "after thursday", "before friday"])
def test_b3_after_a_day_names_no_day(text):
    assert parse_request(text, NOW).date is None


def test_b3_booked_two_days_ahead(fake, pin):
    _, cid = conv(lang="ta", reason=R)
    assert say(cid, "naalaiku vendam, naalai marunaal kaalai", pin) == back(cid, FRI, "morning")
    say(cid, "aama", pin)
    assert writes(fake) == booked(FRI, "morning")


# ================================================================ B4: before a time

@pytest.mark.parametrize("text", [
    "friday b4 noon", "friday before noon", "friday before 12", "friday before lunch", "friday ko dopahar se pehle",
    "friday 12 baje se pehle", "शुक्रवार को दोपहर से पहले", "வெள்ளிக்கிழமை மதியத்துக்கு முன்னாடி", "friday madhiyam munnadi",
    "friday before afternoon", "friday ko lunch se pehle", "friday morning before 11", "friday before 12 noon",
])
def test_b4_before_noon_is_the_morning(fake, pin, text):
    _, cid = conv(reason=R)
    assert say(cid, text, pin) == back(cid, FRI, "morning") and fake.calls == []


@pytest.mark.parametrize("text", [
    "friday before evening", "friday b4 evening", "friday ko shaam se pehle", "शुक्रवार को शाम से पहले",
    "வெள்ளிக்கிழமை மாலைக்கு முன்", "friday maalaiku munnadi", "friday before 5 pm", "friday 5 baje se pehle",
])
def test_b4_two_slots_left_is_asked_without_the_evening(fake, pin, text):
    _, cid = conv(reason=R)
    lang_reply = say(cid, text, pin)
    assert lang_reply == [r("ask_slot_options", conv_of(cid).language, options=[(FRI, "morning"), (FRI, "afternoon")])]
    assert fake.calls == []


@pytest.mark.parametrize("text,slot", [("friday evening before 8", "evening"), ("friday shaam 7 baje se pehle", "evening"),
                                       ("friday after morning", None), ("friday before 12 days", None)])
def test_b4_the_word_next_to_it_decides(text, slot):
    assert parse_request(text, NOW).slot == slot


@pytest.mark.parametrize("text,days", [
    ("friday don't come before noon", ("afternoon", "evening")), ("friday not before 12", ("afternoon", "evening")),
    ("friday ko dopahar se pehle mat aana", ("afternoon", "evening")), ("शुक्रवार को दोपहर से पहले मत आना", ("afternoon", "evening")),
    ("வெள்ளிக்கிழமை மதியத்துக்கு முன்னாடி வர வேண்டாம்", ("afternoon", "evening")),
])
def test_b4_not_before_noon_leaves_the_rest_of_the_day(fake, pin, text, days):
    _, cid = conv(reason=R)
    assert say(cid, text, pin) == [r("ask_slot_options", conv_of(cid).language, options=[(FRI, s) for s in days])]


@pytest.mark.parametrize("text", ["friday not before evening", "don't come before 5 pm friday", "friday ko shaam se pehle mat aana"])
def test_b4_not_before_the_evening_is_the_evening(fake, pin, text):
    _, cid = conv(reason=R)
    assert say(cid, text, pin) == back(cid, FRI, "evening")


@pytest.mark.parametrize("text,first,last", [("after thursday", FRI, SAT), ("kal ke baad", FRI, SAT), ("before friday", WED, THU), ("don't come before friday", FRI, SAT),
                                             ("कल के बाद", FRI, SAT), ("நாளைக்கு அப்புறம்", FRI, SAT)])
def test_b3_only_the_days_that_suit_are_offered(fake, pin, text, first, last):
    _, cid = conv(reason=R)
    reply = say(cid, text, pin)
    assert reply == [r("ask_slot", conv_of(cid).language, first_date=first, last_date=last)] and fake.calls == []


# ================================================================ B5: an address in pieces

@pytest.mark.parametrize("turns,line1", [
    (["house 14 lotus lane", "kothrud pune", "411038"], "house 14 lotus lane, kothrud pune"),
    # Round 3 M7: an area alone reads like a person's name ("Ramesh"), so the line is asked for once more.
    (["ghar no 14 lotus lane", "kothrud", "ghar no 14 lotus lane, kothrud", "411038"], "ghar no 14 lotus lane, kothrud"),
    (["मकान नंबर 14 लोटस लेन", "कोथरुड", "मकान नंबर 14 लोटस लेन, कोथरुड", "411038"], "मकान नंबर 14 लोटस लेन, कोथरुड"),
    (["வீட்டு எண் 14 காந்தி தெரு", "வேளச்சேரி", "வீட்டு எண் 14 காந்தி தெரு, வேளச்சேரி", "600042"], "வீட்டு எண் 14 காந்தி தெரு, வேளச்சேரி"),
    (["14 lotus lane", "2nd floor", "kothrud pune", "411038"], "14 lotus lane, 2nd floor, kothrud pune"),
    (["411038", "house 14", "lotus lane"], None),
])
def test_b5_no_piece_is_lost(fake, pin, turns, line1):
    _, cid = conv()
    for t in turns:
        reply = say(cid, t, pin)
    if line1 is None:  # the read-back came with "house 14": from there on a street is a correction, asked for in full
        assert reply == [r("ask_address_line")] and fake.calls == []
        return
    assert line1 in reply[0] and fake.calls == []
    say(cid, "yes", pin)
    assert writes(fake)[0][1]["line1"] == line1


# ================================================================ B6: one part corrected after the read-back

BASE = {
    "en": ("Flat 9, Shanti Kunj, Thane 400601", "Flat {}, Shanti Kunj, Thane"),
    "hi": ("फ्लैट 9, गंगा अपार्टमेंट, ठाणे 400601", "फ्लैट {}, गंगा अपार्टमेंट, ठाणे"),
    "ta": ("வீட்டு எண் 9, பாரதி தெரு, தாம்பரம் 600045", "வீட்டு எண் {}, பாரதி தெரு, தாம்பரம்"),
}


@pytest.mark.parametrize("base,text", [
    ("hi", "फ्लैट 15 है 5 नहीं".replace("5 नहीं", "9 नहीं")), ("hi", "9 नहीं 15 है"), ("hi", "फ्लैट 15"),
    ("en", "flat 15 hai bhai 9 nahi"), ("en", "flat 15 bro"), ("en", "sorry its 15 not 9"), ("en", "it's flat 15, not 9"),
    ("en", "9 nahi 15 hai"), ("en", "not 9, its 15"), ("en", "no flat 15"), ("en", "sorry flat no 15 sir"),
    ("ta", "வீட்டு எண் 15, 9 இல்ல"), ("ta", "9 இல்ல 15"), ("ta", "வீட்டு எண் 15 தான்"), ("ta", "15, 9 illa"),
])
def test_b6_only_the_number_changes(fake, pin, base, text):
    _, cid = conv(lang=base)
    say(cid, BASE[base][0], pin)
    reply = say(cid, text, pin)
    line1 = BASE[base][1].format(15)
    assert line1 in reply[0] and fake.calls == []
    say(cid, "yes", pin)
    assert writes(fake)[0][1]["line1"] == line1


def test_b6_the_number_and_one_more_part(fake, pin):
    _, cid = conv()
    say(cid, BASE["en"][0], pin)
    assert "Flat 13, 2nd floor, Shanti Kunj, Thane" in say(cid, "sorry flat 13, 2nd floor", pin)[0]
    assert "Flat 13, 3rd floor, Shanti Kunj, Thane" in say(cid, "3rd floor", pin)[0]
    reply = say(cid, "flat 14 and pin 400053", pin)[0]
    assert "Flat 14, 3rd floor, Shanti Kunj, Thane" in reply and "400053" in reply
    assert fake.calls == []


@pytest.mark.parametrize("text,landmark", [
    ("near forum value mall", "forum value mall"), ("sbi atm ke paas", "sbi atm"), ("हनुमान मंदिर के पास", "हनुमान मंदिर"),
    ("கோவில் அருகில்", "கோவில்"), ("opp the bakery", "opp the bakery"), ("yes, near forum value mall", "forum value mall"),
    ("landmark is sbi atm", "sbi atm"),
])
def test_b6_a_landmark_after_the_read_back_is_added(fake, pin, text, landmark):
    _, cid = conv()
    say(cid, BASE["en"][0], pin)
    reply = say(cid, text, pin)
    assert landmark in reply[0] and "Flat 9, Shanti Kunj, Thane" in reply[0] and fake.calls == []
    say(cid, "yes", pin)
    assert writes(fake)[0][1]["landmark"] == landmark


@pytest.mark.parametrize("text", [
    "its 35", "rose villa not rose garden", "sorry the building is wrong", "flat 13 hogi shayad", "street name is different",
    "building ka naam galat hai", "33 not 35", "गली गलत है", "தெரு பெயர் தவறு", "write lotus lane also", "tower B flat 9", "A wing",
])
def test_b6_an_unclear_correction_asks_for_the_line(fake, pin, text):
    _, cid = conv()
    old = say(cid, BASE["en"][0], pin)
    reply = say(cid, text, pin)
    assert reply != old and reply[0] in {r("ask_address_line", l) for l in ("en", "hi", "hinglish", "ta")} | {
        r("ask_address", l) for l in ("en", "hi", "hinglish", "ta")}
    say(cid, "yes", pin)
    assert fake.calls == []


def test_b6_a_floor_is_added(fake, pin):
    _, cid = conv()
    say(cid, BASE["en"][0], pin)
    assert "Flat 9, 3rd floor, Shanti Kunj, Thane" in say(cid, "it is on 3rd floor", pin)[0]


@pytest.mark.parametrize("text", ["how much is the amount?", "hmm", "kab aayega?"])
def test_b6_a_question_gets_the_same_read_back(fake, pin, text):
    _, cid = conv()
    say(cid, BASE["en"][0], pin)
    reply = say(cid, text, pin)
    assert "Flat 9, Shanti Kunj, Thane" in reply[0] and fake.calls == []


def test_b6_the_rejected_pincode_never_wins(fake, pin):
    _, cid = conv()
    say(cid, BASE["en"][0], pin)
    assert "400053" in say(cid, "pin is 400053 not 400601", pin)[0]
    assert "400054" in say(cid, "400053 nahi 400054", pin)[0]
    assert fake.calls == []


@pytest.mark.parametrize("text,line1", [
    ("mera ghar ka number 88 hai, model town, delhi 110009", "ghar ka number 88, model town"),
    ("mera ghar number 88, model town, 110009", "ghar number 88, model town"),
    ("मेरे घर का नंबर 88 है, मॉडल टाउन, 110009", "घर का नंबर 88, मॉडल टाउन"),
])
def test_b6_the_owner_word_is_no_address(fake, pin, text, line1):
    _, cid = conv()
    say(cid, text, pin)
    say(cid, "yes", pin)
    assert writes(fake)[0][1]["line1"] == line1


# ================================================================ M1: already paid

@pytest.mark.parametrize("text", [
    "paise to online de chuka hu bhai", "online de chuka hu", "pehle hi paytm kar diya tha", "gpay kar diya", "maine upi se de diya hai",
    "पैसे तो मैं ऑनलाइन दे चुका हूँ", "ऑनलाइन दे चुका हूँ", "पेटीएम कर दिया था", "i did gpay to the delivery boy", "already gpay done", "did gpay yesterday",
    "I already paid online", "payment done by upi", "gave the money to the delivery boy already",
    "already gpay pannitten", "gpay panniten", "panam kattitten", "ஜிபே பண்ணிட்டேன்", "ஏற்கனவே ஆன்லைனில் பணம் கட்டிட்டேன்",
])
def test_m1_goes_to_ops(fake, pin, text):
    _, cid = conv(reason="COD_NOT_READY")
    assert u(text, reason_code="COD_NOT_READY").already_paid
    assert say(cid, text, pin) == [r("handoff", conv_of(cid).language)]
    assert conv_of(cid).state == "HANDOFF" and fake.calls == []


@pytest.mark.parametrize("text", [
    "if i paid online will it come today", "i paid delivery charges last time also", "agar gpay kar diya to kal aayega?",
    "gpay kar dunga", "online kar do", "should i pay online", "once payment is done will you send it", "अगर ऑनलाइन दे दिया तो",
    "last time i paid by upi", "online nahi de sakta", "i have not paid yet", "pichli baar paytm kar diya tha",
])
def test_m1_not_a_payment_that_was_made(text):
    assert not u(text, reason_code="COD_NOT_READY").already_paid


# ================================================================ M2: what is negated, what is left

@pytest.mark.parametrize("text,day,slot", [
    ("neither today nor tomorrow, friday afternoon", FRI, "afternoon"), ("not today or tomorrow, friday afternoon", FRI, "afternoon"),
    ("na aaj na kal, friday subah", FRI, "morning"), ("aaj kal dono din nahi hu, friday subah", FRI, "morning"),
    ("न आज न कल, शुक्रवार की सुबह", FRI, "morning"), ("रविवार को बंद रहती है, शनिवार शाम को आना", SAT, "evening"),
    ("दुकान बंद रहती है रविवार को, शनिवार शाम को आना", SAT, "evening"), ("dukan band rehti hai sunday ko, saturday shaam", SAT, "evening"),
    ("shop is closed on sunday, come saturday evening", SAT, "evening"), ("sunday we are closed, saturday evening", SAT, "evening"),
    ("இன்றும் நாளையும் முடியாது, வெள்ளி மதியம்", FRI, "afternoon"), ("ஞாயிறு கடை மூடி இருக்கும், சனிக்கிழமை மாலை வாங்க", SAT, "evening"),
    ("innaikum naalaikum mudiyathu, friday madhiyam", FRI, "afternoon"), ("sunday kadai moodi irukkum, saturday maalai", SAT, "evening"),
    ("na subah na dopahar, friday shaam", FRI, "evening"), ("friday subah nahi shaam", FRI, "evening"),
    ("friday morning not evening", FRI, "morning"), ("shop is closed today come friday morning", FRI, "morning"),
    ("शुक्रवार सुबह नहीं शाम", FRI, "evening"), ("வெள்ளி காலை வேண்டாம் மாலை", FRI, "evening"),
    ("friday nobody will be home in the morning, evening is fine", FRI, "evening"),
])
def test_m2_the_day_that_is_left(fake, pin, text, day, slot):
    _, cid = conv(reason=R)
    assert say(cid, text, pin) == back(cid, day, slot) and fake.calls == []


@pytest.mark.parametrize("first,text", [
    ("kal subah", "subah to koi nahi hoga ghar pe, shaam ko"), ("कल सुबह", "सुबह कोई नहीं होगा, शाम को"),
    ("நாளை காலை", "காலைல யாரும் இருக்க மாட்டாங்க மாலை வாங்க"), ("naalai kaalai", "kaalaila yaarum irukka maattanga, maalai vaanga"),
    ("tomorrow morning", "nobody will be home in the morning, evening please"), ("tomorrow morning", "not morning, evening"),
])
def test_m2_the_time_that_is_left_keeps_the_day(fake, pin, first, text):
    _, cid = conv(reason=R)
    say(cid, first, pin)
    assert say(cid, text, pin) == back(cid, THU, "evening") and fake.calls == []


@pytest.mark.parametrize("text", ["gate band hai kal subah aana", "phone band tha, kal subah aana", "kal subah aana, dukan khuli rahegi"])
def test_m2_closed_things_do_not_rule_out_the_request(text):
    q = u(text).slot
    assert (q.date, q.slot, q.ambiguous) == (THU, "morning", False)


# ================================================================ M3: nothing refused is read back

@pytest.mark.parametrize("first,no", [
    ("tomorrow evening", "not tomorrow"), ("tomorrow evening", "evening won't work"), ("kal shaam", "kal nahi"),
    ("कल शाम", "शाम को नहीं"), ("நாளை மாலை", "நாளை வேண்டாம்"), ("naalai maalai", "naalaiku vendam"), ("naalai maalai", "maalai mudiyathu"),
])
def test_m3_the_refused_day_or_time(fake, pin, first, no):
    _, cid = conv(reason=R)
    old = say(cid, first, pin)
    assert say(cid, no, pin) != old
    say(cid, "yes", pin)
    assert fake.calls == []


@pytest.mark.parametrize("no", ["not online, cash only", "i will pay cash only", "cash", "cash please", "online nahi, cash dunga", "cash hi dunga", "ऑनलाइन नहीं, कैश दूँगा",
                                "ஆன்லைன் வேண்டாம், கேஷ் தான்", "online vendam, cash tharen", "no i want cod"])
def test_m3_the_refused_payment_mode(fake, pin, no):
    _, cid = conv(reason="COD_NOT_READY")
    say(cid, "I'll pay online", pin)
    assert say(cid, no, pin) == [r("declined_prepaid", conv_of(cid).language, first_date=WED, last_date=SAT)]
    say(cid, "yes", pin)
    assert fake.calls == []


# ================================================================ M4: romanised Tamil

@pytest.mark.parametrize("text,day,slot", [
    ("naalaiku saayangalam kondu vaanga", THU, "evening"), ("nalaiku kaalaila anupunga", THU, "morning"),
    ("innaiku saayandhiram mudiyuma", WED, "evening"), ("innaikku sayangalam", WED, "evening"), ("naalai madhiyanam", THU, "afternoon"),
])
def test_m4_days_and_times(text, day, slot):
    x = u(text)
    assert x.intent == "reschedule" and (x.slot.date, x.slot.slot) == (day, slot)


@pytest.mark.parametrize("text", ["vendam return pannidunga", "enaku vendam", "return pannunga"])
def test_m4_refusals_need_the_yes(fake, pin, text):
    _, cid = conv(lang="ta", reason="CUSTOMER_REFUSED")
    assert u(text).intent == REFUSE
    assert say(cid, text, pin) == [r("confirm_rto", conv_of(cid).language)] and fake.calls == []
    say(cid, "aama", pin)
    assert writes(fake) == [("rto", {"reason": "CUSTOMER_REFUSED"})]


def test_m4_not_ordered_is_asked_once(fake, pin):
    _, cid = conv(lang="ta", reason="CUSTOMER_REFUSED")
    assert say(cid, "naanga order pannave illa", pin) == [r("confirm_not_ordered", "ta")] and fake.calls == []
    say(cid, "yaarume order pannala", pin)
    assert writes(fake) == [("rto", {"reason": "CUSTOMER_NOT_ORDERED"})]
    assert u("order pannala").intent == NOT_ORDERED


@pytest.mark.parametrize("text", ["return panna vendam", "thiruppi anuppa vendam", "phone panna vendam, naalaiku maalai vaanga", "naalaiku vendam"])
def test_m4_not_a_refusal_of_the_parcel(text):
    assert REFUSE not in u(text).intents


def test_m4_abuse():
    assert u("dei muttal naalaiku kondu va").intent == ABUSE


# ================================================================ M5: a plain yes with a harmless word

YES = ["ok then do that", "ठीक है वही कर दो", "chalo thik hai wahi kr do", "wahi kr do", "சரி அப்படியே பண்ணுங்க", "yes, he will be there",
       "yes uncle here, confirm", "हाँ बेटा", "haan beta", "seri anna", "aama pa", "aama veetla irupen", "aamanga", "haan yahi hai", "சரி அண்ணா",
       "yes my wife will be home", "हाँ वो घर पर रहेगा", "ஆமா வீட்ல இருப்பாங்க"]
NOT_YES = ["yes, he will be there if you call", "ok then do that on friday", "haan beta par subah", "yes only he will be there", "aama aana thambi irundha mattum",
           "yes he will not be there", "haan wahi, lekin subah", "seri anna aana kaalaila", "yes he will be there after 7", "aama veetla iruka maten",
           "ok do that but call first then i will decide", "wahi kr do nahi to wapas", "yes he will be there?", "சரி அப்படியே பண்ணாதீங்க", "haan beta nahi chahiye"]


@pytest.mark.parametrize("text", YES)
def test_m5_yes(fake, pin, text):
    _, cid = conv(reason=R)
    say(cid, "tomorrow evening", pin)
    say(cid, text, pin)
    assert writes(fake) == booked(THU, "evening")


@pytest.mark.parametrize("text", NOT_YES)
def test_m5_a_condition_or_change_is_no_yes(fake, pin, text):
    _, cid = conv(reason=R)
    say(cid, "tomorrow evening", pin)
    say(cid, text, pin)
    assert fake.calls == []


@pytest.mark.parametrize("text", YES)
def test_m5_a_return_is_as_strict_as_before(fake, pin, text):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    say(cid, "I don't want it", pin)
    say(cid, text, pin)
    assert fake.calls == []


@pytest.mark.parametrize("text", ["haan yahi hai", "हाँ यही है", "aama correct", "yes uncle", "ஆமா அண்ணா"])
def test_m5_the_address_read_back(fake, pin, text):
    _, cid = conv()
    say(cid, BASE["en"][0], pin)
    say(cid, text, pin)
    assert [a for a, _ in writes(fake)] == ["address"]


@pytest.mark.parametrize("text", ["aama", "aama correct", "aama aana thambi irundha mattum", "seri anna", "naalai maalai vaanga"])
def test_m5_romanised_tamil_keeps_the_language(text):
    assert u(text, lang_context="ta").lang == "ta"


# ================================================================ M6, M7

@pytest.mark.parametrize("text", ["26th", "26th pls", "the 26th", "on 26th", "26th is fine"])
def test_m6_a_bare_day_of_the_month(fake, pin, text):
    _, cid = conv(reason=R)
    assert say(cid, text, pin) == [r("ask_slot_time", date=SAT)]
    assert say(cid, "after lunch pls", pin) == back(cid, SAT, "afternoon")


def test_m6_a_day_with_a_remark():
    q = parse_request("25th is a holiday so i am home, morning", NOW)
    assert (q.date, q.slot) == (FRI, "morning")
    assert parse_request("my son is in 3rd standard", NOW).date is None


@pytest.mark.parametrize("text", ["hmm no make it saturday same time", "make it saturday same time", "nahi saturday kar do same time", "no i want saturday"])
def test_m6_the_same_time_on_another_day(fake, pin, text):
    _, cid = conv(reason=R)
    say(cid, "friday morning", pin)
    assert say(cid, text, pin) == back(cid, SAT, "morning")


@pytest.mark.parametrize("text", ["return kar do", "return kr do", "bhai return karo", "रिटर्न कर दो", "ரிட்டர்ன் பண்ணிடுங்க", "return pannidunga"])
def test_m7_a_return(fake, pin, text):
    _, cid = conv(reason="CUSTOMER_REFUSED")
    assert say(cid, text, pin) == [r("confirm_rto", conv_of(cid).language)] and fake.calls == []
    assert slots.parse_request(text, NOW).date is None


@pytest.mark.parametrize("text", ["return mat karo", "return nahi karna hai", "रिटर्न मत करो"])
def test_m7_not_a_return(text):
    assert REFUSE not in u(text).intents
