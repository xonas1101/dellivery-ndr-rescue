"""Re-attempt dates and slots in IST: extraction (4 languages), validity rules, explicit formatter.

Pure functions, no I/O. Every function that needs the clock takes `now`, an aware datetime (any
zone; converted to IST). Naive datetimes raise ValueError. IST uses zoneinfo "Asia/Kolkata"
(`tzdata` is in requirements.txt, so this also works on Windows and slim containers).

Rules (client brief): a re-attempt is bookable from today to today + MAX_DAYS_AHEAD (IST), never on
a Sunday (real calendar, `date.weekday()`), and a slot for today only before its same-day cut-off
SLOT_CUTOFF (configurable: morning 09:00, afternoon 12:00, evening 16:00 IST).
Callers must re-run `check`/`is_valid` with a fresh `now` when the customer confirms: a "yes" that
arrives after the cut-off must not book the slot it confirms.

Extraction notes: "kal"/"कल" means both yesterday and tomorrow; in this domain it is tomorrow.
A weekday name means its next occurrence, today included; "next <weekday>" means +7 when said on
that weekday, otherwise the occurrence after this week's. "in N days" / "N din baad" / "N दिन बाद" /
"N நாள் கழித்து" is +N. A bare ordinal day ("23rd") or "23 tareekh/तारीख/தேதி" is the nearest
future date with that day of month. Dates without a year take the year that puts them nearest to
today. A numeric d/m date ("23/12") counts only inside the 0..MAX_DAYS_AHEAD window, with a year,
or after a date keyword ("on 25/12", "date 25/12"): "flat 12/4" is not a date.
Clock times: "N am/pm" maps by SLOT_HOURS; "N baje/बजे/மணிக்கு" with N in 1..5 or 12 is a pm hour
(afternoon / evening by SLOT_HOURS), 9..11 alone is morning ("11 baje ke aas paas"), and 6..8, or
any hour with a subah/shaam word nearby, is left to that word. A clock range ("between 10 and 2",
"from 10am to 1pm", "10 se 2 ke beech") is the slot it overlaps most, ties to the earlier one
(10-14 -> morning); hours without am/pm read 7..12 as am/noon and 1..6 as pm. Night words
(raat, रात, ராத்திரி, night) and "eve" are evening only right after a date ("kal raat", "Wed eve");
"Christmas eve" is 24 Dec. Weekday abbreviations ("sat") and bare ordinals ("3rd") need a date
preposition or an adjacent slot word. When several different dates or slots are mentioned, the
last one wins and `ambiguous` is set so the caller can ask one clarifying question.
`find_mentions` exposes every mention with its span, for callers that scope negation
("kal nahi, parso").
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
# Same-day cut-off: a slot can be booked for today only while the IST clock is before this time.
SLOT_CUTOFF = {"morning": time(9, 0), "afternoon": time(12, 0), "evening": time(16, 0)}
# Clock hours (24h, [start, end)) that a stated time maps to: "11am" morning, "4pm" afternoon.
SLOT_HOURS = {"morning": (6, 12), "afternoon": (12, 17), "evening": (17, 24)}

# ---------------------------------------------------------------- vocabulary

_RELATIVE_DAYS = {
    0: ["today", "tdy", "tonight", "tonite", "aaj", "आज", "இன்று", "இன்றைக்கு", "இன்னைக்கு"],
    1: ["tomorrow", "tomorow", "tommorow", "tommorrow", "tmrw", "tmr", "tmw", "tmrow", "tomm", "kal", "kl", "कल",
        "நாளை", "நாளைக்கு", "naalai", "nalai", "nalaiku", "naalaiku", "naalaikku"],
    # I-01: misspellings of "day after tomorrow" must never fall back to "tomorrow" (+1) on the second word.
    2: ["day after tomorrow", "day after tmrw", "day after", "parso", "parson", "parsoon", "parsu",
        *[f"{a} {t}" for a in ("day after", "day aftr", "day afer", "day afterr", "dayafter")
          for t in ("tomorow", "tommorow", "tommorrow", "tomorrw", "tmrw", "tmr", "tomorrow")],
        "day aftr", "day afer", "dayafter",
        "परसों", "परसो", "நாளை மறுநாள்", "நாளைமறுநாள்", "நாளன்னைக்கு"],
    3: ["narso", "narson", "नरसों"],
}
_WEEKDAY_WORDS = {  # date.weekday() numbering: Monday = 0
    0: ["monday", "mon", "somvar", "somvaar", "somwar", "सोमवार", "திங்க"],
    1: ["tuesday", "tue", "tues", "mangalvar", "mangalvaar", "mangalwar", "मंगलवार", "செவ்வாய்"],
    2: ["wednesday", "wed", "budhvar", "budhvaar", "budhwar", "बुधवार", "புதன்"],
    3: ["thursday", "thu", "thur", "thurs", "guruvar", "guruvaar", "guruwar", "veervar", "गुरुवार",
        "बृहस्पतिवार", "வியாழ"],
    4: ["friday", "fri", "shukravar", "shukravaar", "shukrawar", "शुक्रवार", "வெள்ளி"],
    5: ["saturday", "sat", "shanivar", "shanivaar", "shaniwar", "शनिवार", "சனி"],
    6: ["sunday", "ravivar", "ravivaar", "raviwar", "itvaar", "itwar", "रविवार", "इतवार", "ஞாயி"],
}
# R-08: Roman Tamil weekdays, only with "kizhamai" ("sanikizhamai", "vellikkizhamai", "sani kilamai"), and
# short Hindi ones, only with "को" ("शनि को सुबह"; "शनि मंदिर" is a temple).
for _day, _stems in {0: ["thingal", "thingat"], 1: ["sevvai", "chevvai"], 2: ["budhan", "pudhan"], 3: ["viyazha", "viyala"],
                     4: ["velli"], 5: ["sani"], 6: ["nyayiru", "nyayitru", "gnayiru", "gnayitru"]}.items():
    _WEEKDAY_WORDS[_day] += [f"{stem}{link} {tail}" for stem in _stems for link in ("", "k")
                             for tail in ("kizhamai", "kilamai", "kelamai")]
for _day, _short in {0: "सोम", 1: "मंगल", 2: "बुध", 4: "शुक्र", 5: "शनि"}.items():
    _WEEKDAY_WORDS[_day].append(f"{_short} को")
_SLOT_WORDS = {
    "morning": ["morning", "mornings", "mrng", "subah", "subha", "subeh", "sube", "savere", "sawere", "सुबह",
                "सवेरे", "காலை", "kaalai",
                "subh", "mornin", "mornng", "morng", "morming", "moring"],  # I-01 typos
    "afternoon": ["afternoon", "afternoons", "madhiyam", "mathiyam", "noon", "post lunch", "after lunch", "dopahar", "dopehar", "dupahar", "dophar", "दोपहर",
                  "aftrnoon", "afternon", "afternun", "aftrnun", "afternoun", "dopaher", "dopehr",  # I-01 typos
                  "மதியம்", "மத்தியானம்", "பிற்பகல்"],
    "evening": ["evening", "evenings", "evng", "eve", "shaam", "sham", "शाम", "மாலை", "சாயங்காலம்", "சாயந்திரம்",
                "evenin", "evning", "evenng", "evning", "eveing", "shaaam",  # I-01 typos
                "maalai", "tonight", "tonite", "night", "nite", "raat", "रात", "ராத்திரி", "இரவு"],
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
_HOUR_WORDS = {"ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5,
               "baarah": 12, "barah": 12, "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5,
               "बारह": 12}
_HOUR_ALT = "|".join(sorted(_HOUR_WORDS, key=len, reverse=True))
_BAJE_RE = re.compile(rf"(?<![\wऀ-ॿ])(\d{{1,2}}|{_HOUR_ALT})(?::\d{{2}})?\s*"
                      r"(?:baje|bje|बजे|மணிக்கு|மணி)")
# Clock ranges: "between 10 and 2", "from 10am to 1pm", "10 se 2 ke beech", "10 से 2 के बीच".
_H = r"(\d{1,2})(?::\d{2})?\s*(am|pm)?"
_RANGE_RES = (
    re.compile(rf"(?<![a-z])(?:between|from|b/w|btw)\s+{_H}\s*(?:and|to|-|till|until)\s*{_H}(?![a-z0-9])"),
    re.compile(rf"(?<![\d:/-]){_H}\s*(?:se|to|से)\s*{_H}\s*(?:baje|bje|बजे)?\s*"
               r"(?:ke\s+beech|ke\s+bich|ke\s+darmiyan|tak|के\s+बीच|तक)"),
)
_COUNT_WORDS = {"one": 1, "two": 2, "three": 3, "ek": 1, "do": 2, "teen": 3, "एक": 1, "दो": 2, "तीन": 3,
                "ஒரு": 1, "ஒன்று": 1, "இரண்டு": 2, "ரெண்டு": 2, "மூன்று": 3}
_COUNT_ALT = "|".join(sorted(_COUNT_WORDS, key=len, reverse=True))
_IN_DAYS_RE = re.compile(
    rf"(?<![\wऀ-ॿ஀-௿])(?:(?:in|after)\s+(\d{{1,2}}|{_COUNT_ALT})\s+days?(?![a-z])"
    rf"|(\d{{1,2}}|{_COUNT_ALT})\s*(?:days?\s+(?:later|after)(?![a-z])"
    r"|(?:din|दिन)\s*(?:ke\s+baad|के\s+बाद|baad|bad|बाद)"
    r"|(?:நாள்|நாட்கள்)\S*\s*(?:கழித்து|கழிச்சு|கழிச்சி|பிறகு)))")
_NEXT_RE = re.compile(r"(?:next|agle|agla|अगले|अगला|அடுத்த)\s*$")
_DATE_KEYWORD_RE = re.compile(r"(?<![a-z])(?:date|dated|on|tareekh|tarikh|tarik|तारीख़?|தேதி)\W{0,3}$")
# Words after an ordinal that make it part of an address, not a day ("2nd floor", "5th cross").
_ORDINAL_UNIT = (r"(?:floor|flr|block|cross|main|street|st|lane|road|rd|sector|phase|stage|avenue|ave"
                 r"|layout|apartment|building|wing|tower|house|gali|marg|time|attempt|try|standard|std|class|grade)")
_ORDINAL_RE = re.compile(rf"(?<![\d/-])(\d{{1,2}})(?:st|nd|rd|th)(?![a-z0-9])(?!\s*{_ORDINAL_UNIT}(?![a-z]))")
_TAREEKH_RE = re.compile(r"(?<![\d/-])(\d{1,2})\s*(?:-?\s*(?:ஆம்|ம்)\s*)?(?:tareekh|tarikh|tarik|तारीख़?|தேதி)")
_XMAS_EVE_RE = re.compile(r"(?<![a-z])(?:christmas|x-?mas)\s+eve(?![a-z])")
# R-08: Christmas as a delivery day ("Christmas ke din", "on Christmas"), never "after Christmas".
_XMAS_RE = re.compile(r"(?<!after )(?<!before )(?:(?<![a-z])(?:(?<=on )(?:christmas|x-?mas)(?:\s+day)?|(?:christmas|x-?mas)\s+(?:day|ke\s+din|ko))"
                      r"(?![a-z])(?!\s+(?:eve|ke\s+baad|se\s+pehle|party)(?![a-z]))|क्रिसमस\s+(?:के\s+दिन|को)(?![ऀ-ॿ])"
                      r"|கிறிஸ்துமஸ்\s*அன்று)")
# Weekday abbreviations ("sat", "mon") and bare ordinals ("3rd") are ordinary words too ("I sat at
# home", "3rd standard"): they count only next to a slot word or after a date preposition.
_WEEKDAY_ABBREV = {"mon", "tue", "tues", "wed", "thu", "thur", "thurs", "fri", "sat"}
_DATE_PREP_RE = re.compile(r"(?<![a-z])(?:on|the|this|next|coming|by|till|until|before|after|from|date)\s+$")
_SLOT_NEXT_RE = re.compile(r"[\s,]*(?:ko\s+|at\s+|in\s+the\s+)?(?=\S)")
# Night words and "eve" are the evening slot only right after a date ("kal raat", "tomorrow night",
# "Wed eve"); "last night", "raat ko phone band tha" and "Christmas eve" are not a slot.
_AFTER_DATE_ONLY = {"night", "nite", "raat", "रात", "ராத்திரி", "இரவு", "eve"}
_AFTER_DATE_GAP = re.compile(r"^\s*(?:at|ko|ki|की|को)?\s*$")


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


def _clock_slot(h24: int) -> str | None:
    """Slot whose SLOT_HOURS range holds the 24h hour, or None (night, early morning)."""
    return next((slot for slot, (lo, hi) in SLOT_HOURS.items() if lo <= h24 < hi), None)


def _ampm_slot(hour: int, ampm: str) -> str | None:
    if not 1 <= hour <= 12:
        return None
    return _clock_slot(hour % 12 + (12 if ampm == "pm" else 0))


def _baje_slot(hour: int, slot_word_near: bool = False) -> str | None:
    """"4 baje": 1..5 and 12 are pm hours. 9..11 alone ("11 baje ke aas paas") is a morning hour
    (9-11 pm is no delivery time); with a slot word nearby the word decides. 6..8 could be either
    ("7 baje" morning or evening), so only a slot word decides."""
    if hour == 12:
        return _clock_slot(12)
    if 1 <= hour <= 5:
        return _clock_slot(hour + 12)
    if 9 <= hour <= 11 and not slot_word_near:
        return _clock_slot(hour)
    return None


def _range_hour(hour: int, ampm: str | None) -> int | None:
    """24h hour of one end of a stated range. Without am/pm: 7..11 am, 12 noon, 1..6 pm."""
    if not 1 <= hour <= 12:
        return None
    if ampm:
        return hour % 12 + (12 if ampm == "pm" else 0)
    return hour if 7 <= hour <= 12 else hour + 12


def _range_slot(start: int, s_ampm: str | None, end: int, e_ampm: str | None) -> str | None:
    """Slot for "between 10 and 2" / "10 se 2 ke beech": the slot that overlaps the range most
    (SLOT_HOURS); a tie goes to the earlier slot (10-14 is morning)."""
    if s_ampm is None and e_ampm is not None and 1 <= start <= 12 and 1 <= end <= 12:
        # "2 to 4pm" shares the meridiem; "10 to 2pm" starts in the morning.
        s_ampm = e_ampm if start % 12 <= end % 12 else "am"
    lo, hi = _range_hour(start, s_ampm), _range_hour(end, e_ampm)
    if lo is None or hi is None:
        return None
    if hi <= lo:
        hi += 12
    if hi - lo >= 12:
        return None
    best, best_overlap = None, 0
    for slot, (a, b) in SLOT_HOURS.items():
        overlap = min(hi, b) - max(lo, a)
        if overlap > best_overlap:
            best, best_overlap = slot, overlap
    return best


def _number(token: str, words: dict) -> int:
    return int(token) if token.isdigit() else words[token]


def _day_of_month(day: int, today: date) -> date | None:
    """Nearest future (today included) date with this day of month."""
    year, month = today.year, today.month
    for _ in range(3):
        try:
            candidate = date(year, month, day)
        except ValueError:
            candidate = None
        if candidate is not None and candidate >= today:
            return candidate
        month, year = (1, year + 1) if month == 12 else (month + 1, year)
    return None


_SLOT_BEFORE_RE = re.compile(rf"(?:{_SLOT_RE.pattern})[\s,]*$")


def _anchored(text: str, start: int, end: int) -> bool:
    """A weekday abbreviation or bare ordinal is a date: after a date preposition, or next to a
    slot word ("on sat", "sat morning", "24th ko dopahar", "evening, 24th")."""
    if _DATE_PREP_RE.search(text[max(0, start - 12):start]) or _SLOT_BEFORE_RE.search(text[max(0, start - 20):start]):
        return True
    gap = _SLOT_NEXT_RE.match(text, end)
    return bool(gap and _SLOT_RE.match(text, gap.end()))


def _date_mentions(text: str, today: date) -> list[tuple[int, int, date]]:
    found = []
    for m in _RELATIVE_RE.finditer(text):
        found.append((m.start(), m.end(), today + timedelta(days=_RELATIVE_KEY[m.lastgroup])))
    for m in _XMAS_EVE_RE.finditer(text):
        found.append((m.start(), m.end(), _nearest_year(24, 12, today)))
    for m in _XMAS_RE.finditer(text):
        found.append((m.start(), m.end(), _nearest_year(25, 12, today)))
    for m in _WEEKDAY_RE.finditer(text):
        if m.group() in _WEEKDAY_ABBREV and not _anchored(text, m.start(), m.end()):
            continue  # "I sat at home"
        offset = (_WEEKDAY_KEY[m.lastgroup] - today.weekday()) % 7
        start = m.start()
        if nxt := _NEXT_RE.search(text[:m.start()]):  # "next Monday" on a Monday is +7
            offset, start = offset + 7, nxt.start()
        found.append((start, m.end(), today + timedelta(days=offset)))
    for m in _IN_DAYS_RE.finditer(text):
        n = _number(m.group(1) or m.group(2), _COUNT_WORDS)
        found.append((m.start(), m.end(), today + timedelta(days=n)))
    spans = []
    for m in _DAY_MONTH_RE.finditer(text):
        spans.append((m.start(), m.end()))
        found.append((m.start(), m.end(), _explicit_date(m.group(1), _MONTH_KEY[m.group(2)], None, today)))
    for m in _MONTH_DAY_RE.finditer(text):
        spans.append((m.start(), m.end()))
        found.append((m.start(), m.end(), _explicit_date(m.group(2), _MONTH_KEY[m.group(1)], None, today)))
    for rx in (_ORDINAL_RE, _TAREEKH_RE):  # "23rd", "23 tareekh": not when part of "23rd Dec"
        for m in rx.finditer(text):
            if rx is _ORDINAL_RE and not _anchored(text, m.start(), m.end()):
                continue  # "3rd standard"
            if not any(s <= m.start() < e for s, e in spans):
                spans.append((m.start(), m.end()))
                found.append((m.start(), m.end(), _day_of_month(int(m.group(1)), today)))
    for m in _NUMERIC_RE.finditer(text):  # Indian order: day/month[/year]
        month = int(m.group(2))
        if not 1 <= month <= 12:
            continue
        d = _explicit_date(m.group(1), month, m.group(3), today)
        keyword = _DATE_KEYWORD_RE.search(text[max(0, m.start() - 15):m.start()])
        in_window = d is not None and 0 <= (d - today).days <= MAX_DAYS_AHEAD
        if d is not None and (in_window or m.group(3) or keyword):  # "flat 12/4" is not a date
            found.append((m.start(), m.end(), d))
    return [(s, e, d) for s, e, d in found if d is not None]


def _slot_mentions(text: str, dates: list[tuple[int, int, date]]) -> list[tuple[int, int, str]]:
    found = [(m.start(), m.end(), _SLOT_KEY[m.lastgroup]) for m in _SLOT_RE.finditer(text)
             if m.group() not in _AFTER_DATE_ONLY
             or any(e <= m.start() and _AFTER_DATE_GAP.match(text[e:m.start()]) for _, e, _ in dates)]
    ranges: list[tuple[int, int]] = []
    for rx in _RANGE_RES:
        for m in rx.finditer(text):
            if any(s < m.end() and m.start() < e for s, e in ranges):
                continue
            if slot := _range_slot(int(m.group(1)), m.group(2), int(m.group(3)), m.group(4)):
                ranges.append((m.start(), m.end()))
                found.append((m.start(), m.end(), slot))
    in_range = lambda m: any(s <= m.start() < e for s, e in ranges)  # noqa: E731
    for m in _CLOCK_RE.finditer(text):
        if not in_range(m) and (slot := _ampm_slot(int(m.group(1)), m.group(2))):
            found.append((m.start(), m.end(), slot))
    word_spans = [(m.start(), m.end()) for m in _SLOT_RE.finditer(text)]
    for m in _BAJE_RE.finditer(text):
        near = any(s < m.end() + 20 and m.start() - 20 < e for s, e in word_spans)
        if not in_range(m) and (slot := _baje_slot(_number(m.group(1), _HOUR_WORDS), near)):
            found.append((m.start(), m.end(), slot))
    return found


@dataclass(frozen=True)
class Mentions:
    """Every date and slot mention in a normalised text, as (start, end, value), sorted by start."""
    text: str  # the normalised (NFC, lowercase) text the spans refer to
    dates: tuple[tuple[int, int, date], ...]
    slots: tuple[tuple[int, int, str], ...]


def normalise(text: str) -> str:
    """The form `find_mentions` matches on: NFC, lowercase."""
    return unicodedata.normalize("NFC", text or "").lower()


def find_mentions(text: str, now: datetime) -> Mentions:
    """All date and slot mentions with their spans in `normalise(text)`."""
    today = ist_today(now)
    norm = normalise(text)
    dates = sorted(_date_mentions(norm, today), key=lambda x: x[0])
    return Mentions(norm, tuple(dates), tuple(sorted(_slot_mentions(norm, dates), key=lambda x: x[0])))


def request_from(dates: list[date], slots: list[str], now: datetime) -> SlotRequest:
    """SlotRequest from mentions in text order: the last date and slot win; several different
    ones set `ambiguous`."""
    today = ist_today(now)
    chosen = dates[-1] if dates else None
    return SlotRequest(
        date=chosen,
        slot=slots[-1] if slots else None,
        day_offset=(chosen - today).days if chosen else None,
        ambiguous=len(set(dates)) > 1 or len(set(slots)) > 1,
    )


def parse_request(text: str, now: datetime) -> SlotRequest:
    """Extract the requested re-attempt date and slot from one customer message."""
    found = find_mentions(text, now)
    return request_from([d for _, _, d in found.dates], [s for _, _, s in found.slots], now)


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
