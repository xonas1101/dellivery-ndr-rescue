"""Re-attempt dates and slots in IST: extraction (4 languages), validity rules, explicit formatter.

Pure functions, no I/O. Every function that needs the clock takes `now`, an aware datetime (any
zone; converted to IST). Naive datetimes raise ValueError. IST uses zoneinfo "Asia/Kolkata"
(`tzdata` is in requirements.txt, so this also works on Windows and slim containers).

Rules (client brief): a re-attempt is bookable from today to today + MAX_DAYS_AHEAD (IST), never on
a Sunday (real calendar, `date.weekday()`), and a slot for today only before its SLOT_CUTOFF.
Callers must re-run `check`/`is_valid` with a fresh `now` when the customer confirms: a "yes" that
arrives after the cut-off must not book the slot it confirms.

Extraction notes: "kal"/"कल" means both yesterday and tomorrow; in this domain it is tomorrow.
A weekday name means its next occurrence, today included. Dates without a year take the year that
puts them nearest to today. When several different dates or slots are mentioned, the last one wins
and `ambiguous` is set so the caller can ask one clarifying question.
"""
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.agent.lang import LANGUAGES

IST = ZoneInfo("Asia/Kolkata")
SLOTS = ("morning", "afternoon", "evening")
MAX_DAYS_AHEAD = 3
# A slot can be booked for today only while the IST clock is before its end.
SLOT_CUTOFF = {"morning": time(12, 0), "afternoon": time(16, 0), "evening": time(20, 0)}

# ---------------------------------------------------------------- vocabulary

_RELATIVE_DAYS = {
    0: ["today", "tdy", "aaj", "आज", "இன்று", "இன்றைக்கு", "இன்னைக்கு"],
    1: ["tomorrow", "tomorow", "tommorow", "tommorrow", "tmrw", "tmr", "kal", "कल",
        "நாளை", "நாளைக்கு"],
    2: ["day after tomorrow", "day after tmrw", "day after", "parso", "parson", "parsoon", "parsu",
        "परसों", "परसो", "நாளை மறுநாள்", "நாளைமறுநாள்", "நாளன்னைக்கு"],
    3: ["narso", "narson", "नरसों"],
}
_WEEKDAY_WORDS = {  # date.weekday() numbering: Monday = 0
    0: ["monday", "somvar", "somvaar", "somwar", "सोमवार", "திங்க"],
    1: ["tuesday", "mangalvar", "mangalvaar", "mangalwar", "मंगलवार", "செவ்வாய்"],
    2: ["wednesday", "budhvar", "budhvaar", "budhwar", "बुधवार", "புதன்"],
    3: ["thursday", "guruvar", "guruvaar", "guruwar", "veervar", "गुरुवार", "बृहस्पतिवार", "வியாழ"],
    4: ["friday", "shukravar", "shukravaar", "shukrawar", "शुक्रवार", "வெள்ளி"],
    5: ["saturday", "shanivar", "shanivaar", "shaniwar", "शनिवार", "சனி"],
    6: ["sunday", "ravivar", "ravivaar", "raviwar", "itvaar", "itwar", "रविवार", "इतवार", "ஞாயி"],
}
_SLOT_WORDS = {
    "morning": ["morning", "mrng", "subah", "subha", "subeh", "savere", "sawere", "सुबह", "सवेरे",
                "காலை"],
    "afternoon": ["afternoon", "noon", "dopahar", "dopehar", "dupahar", "dophar", "दोपहर",
                  "மதியம்", "மத்தியானம்", "பிற்பகல்"],
    "evening": ["evening", "evng", "shaam", "sham", "शाम", "மாலை", "சாயங்காலம்", "சாயந்திரம்"],
}
_MONTH_WORDS = {
    1: ["january", "jan", "जनवरी", "ஜனவரி"],
    2: ["february", "feb", "फ़रवरी", "फरवरी", "பிப்ரவரி"],
    3: ["march", "mar", "मार्च", "மார்ச்"],
    4: ["april", "apr", "अप्रैल", "ஏப்ரல்"],
    5: ["may", "मई", "மே"],
    6: ["june", "jun", "जून", "ஜூன்"],
    7: ["july", "jul", "जुलाई", "ஜூலை"],
    8: ["august", "aug", "अगस्त", "ஆகஸ்ட்"],
    9: ["september", "sept", "sep", "सितंबर", "सितम्बर", "செப்டம்பர்"],
    10: ["october", "oct", "अक्टूबर", "अक्तूबर", "அக்டோபர்"],
    11: ["november", "nov", "नवंबर", "नवम्बर", "நவம்பர்"],
    12: ["december", "dec", "दिसंबर", "दिसम्बर", "டிசம்பர்"],
}


def _term(word: str) -> str:
    """Regex for one vocabulary word with script-aware boundaries.

    Latin and Devanagari need whole words ("kal" not in "Kalyan", "शाम" not in "शामिल").
    Tamil only needs a left boundary, because case suffixes attach to the word
    ("நாளைக்கு", "காலையில்"); some Tamil entries are stems for that reason ("திங்க", "ஞாயி").
    """
    body = re.escape(word).replace(r"\ ", r"[\s-]*")
    if re.search(r"[\u0B80-\u0BFF]", word):
        return rf"(?<![\u0B80-\u0BFF]){body}"
    if re.search(r"[\u0900-\u097F]", word):
        return rf"(?<![\u0900-\u097F]){body}(?![\u0900-\u097F])"
    return rf"(?<![a-z]){body}(?![a-z])"


def _lexicon(table: dict) -> tuple[re.Pattern, dict]:
    """One alternation per table, longest words first so "day after tomorrow" beats "tomorrow"."""
    lookup = {unicodedata.normalize("NFC", w): key for key, words in table.items() for w in words}
    words = sorted(lookup, key=len, reverse=True)
    pattern = re.compile("|".join(f"(?P<w{i}>{_term(w)})" for i, w in enumerate(words)))
    return pattern, {f"w{i}": lookup[w] for i, w in enumerate(words)}


_RELATIVE_RE, _RELATIVE_KEY = _lexicon(_RELATIVE_DAYS)
_WEEKDAY_RE, _WEEKDAY_KEY = _lexicon(_WEEKDAY_WORDS)
_SLOT_RE, _SLOT_KEY = _lexicon(_SLOT_WORDS)
_MONTH_ALT = "|".join(_term(w) for w in sorted(
    (unicodedata.normalize("NFC", w) for ws in _MONTH_WORDS.values() for w in ws), key=len, reverse=True))
_MONTH_KEY = {unicodedata.normalize("NFC", w): m for m, ws in _MONTH_WORDS.items() for w in ws}
_DAY_MONTH_RE = re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?({_MONTH_ALT})")
_MONTH_DAY_RE = re.compile(rf"({_MONTH_ALT})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?!\d)")
_NUMERIC_RE = re.compile(r"(?<![\d/-])(\d{1,2})[/-](\d{1,2})(?:[/-](\d{4}|\d{2}))?(?![\d/-])")
_CLOCK_RE = re.compile(r"(?<!\d)(\d{1,2})(?::\d{2})?\s*(am|pm)(?![a-z])")


# ---------------------------------------------------------------- clock

def ist_today(now: datetime) -> date:
    return to_ist(now).date()


def to_ist(now: datetime) -> datetime:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(IST)


# ---------------------------------------------------------------- extraction

@dataclass(frozen=True)
class SlotRequest:
    date: date | None
    slot: str | None
    day_offset: int | None  # date - today (IST), None without a date
    ambiguous: bool = False  # several different dates or slots were mentioned


def _nearest_year(day: int, month: int, today: date) -> date | None:
    options = []
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            options.append(date(year, month, day))
        except ValueError:
            pass
    return min(options, key=lambda d: abs((d - today).days), default=None)


def _explicit_date(day: str, month: int, year: str | None, today: date) -> date | None:
    if year is None:
        return _nearest_year(int(day), month, today)
    y = int(year) + (2000 if len(year) == 2 else 0)
    try:
        return date(y, month, int(day))
    except ValueError:
        return None


def _clock_slot(hour: int, ampm: str) -> str | None:
    if not 1 <= hour <= 12:
        return None
    h24 = hour % 12 + (12 if ampm == "pm" else 0)
    for slot in SLOTS:  # first slot whose cut-off is after the hour
        if 6 <= h24 < SLOT_CUTOFF[slot].hour:
            return slot
    return None


def _date_mentions(text: str, today: date) -> list[tuple[int, date]]:
    found = []
    for m in _RELATIVE_RE.finditer(text):
        found.append((m.start(), today + timedelta(days=_RELATIVE_KEY[m.lastgroup])))
    for m in _WEEKDAY_RE.finditer(text):
        found.append((m.start(), today + timedelta(days=(_WEEKDAY_KEY[m.lastgroup] - today.weekday()) % 7)))
    for m in _DAY_MONTH_RE.finditer(text):
        found.append((m.start(), _explicit_date(m.group(1), _MONTH_KEY[m.group(2)], None, today)))
    for m in _MONTH_DAY_RE.finditer(text):
        found.append((m.start(), _explicit_date(m.group(2), _MONTH_KEY[m.group(1)], None, today)))
    for m in _NUMERIC_RE.finditer(text):  # Indian order: day/month[/year]
        month = int(m.group(2))
        if 1 <= month <= 12:
            found.append((m.start(), _explicit_date(m.group(1), month, m.group(3), today)))
    return [(pos, d) for pos, d in found if d is not None]


def _slot_mentions(text: str) -> list[tuple[int, str]]:
    found = [(m.start(), _SLOT_KEY[m.lastgroup]) for m in _SLOT_RE.finditer(text)]
    for m in _CLOCK_RE.finditer(text):
        slot = _clock_slot(int(m.group(1)), m.group(2))
        if slot:
            found.append((m.start(), slot))
    return found


def parse_request(text: str, now: datetime) -> SlotRequest:
    """Extract the requested re-attempt date and slot from one customer message."""
    today = ist_today(now)
    text = unicodedata.normalize("NFC", text or "").lower()
    dates = [d for _, d in sorted(_date_mentions(text, today), key=lambda x: x[0])]
    slots = [s for _, s in sorted(_slot_mentions(text), key=lambda x: x[0])]
    chosen = dates[-1] if dates else None
    return SlotRequest(
        date=chosen,
        slot=slots[-1] if slots else None,
        day_offset=(chosen - today).days if chosen else None,
        ambiguous=len(set(dates)) > 1 or len(set(slots)) > 1,
    )


# ---------------------------------------------------------------- validity

def check(d: date, slot: str | None, now: datetime) -> str:
    """Why (d, slot) can or cannot be booked at `now`.

    Returns "ok", "past", "too_far", "sunday", "bad_slot" or "slot_passed". With slot=None only the
    date is checked: "ok" if at least one slot is still open that day.
    """
    local = to_ist(now)
    today = local.date()
    if slot is not None and slot not in SLOTS:
        return "bad_slot"
    if d < today:
        return "past"
    if (d - today).days > MAX_DAYS_AHEAD:
        return "too_far"
    if d.weekday() == 6:
        return "sunday"
    if d == today:
        open_slots = [s for s in SLOTS if local.time() < SLOT_CUTOFF[s]]
        if (slot is None and not open_slots) or (slot is not None and slot not in open_slots):
            return "slot_passed"
    return "ok"


def is_valid(d: date, slot: str | None, now: datetime) -> bool:
    return check(d, slot, now) == "ok"


def valid_options(now: datetime) -> list[tuple[date, str]]:
    """Every bookable (date, slot) at `now`, in chronological order."""
    today = ist_today(now)
    days = [today + timedelta(days=i) for i in range(MAX_DAYS_AHEAD + 1)]
    return [(d, s) for d in days for s in SLOTS if is_valid(d, s, now)]


def nearest_valid(d: date, slot: str | None, now: datetime) -> tuple[date, str] | None:
    """The bookable option closest to the request (the request itself when it is valid).

    Preference: keep the requested slot, then the fewest days away, then later over earlier
    (Sunday -> Monday when Monday is in the window), then the earlier slot. None if nothing is open.
    """
    def distance(option):
        o_date, o_slot = option
        return (slot is not None and o_slot != slot, abs((o_date - d).days), o_date < d, SLOTS.index(o_slot))

    return min(valid_options(now), key=distance, default=None)


# ---------------------------------------------------------------- formatter

_WEEKDAY_NAMES = {
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "hi": ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"),
    "hinglish": ("Somvaar", "Mangalvaar", "Budhvaar", "Guruvaar", "Shukravaar", "Shanivaar", "Ravivaar"),
    "ta": ("திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"),
}
_EN_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTH_NAMES = {
    "en": _EN_MONTHS,
    "hi": ("जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर",
           "नवंबर", "दिसंबर"),
    "hinglish": _EN_MONTHS,
    "ta": ("ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்",
           "அக்டோபர்", "நவம்பர்", "டிசம்பர்"),
}
SLOT_LABELS = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
    "hinglish": {"morning": "subah", "afternoon": "dopahar", "evening": "shaam"},
    "ta": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
}
assert set(_WEEKDAY_NAMES) == set(_MONTH_NAMES) == set(SLOT_LABELS) == set(LANGUAGES)


def _lang(lang: str) -> str:
    return lang if lang in LANGUAGES else "en"


def format_date(d: date, lang: str) -> str:
    """Calendar date with its computed weekday, e.g. en "Tue 22 Dec", hi "मंगलवार, 22 दिसंबर"."""
    lang = _lang(lang)
    weekday, month = _WEEKDAY_NAMES[lang][d.weekday()], _MONTH_NAMES[lang][d.month - 1]
    sep = " " if lang == "en" else ", "
    return f"{weekday}{sep}{d.day} {month}"


def format_date_slot(d: date, slot: str, lang: str) -> str:
    """Date plus slot for the confirm-back, e.g. en "Tue 22 Dec, morning"."""
    lang = _lang(lang)
    return f"{format_date(d, lang)}, {SLOT_LABELS[lang][slot]}"
