"""C-01: IST date/slot extraction, validity rules and the per-language date formatter."""
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.agent.slots import (
    MAX_DAYS_AHEAD,
    SLOT_CUTOFF,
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
    ("tmrw eve", 1, None),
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
    ("25/12", date(2026, 12, 25)),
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
    assert [SLOT_CUTOFF[s].hour for s in SLOTS] == [12, 16, 20]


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
    (ist(2026, 12, 21, 20), date(2026, 12, 21), None, "slot_passed"),  # nothing left today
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
    assert nearest_valid(date(2026, 12, 21), None, ist(2026, 12, 21, 13)) == (date(2026, 12, 21), "afternoon")


@pytest.mark.parametrize("hh,mm,valid", [(18, 0, True), (19, 59, True), (20, 0, False), (21, 0, False)])
def test_revalidation_at_confirm_time(hh, mm, valid):
    # Offered at 18:00 ("today evening"); the "yes" may arrive later. Callers re-check with a fresh now.
    offered_at = ist(2026, 12, 21, 18)
    req = parse_request("today evening", offered_at)
    assert is_valid(req.date, req.slot, offered_at)
    assert is_valid(req.date, req.slot, ist(2026, 12, 21, hh, mm)) is valid


def test_valid_options_skip_sunday_and_past_slots():
    opts = valid_options(ist(2026, 12, 24, 13))  # Thursday 13:00
    assert (date(2026, 12, 24), "morning") not in opts
    assert opts[0] == (date(2026, 12, 24), "afternoon")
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
