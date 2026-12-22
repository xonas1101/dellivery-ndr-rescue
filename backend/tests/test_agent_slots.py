"""C-01: IST date/slot extraction, validity rules and the per-language date formatter."""
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.agent.slots import (
    MAX_DAYS_AHEAD,
    SLOT_CUTOFF,
    SLOT_HOURS,
    SLOTS,
    check,
    format_date,
    format_date_slot,
    is_valid,
    nearest_valid,
    parse_request,
    valid_options,
)

IST = ZoneInfo("Asia/Kolkata")
GOLD = Path(__file__).resolve().parents[2] / "data" / "sample_conversations.jsonl"


def ist(y, m, d, hh=10, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=IST)


MON = ist(2026, 12, 21)  # 2026-12-21 is a Monday (checked below, not assumed)
FRI = ist(2026, 12, 25)


def test_calendar_assumptions():
    assert MON.date().weekday() == 0
    assert FRI.date().weekday() == 4
    assert date(2026, 12, 27).weekday() == 6


# ---------- extraction ----------

def test_gold_reattempt_extraction_accuracy():
    with GOLD.open(encoding="utf-8") as f:
        convs = [json.loads(line) for line in f if line.strip()]
    reattempts = [c for c in convs if c["gold"]["action"] == "reattempt"]
    assert len(reattempts) == 97
    misses = []
    for conv in reattempts:
        req = parse_request(conv["customer_turns"][0], MON)
        want = (conv["gold"]["day_offset"], conv["gold"]["slot"])
        if (req.day_offset, req.slot) != want:
            misses.append((conv["conversation_id"], want, (req.day_offset, req.slot),
                           ascii(conv["customer_turns"][0])))
    accuracy = 1 - len(misses) / len(reattempts)
    print(f"\nslots: n={len(reattempts)} misses={len(misses)} accuracy={accuracy:.1%}")
    for miss in misses:
        print("  MISS", *miss)
    assert accuracy >= 0.95, misses


@pytest.mark.parametrize("text,offset,slot", [
    # en
    ("today evening", 0, "evening"),
    ("Deliver tomorrow in the morning please", 1, "morning"),
    ("day after tomorrow afternoon", 2, "afternoon"),
    ("tmrw eve", 1, "evening"),  # R-03 F8: "eve" is evening
    ("come at 10 am tomorrow", 1, "morning"),
    ("tomorrow 5pm", 1, "evening"),
    ("tomorrow 2 pm", 1, "afternoon"),
    ("day-after-tomorrow, 12 noon", 2, "afternoon"),
    ("KAL SUBAH", 1, "morning"),
    ("kal 7pm", 1, "evening"),
    # hinglish
    ("aaj shaam", 0, "evening"),
    ("kal subah", 1, "morning"),
    ("parso dopahar ko", 2, "afternoon"),
    ("narso sham", 3, "evening"),
    ("kal subha aa jao", 1, "morning"),
    # hi
    ("आज शाम", 0, "evening"),
    ("कल सुबह", 1, "morning"),
    ("परसों दोपहर को", 2, "afternoon"),
    # ta, including case suffixes
    ("இன்று மாலை", 0, "evening"),
    ("நாளைக்கு காலையில் வாருங்கள்", 1, "morning"),
    ("நாளை மறுநாள் மதியம்", 2, "afternoon"),
    ("நாளை சாயங்காலம்", 1, "evening"),
])
def test_relative_dates_and_slots(text, offset, slot):
    req = parse_request(text, MON)
    assert (req.day_offset, req.slot) == (offset, slot)
    assert req.date == MON.date() + timedelta(days=offset)


@pytest.mark.parametrize("text,expected", [
    ("Wednesday morning", date(2026, 12, 23)),
    ("on friday", date(2026, 12, 25)),
    ("Monday", date(2026, 12, 21)),          # today's weekday means today
    ("budhvar ko", date(2026, 12, 23)),
    ("shukravaar shaam", date(2026, 12, 25)),
    ("बुधवार को", date(2026, 12, 23)),
    ("गुरुवार", date(2026, 12, 24)),
    ("புதன்கிழமை", date(2026, 12, 23)),
    ("வியாழக்கிழமை காலை", date(2026, 12, 24)),
    ("செவ்வாய்", date(2026, 12, 22)),
    ("25 Dec", date(2026, 12, 25)),
    ("25dec", date(2026, 12, 25)),
    ("25th December evening", date(2026, 12, 25)),
    ("Dec 24", date(2026, 12, 24)),
    ("on 25/12", date(2026, 12, 25)),       # numeric +4: only with a date keyword (F14)
    ("23/12", date(2026, 12, 23)),          # numeric inside the 0..3 window
    ("24-12-2026", date(2026, 12, 24)),
    ("2 Jan", date(2027, 1, 2)),              # year roll-over: nearest to today
    ("25 दिसंबर", date(2026, 12, 25)),
    ("23 டிசம்பர்", date(2026, 12, 23)),
])
def test_weekdays_and_absolute_dates(text, expected):
    assert parse_request(text, MON).date == expected


@pytest.mark.parametrize("text", [
    "The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038",
    "House no is missing. Full address: B-17, Green Park Extension, landmark SBI ATM, 400021",
    "पता गलत है। Plot 9, Lane 4, Shivaji Colony, SBI ATM के पास, पिनकोड 400021",
    "Kalyan Nagar, near the shamiana shop",  # 'kal' / 'sham' inside other words
    "कलम चाहिए, शामिल करो",
    "31/02",                                  # impossible date
])
def test_no_false_dates_or_slots(text):
    req = parse_request(text, MON)
    assert req.date is None and req.slot is None


def test_kal_is_tomorrow():
    assert parse_request("kal", MON).day_offset == 1
    assert parse_request("कल", MON).day_offset == 1


def test_conflicting_mentions_are_flagged_and_last_wins():
    req = parse_request("kal nahi, parso shaam", MON)
    assert req.ambiguous and req.day_offset == 2 and req.slot == "evening"
    assert not parse_request("kal shaam", MON).ambiguous


def test_now_is_converted_to_ist():
    # 20:00 UTC on the 21st is 01:30 IST on the 22nd: "today" is the 22nd.
    now = datetime(2026, 12, 21, 20, 0, tzinfo=timezone.utc)
    assert parse_request("today", now).date == date(2026, 12, 22)


def test_naive_now_is_rejected():
    with pytest.raises(ValueError):
        parse_request("kal", datetime(2026, 12, 21, 10, 0))
    with pytest.raises(ValueError):
        check(date(2026, 12, 22), "morning", datetime(2026, 12, 21, 10, 0))


# ---------- validity rules ----------

def test_constants():
    assert SLOTS == ("morning", "afternoon", "evening")
    assert MAX_DAYS_AHEAD == 3
    # R-03 F13: same-day cut-offs morning 09:00, afternoon 12:00, evening 16:00 IST.
    assert [(SLOT_CUTOFF[s].hour, SLOT_CUTOFF[s].minute) for s in SLOTS] == [(9, 0), (12, 0), (16, 0)]
    assert SLOT_HOURS == {"morning": (6, 12), "afternoon": (12, 17), "evening": (17, 24)}


@pytest.mark.parametrize("now,d,slot,reason", [
    (MON, date(2026, 12, 22), "morning", "ok"),
    (MON, date(2026, 12, 24), "evening", "ok"),              # +3: last day of the window
    (MON, date(2026, 12, 25), "evening", "too_far"),         # +4
    (MON, date(2026, 12, 20), "morning", "past"),
    (ist(2026, 12, 24), date(2026, 12, 27), "morning", "sunday"),
    (ist(2026, 12, 21, 15), date(2026, 12, 21), "morning", "slot_passed"),  # "aaj subah" at 15:00
    (ist(2026, 12, 21, 15), date(2026, 12, 21), "evening", "ok"),
    (MON, date(2026, 12, 22), "night", "bad_slot"),
    (MON, date(2026, 12, 22), None, "ok"),                   # date only
    (ist(2026, 12, 21, 16), date(2026, 12, 21), None, "slot_passed"),  # nothing left today
    (ist(2026, 12, 21, 8, 59), date(2026, 12, 21), "morning", "ok"),       # F13 cut-offs
    (ist(2026, 12, 21, 9), date(2026, 12, 21), "morning", "slot_passed"),
    (ist(2026, 12, 21, 11, 59), date(2026, 12, 21), "afternoon", "ok"),
    (ist(2026, 12, 21, 12), date(2026, 12, 21), "afternoon", "slot_passed"),
    (ist(2026, 12, 21, 15, 59), date(2026, 12, 21), "evening", "ok"),
    (ist(2026, 12, 21, 16), date(2026, 12, 21), "evening", "slot_passed"),
    (ist(2026, 12, 21, 16), date(2026, 12, 22), "morning", "ok"),          # tomorrow unaffected
])
def test_check(now, d, slot, reason):
    assert check(d, slot, now) == reason
    assert is_valid(d, slot, now) == (reason == "ok")


def test_aaj_subah_at_15_is_invalid_and_offers_tomorrow_morning():
    now = ist(2026, 12, 21, 15)
    req = parse_request("aaj subah", now)
    assert check(req.date, req.slot, now) == "slot_passed"
    assert nearest_valid(req.date, req.slot, now) == (date(2026, 12, 22), "morning")


def test_sunday_request_offers_nearest_valid():
    now = ist(2026, 12, 25)  # Friday
    assert check(date(2026, 12, 27), "evening", now) == "sunday"
    assert nearest_valid(date(2026, 12, 27), "evening", now) == (date(2026, 12, 28), "evening")


def test_friday_parso_lands_on_sunday_and_offers_monday():
    req = parse_request("parso shaam", FRI)
    assert req.date == date(2026, 12, 27)
    assert check(req.date, req.slot, FRI) == "sunday"
    alt = nearest_valid(req.date, req.slot, FRI)
    assert alt == (date(2026, 12, 28), "evening")
    assert alt[0].weekday() == 0


def test_sunday_with_monday_outside_window_offers_saturday():
    now = ist(2026, 12, 24)  # Thursday: window is Thu..Sun, Monday is +4
    assert nearest_valid(date(2026, 12, 27), "morning", now) == (date(2026, 12, 26), "morning")


def test_plus_four_days_offers_last_day_in_window():
    assert nearest_valid(date(2026, 12, 25), "morning", MON) == (date(2026, 12, 24), "morning")


def test_valid_request_is_its_own_nearest():
    assert nearest_valid(date(2026, 12, 22), "afternoon", MON) == (date(2026, 12, 22), "afternoon")


def test_date_only_gets_earliest_open_slot():
    assert nearest_valid(date(2026, 12, 21), None, ist(2026, 12, 21, 11)) == (date(2026, 12, 21), "afternoon")
    assert nearest_valid(date(2026, 12, 21), None, ist(2026, 12, 21, 13)) == (date(2026, 12, 21), "evening")


@pytest.mark.parametrize("hh,mm,valid", [(15, 0, True), (15, 59, True), (16, 0, False), (17, 0, False)])
def test_revalidation_at_confirm_time(hh, mm, valid):
    # Offered at 15:00 ("today evening"); the "yes" may arrive later. Callers re-check with a fresh now.
    offered_at = ist(2026, 12, 21, 15)
    req = parse_request("today evening", offered_at)
    assert is_valid(req.date, req.slot, offered_at)
    assert is_valid(req.date, req.slot, ist(2026, 12, 21, hh, mm)) is valid


def test_valid_options_skip_sunday_and_past_slots():
    opts = valid_options(ist(2026, 12, 24, 13))  # Thursday 13:00: morning and afternoon cut off
    assert (date(2026, 12, 24), "morning") not in opts
    assert (date(2026, 12, 24), "afternoon") not in opts
    assert opts[0] == (date(2026, 12, 24), "evening")
    assert all(d.weekday() != 6 for d, _ in opts)
    assert max(d for d, _ in opts) == date(2026, 12, 26)  # Sun 27 skipped, nothing after +3
    assert opts == sorted(opts, key=lambda o: (o[0], SLOTS.index(o[1])))


# ---------- formatter ----------

SUNDAY = {"en": "Sun", "hi": "रविवार", "hinglish": "Ravivaar", "ta": "ஞாயிறு"}
TUESDAY = {"en": "Tue", "hi": "मंगलवार", "hinglish": "Mangalvaar", "ta": "செவ்வாய்"}
DECEMBER = {"en": "Dec", "hi": "दिसंबर", "hinglish": "Dec", "ta": "டிசம்பர்"}
MORNING = {"en": "morning", "hi": "सुबह", "hinglish": "subah", "ta": "காலை"}


@pytest.mark.parametrize("lang", ["en", "hi", "hinglish", "ta"])
def test_formatter_computes_weekday(lang):
    sun = format_date(date(2026, 12, 27), lang)
    tue = format_date_slot(date(2026, 12, 22), "morning", lang)
    assert sun.startswith(SUNDAY[lang]) and "27" in sun and DECEMBER[lang] in sun
    assert tue.startswith(TUESDAY[lang]) and "22" in tue and tue.endswith(MORNING[lang])
    assert SUNDAY[lang] not in tue


def test_formatter_exact_en():
    assert format_date_slot(date(2026, 12, 22), "evening", "en") == "Tue 22 Dec, evening"
    assert format_date(date(2027, 1, 4), "en") == "Mon 4 Jan"


def test_formatter_unknown_language_falls_back_to_en():
    assert format_date(date(2026, 12, 22), "fr") == format_date(date(2026, 12, 22), "en")


# ---------- R-03 F8 / F14: more date and time forms ----------

@pytest.mark.parametrize("text,offset,slot", [
    # next <weekday>: +7 on that weekday, else the occurrence after this week's
    ("next Monday morning", 7, "morning"),
    ("agle somvar subah", 7, "morning"),
    ("अगले सोमवार शाम", 7, "evening"),
    ("அடுத்த திங்கள் காலை", 7, "morning"),
    ("next wednesday", 9, None),
    # in N days / N din baad / N दिन बाद / N நாள் கழித்து
    ("in 2 days, morning", 2, "morning"),
    ("after 3 days evening", 3, "evening"),
    ("2 days later, afternoon", 2, "afternoon"),
    ("do din baad shaam ko", 2, "evening"),
    ("teen din ke baad subah", 3, "morning"),
    ("ek din baad", 1, None),
    ("दो दिन बाद सुबह", 2, "morning"),
    ("3 दिन बाद दोपहर", 3, "afternoon"),
    ("இரண்டு நாள் கழித்து மாலை", 2, "evening"),
    ("3 நாட்கள் கழித்து காலை", 3, "morning"),
    # bare day of month: ordinal or tareekh / तारीख / தேதி -> nearest future date
    ("23rd evening please", 2, "evening"),
    ("on the 22nd, afternoon", 1, "afternoon"),
    ("23 tareekh ko shaam", 2, "evening"),
    ("24 tarikh subah", 3, "morning"),
    ("23 तारीख को शाम", 2, "evening"),
    ("22 तारीख़ सुबह", 1, "morning"),
    ("23ஆம் தேதி மாலை", 2, "evening"),
    # N baje: 1..5 and 12 are pm hours; 6..11 defer to the slot word
    ("kal 4 baje ke baad aana", 1, "afternoon"),
    ("kal 5 baje", 1, "evening"),
    ("kal 2 bje", 1, "afternoon"),
    ("kal 12 baje", 1, "afternoon"),
    ("kal sham 6 baje aana", 1, "evening"),
    ("kal 10 baje", 1, "morning"),  # C-fix4 (R-04 F6): 9..11 alone is a morning hour
    ("kal 7 baje", 1, None),  # 6..8 alone stays open: a slot word decides
    ("कल 3 बजे", 1, "afternoon"),
    ("कल पांच बजे", 1, "evening"),
    ("நாளை 4 மணிக்கு", 1, "afternoon"),
    ("நாளை காலை 10 மணிக்கு", 1, "morning"),
    ("tomorrow anytime after 3pm", 1, "afternoon"),
    ("Can you come tomorrow after 5 pm?", 1, "evening"),
    ("tomorrow 4pm", 1, "afternoon"),
    ("tomorrow 9 pm", 1, "evening"),
    # night words, short forms
    ("kal raat ko aa jao", 1, "evening"),
    ("कल रात को", 1, "evening"),
    ("நாளை ராத்திரி", 1, "evening"),
    ("நாளை இரவு", 1, "evening"),
    ("tomorrow night", 1, "evening"),
    ("tonight", 0, "evening"),
    ("Wed eve", 2, "evening"),
    ("thurs morning", 3, "morning"),
    ("kal sube aa jao", 1, "morning"),
    ("kl subah bhej do", 1, "morning"),
    ("naalai maalai vaanga", 1, "evening"),
])
def test_r03_more_date_and_time_forms(text, offset, slot):
    req = parse_request(text, MON)
    assert (req.day_offset, req.slot) == (offset, slot), ascii(text)


@pytest.mark.parametrize("text", [
    "2nd floor", "5th cross road", "21st main", "3rd block",   # ordinals in addresses
    "flat 12/4",                                              # numeric outside the window
    "25/12",                                                  # +4 with no date keyword
    "house 3/1 near temple",
])
def test_r03_numbers_that_are_not_dates(text):
    assert parse_request(text, MON).date is None, ascii(text)


def test_r03_flat_number_does_not_make_tomorrow_ambiguous():
    req = parse_request("flat 12/4 tomorrow", MON)
    assert req.day_offset == 1 and not req.ambiguous


def test_r03_numeric_with_year_or_keyword_is_still_a_date():
    assert parse_request("24-12-2026", MON).date == date(2026, 12, 24)
    assert parse_request("date 26/12", MON).date == date(2026, 12, 26)
    assert parse_request("22/12 evening", MON).day_offset == 1


def test_r03_day_of_month_rolls_to_next_month_when_past():
    # C-fix2 N4: a bare ordinal needs "on"/"the" or a slot word, so these carry "on" / "the".
    assert parse_request("on 5th", MON).date == date(2027, 1, 5)
    assert parse_request("the 21st", MON).date == date(2026, 12, 21)  # today counts


# ---------------------------------------------------------------- C-fix2 (R-03 round 2)

@pytest.mark.parametrize("text,offset,slot", [
    ("tmw evening", 1, "evening"), ("tmrow morning", 1, "morning"), ("tomm afternoon", 1, "afternoon"),
    ("Christmas eve morning", 3, "morning"), ("xmas eve evening", 3, "evening"),
    ("on sat", 5, None), ("sat morning", 5, "morning"), ("thu ko shaam", 3, "evening"), ("Wed eve", 2, "evening"),
    ("tomorrow night", 1, "evening"), ("kal raat ko", 1, "evening"), ("कल रात", 1, "evening"),
    ("நாளை இரவு", 1, "evening"), ("on 23rd", 2, None), ("the 23rd", 2, None), ("23rd evening", 2, "evening"),
    ("evening, 23rd", 2, "evening"), ("23rd ko shaam", 2, "evening"),
    ("Pls reattempt wednesday post lunch", 2, "afternoon"), ("tomorrow after lunch", 1, "afternoon"),
])
def test_cfix2_n4_n7_anchored_forms(text, offset, slot):
    req = parse_request(text, MON)
    assert (req.day_offset, req.slot, req.ambiguous) == (offset, slot, False), text


@pytest.mark.parametrize("text", [
    "I sat at home all day", "mon", "3rd standard", "23rd", "the 2nd time", "last night", "raat ko",
    "रात को फोन बंद था", "இரவு யாரும் வரவில்லை", "a lovely eve", "Christmas", "I fri-ed it"])
def test_cfix2_n4_unanchored_words_are_not_dates_or_slots(text):
    req = parse_request(text, MON)
    assert req.date is None and req.slot is None, text


def test_r03_find_mentions_reports_spans():
    from app.agent.slots import find_mentions
    m = find_mentions("Kal nahi, parso subah", MON)
    assert [(m.text[s:e], d.day) for s, e, d in m.dates] == [("kal", 22), ("parso", 23)]
    assert [(m.text[s:e], v) for s, e, v in m.slots] == [("subah", "morning")]


# ---------------------------------------------------------------- C-fix4 (R-04 F6): ranges, "N baje ke aas paas"

@pytest.mark.parametrize("text,offset,slot", [
    ("Please deliver tomorrow between 10 and 2", 1, "morning"),   # 10-14: tie -> earlier slot
    ("tomorrow between 10am and 1pm", 1, "morning"),
    ("tomorrow from 2 to 4pm", 1, "afternoon"),
    ("tomorrow between 12 and 5", 1, "afternoon"),
    ("tomorrow between 11 and 3", 1, "afternoon"),                # 11-15: afternoon overlaps most
    ("tomorrow between 5pm and 8pm", 1, "evening"),
    ("tomorrow b/w 6 and 9 pm", 1, "evening"),
    ("kal 10 se 2 ke beech", 1, "morning"),
    ("kal 3 se 6 baje tak", 1, "afternoon"),
    ("कल 10 से 1 के बीच", 1, "morning"),
    ("bhai kal 11 baje ke aas paas bhej do", 1, "morning"),
    ("kal 9 baje", 1, "morning"),
    ("kal subah 10 baje", 1, "morning"),
    ("kal shaam 7 baje", 1, "evening"),
    ("kal subah 7 baje", 1, "morning"),                           # the word decides, not ambiguous
    ("நாளை காலை 10 மணிக்கு", 1, "morning"),
])
def test_fix4_clock_ranges_and_baje_hours(text, offset, slot):
    req = parse_request(text, MON)
    assert (req.day_offset, req.slot, req.ambiguous) == (offset, slot, False), ascii(text)


@pytest.mark.parametrize("text", ["between 10 and 30", "from 2 to 2", "flat 10-2 tak"])
def test_fix4_nonsense_ranges_give_no_slot(text):
    assert parse_request(text, MON).slot is None, text
