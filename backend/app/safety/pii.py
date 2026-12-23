"""PII masking for LLM prompts and logs (M6: no phone numbers or addresses in
third-party AI prompts or logs).

Pure functions, no I/O. Exported names:

- ``mask_pii(text, known=None) -> MaskResult``
    Replaces PII with stable placeholders such as ``[PHONE_1]``, ``[NAME_1]``,
    ``[ADDR_1]``, ``[LANDMARK_1]``, ``[PIN_1]``, ``[HOUSE_1]``, ``[EMAIL_1]``,
    ``[NUM_1]``. ``known`` holds the shipment's own values (keys ``name``,
    ``phone``, ``line1``, ``landmark``, ``pincode``; others ignored). Generic
    patterns then catch values the shipment does not know: Indian phone numbers
    (+91, spaced, dashed, leading 0), emails, house/flat/plot numbers
    ("Flat 302", "H.No 12-B", "#45", "B-17", "मकान नंबर 56", "வீடு எண் 23"),
    5-6 digit pincodes (also "560 038"), any other run of >= 3 digits, and runs of number words
    ("nine eight seven ...", 4 or more).
    ``MaskResult.tokens`` maps placeholder -> original text and
    ``MaskResult.restore(s)`` puts the originals back into ``s`` (e.g. into
    values an LLM extracted from the masked text).
- ``known_pii_from_ndr(ndr) -> dict`` builds ``known`` from an NDR payload
    (``customer.name/phone``, ``address.line1/landmark/pincode``).
- ``is_llm_safe(text) -> bool``
    False when ``text`` still contains raw PII, an address placeholder
    (HOUSE/PIN/ADDR/LANDMARK/NUM) or address wording (near, landmark, नगर,
    के पास, அருகில் ...). The LLM fallback must not send such text (R-00 F12).
    Pass the masked text; raw text with PII is reported unsafe as well.
- ``mask_log_text(text) -> str``
    Log-oriented masking: emails -> ``[EMAIL]``, phones -> ``[PHONE]``,
    runs of >= 5 digits -> ``[NUM]``. Digits glued to letters (AWBs such as
    ``DLVSAMPLE100000``, ids) are left readable for ops, and so are UUIDs
    (``conversation=<uuid>``) and tenant fingerprints (``tenant=<hex12>``),
    whatever digits they hold (R-04 F8).
- ``PiiLogFilter`` (``logging.Filter``) masks ``record.msg``, ``record.args``
    (tuple shape kept for uvicorn's access formatter), exception and stack text.
- ``install_log_filter(logger_names=DEFAULT_LOG_TARGETS) -> int``
    Attaches one shared ``PiiLogFilter`` to every HANDLER of the named loggers
    (root + uvicorn by default), idempotently; returns how many handlers were
    newly covered. Handler-level is deliberate: a filter on the root *logger*
    never sees records propagated from child loggers such as ``"tms"``
    (R-00 F11). Call it after logging is configured (app startup).
- ``normalise_phone(phone) -> str``: digits only, +91/0 prefix dropped (last 10).
- ``phone_hmac(tenant, phone, secret) -> str``: HMAC-SHA256 hex digest over
    (tenant, normalised phone); +91/spaces/dashes give the same digest, other
    tenants a different one. Stored attribute only: opt-outs are keyed by
    (tenant, AWB), since sandbox NDRs share one phone. Empty secret -> ValueError.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field

__all__ = [
    "MaskResult",
    "mask_pii",
    "known_pii_from_ndr",
    "is_llm_safe",
    "mask_log_text",
    "PiiLogFilter",
    "install_log_filter",
    "DEFAULT_LOG_TARGETS",
    "normalise_phone",
    "phone_hmac",
]

TOKEN_RE = re.compile(r"\[[A-Z]+_\d+\]")
_ADDRESS_TAGS = ("HOUSE", "PIN", "ADDR", "LANDMARK", "NUM")

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Indian mobile: optional +91 / 0091 / 91 / 0 prefix, 10 digits starting 6-9,
# with spaces, dots or dashes anywhere between digits.
_PHONE_BODY = r"(?:(?:\+|00)\s*91[\s.-]*|91[\s.-]*|0)?[6-9](?:[\s.-]*\d){9}(?!\d)"
_PHONE = re.compile(r"(?<!\d)" + _PHONE_BODY)

_VAL = r"[A-Za-z]?-?\d+[A-Za-z]?(?:\s*[-/]\s*[A-Za-z0-9]+)*"
_HOUSE_PATTERNS = [
    # keyword + number: Flat 302, H.No 12-B, Door No 7/3, Sector 21, Lane 4
    re.compile(
        r"\b(?:flat|house|h\s*\.?\s*no|hno|plot|door|d\s*\.?\s*no|room|apt|apartment|shop"
        r"|block|bldg|building|tower|wing|floor|sector|sec|lane|gali|street|road|rd|cross"
        r"|phase|stage|ward|unit|qtr|quarters?|no|number|num)\b\.?\s*"
        r"(?:no\b\.?|number\b|num\b)?\s*[:#-]?\s*(" + _VAL + r")",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:मकान|घर|फ्लैट|फ़्लैट|प्लॉट|प्लाट|हाउस|कमरा|गली|सेक्टर|ब्लॉक)\s*"
        r"(?:नं\.?|नंबर|नम्बर|संख्या)?\s*[:#-]?\s*(" + _VAL + r")"
    ),
    re.compile(
        r"(?:வீடு|வீட்டு|கதவு|ப்ளாட்|பிளாட்|ஃப்ளாட்|தெரு|அறை)\s*(?:எண்|நம்பர்)?\.?\s*[:#-]?\s*("
        + _VAL + r")"
    ),
    re.compile(r"#\s*(\d+[A-Za-z]?(?:\s*[-/]\s*[A-Za-z0-9]+)*)"),
    # B-17, C-4A
    re.compile(r"\b([A-Za-z]{1,2}\s?-\s?\d{1,4}[A-Za-z]?)\b"),
    # ordinal street numbers: 12th Main, 2nd Cross
    re.compile(
        r"\b(\d{1,3})(?:st|nd|rd|th)\s+(?=(?:cross|main|street|floor|lane|block|stage|phase"
        r"|sector|road|avenue)\b)",
        re.IGNORECASE,
    ),
    # leading number of an address segment: "108, Civil Lines"
    re.compile(r"(?<![\w/.-])(\d{1,4}[A-Za-z]?)(?=\s*,\s*\D)"),
]
_PIN_PATTERNS = [
    re.compile(r"(?<!\d)\d{3}\s\d{3}(?!\d)"),
    re.compile(r"(?<!\d)\d{5,6}(?!\d)"),
]
_NUM = re.compile(r"(?<!\d)\d{3,}(?!\d)")
# R-08 M6: numbers written in words ("nine eight seven six ...", "nau aath saat", "नौ आठ सात", "ஒன்பது
# எட்டு"), digits mixed in. 8 or more in a row is a phone number; 4 to 7 may be a pincode or a house
# number and is withheld from the LLM like one. Shorter runs ("ek do din", "two or three") are left alone.
_NUM_WORD = (
    r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|double|triple"
    r"|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|(?:twen|thir|for|four|fif|six|seven|eigh|nine)ty"
    r"|onn?u|o[nm]badh?u|ettu|e[lz]h?u|aaru|anju|ainthu|naalu|naangu|moon[dr]?r?u|rendu|irandu|poojyam"
    r"|दस|ग्यारह|बारह|तेरह|चौदह|पंद्रह|पन्द्रह|सोलह|सत्रह|अठारह|उन्नीस|बीस|तीस|चालीस|पचास|साठ|सत्तर|अस्सी|नब्बे"
    r"|(?:इक्|बा|ते|चौ|पच्|छब्|सत्ता|अट्ठा)[ईी]?स|उनतीस|(?:इक|ब|तै|चौं|पैं|छत्|सैं|अड़)त्?तीस|बत्तीस|छत्तीस|उनतालीस"
    r"|(?:इक|ब|तै|चौ|पैं|छि|सैं|अड़)(?:ता|या|वा)लीस|उनचास|(?:इक्या|बा|तिर|चौ|पच|छप्|सत्ता|अट्ठा)(?:वन|पन)"
    r"|उनसठ|(?:इक|बा|तिर|चौं|पैं|छिया|सड़|अड़)सठ|उनहत्तर|(?:इक|ब|ति|चौ|पच|छि|सत|अठ)हत्तर|उनासी|उन्यासी"
    r"|(?:इक्या|बया|तिरा|चौरा|पचा|छिया|सत्ता|अट्ठा|नवा)सी|(?:इक्या|बा|तिरा|चौरा|पचा|पंचा|छिया|सत्ता|अट्ठा|निन्या)नवे"
    r"|shoo?nya|ek|do|teen|cha+r|pa+nch|che+|chh?ah?|chhe+|sa+t|a+th|nau"
    r"|शून्य|ज़ीरो|जीरो|एक|दो|तीन|चार|पाँच|पांच|छह|छः|छ|छे|सात|आठ|नौ"
    r"|பூஜ்யம்|பூஜ்ஜியம்|சைபர்|ஒன்று|ஒன்னு|இரண்டு|ரெண்டு|மூன்று|மூணு|நான்கு|நாலு|ஐந்து|அஞ்சு|ஆறு|ஏழு|எட்டு|ஒன்பது)")
_NUM_TOK = rf"(?:{_NUM_WORD}|\d+)"
_NUM_EDGE_L, _NUM_EDGE_R = r"(?<![\w\u0900-\u097F\u0B80-\u0BFF])", r"(?![\w\u0900-\u097F\u0B80-\u0BFF])"


def _spoken(at_least: int) -> re.Pattern:
    sep = r"[\s,.-]+"
    return re.compile(rf"{_NUM_EDGE_L}(?=(?:\d+{sep})*{_NUM_WORD}{_NUM_EDGE_R}){_NUM_TOK}(?:{sep}{_NUM_TOK}){{{at_least - 1},}}{_NUM_EDGE_R}",
                      re.IGNORECASE)


_SPOKEN_PHONE, _SPOKEN_NUM = _spoken(8), _spoken(4)
# "nine eight 76543210": a few words, then the rest in digits.
_SPOKEN_MIXED = re.compile(rf"{_NUM_EDGE_L}{_NUM_WORD}(?:[\s,.-]+{_NUM_TOK})*[\s,.-]+\d{{4,}}{_NUM_EDGE_R}", re.IGNORECASE)

_ADDRESS_CUES_LATIN = re.compile(
    r"\b(?:address|pin\s?code|pin|landmark|near|opp|opposite|behind|nagar|colony|sector"
    r"|apartments?|apts?|society|flat|house\s+no|house\s+number|plot|lane|gali|street"
    r"|road|cross|layout|extension|mohalla|tower|block|floor|h\.?\s?no|door\s+no"
    r"|ke\s+paas|ke\s+pass|ke\s+samne|ke\s+peeche)\b",
    re.IGNORECASE,
)
_ADDRESS_CUES_OTHER = (
    "पता", "पिनकोड", "पिन कोड", "के पास", "के सामने", "के पीछे", "नगर", "कॉलोनी", "मकान",
    "गली", "सेक्टर", "लैंडमार्क", "फ्लैट", "முகவரி", "பின்கோடு", "அருகில்", "எதிரில்",
    "பின்புறம்", "தெரு", "நகர்", "வீட்டு எண்", "வீடு எண்", "லேண்ட்மார்க்",
)


@dataclass
class MaskResult:
    text: str
    tokens: dict[str, str] = field(default_factory=dict)

    def restore(self, s: str) -> str:
        """Put original values back for every placeholder found in ``s``."""
        return TOKEN_RE.sub(lambda m: self.tokens.get(m.group(0), m.group(0)), s)


class _Masker:
    def __init__(self, text: str) -> None:
        self.text = text
        self.tokens: dict[str, str] = {}
        self._by_value: dict[tuple[str, str], str] = {}
        self._counts: dict[str, int] = {}

    def _token(self, tag: str, original: str) -> str:
        digits = re.sub(r"\D", "", original)
        norm = digits if tag in ("PHONE", "PIN") and digits else " ".join(original.casefold().split())
        key = (tag, norm)
        if key not in self._by_value:
            self._counts[tag] = self._counts.get(tag, 0) + 1
            tok = f"[{tag}_{self._counts[tag]}]"
            self._by_value[key] = tok
            self.tokens[tok] = original
        return self._by_value[key]

    def sub(self, pattern: re.Pattern, tag: str) -> None:
        """Replace group 1 (or the whole match) of ``pattern`` outside existing tokens."""
        parts = re.split(r"(\[[A-Z]+_\d+\])", self.text)

        def repl(m: re.Match) -> str:
            g = 1 if m.re.groups else 0
            s, e = m.span(g)
            s0 = m.start(0)
            whole = m.group(0)
            return whole[: s - s0] + self._token(tag, m.group(g)) + whole[e - s0 :]

        for i in range(0, len(parts), 2):
            parts[i] = pattern.sub(repl, parts[i])
        self.text = "".join(parts)


def _literal(value: str, digits: bool = False) -> re.Pattern:
    if digits:
        return re.compile(r"(?<!\d)" + r"[\s.-]?".join(map(re.escape, value)) + r"(?!\d)")
    body = r"\s+".join(re.escape(w) for w in value.split())
    return re.compile(r"(?<!\w)" + body + r"(?!\w)", re.IGNORECASE)


_ANY_DIGIT = re.compile(r"\d")  # str patterns: every Unicode decimal digit (Nd)


def _ascii_digits(text: str) -> str:
    """C-09 (R-00c F7): Devanagari / Tamil / any other decimal digits as ASCII, so the phone, pincode
    and number patterns (`[6-9]`, `\\d{5}`...) also catch "९८७६५ ४३२१०" or "९८ ७६ ५४ ३२ १०". The
    same rule as `app.agent.nlu.ascii_digits` (kept here so the safety layer imports no agent code)."""
    if not text or text.isascii():
        return text or ""
    return _ANY_DIGIT.sub(lambda m: m.group() if m.group().isascii() else str(unicodedata.decimal(m.group())), text)


def _clean(v) -> str:
    return _ascii_digits(str(v).strip()) if v is not None else ""


def mask_pii(text: str, known: Mapping | None = None) -> MaskResult:
    """Mask the shipment's known PII and generic PII patterns in ``text``."""
    m = _Masker(_ascii_digits(text or ""))
    m.sub(_EMAIL, "EMAIL")
    known = known or {}

    line1 = _clean(known.get("line1"))
    landmark = _clean(known.get("landmark"))
    name = _clean(known.get("name"))
    phone = re.sub(r"\D", "", _clean(known.get("phone")))[-10:]
    pincode = re.sub(r"\D", "", _clean(known.get("pincode")))

    if phone:
        m.sub(re.compile(r"(?<!\d)(?:(?:\+|00)\s*91[\s.-]*|91[\s.-]*|0)?"
                         + r"[\s.-]*".join(phone) + r"(?!\d)"), "PHONE")
    if line1:
        m.sub(_literal(line1), "ADDR")
    if landmark:
        m.sub(_literal(landmark), "LANDMARK")
    if name:
        m.sub(_literal(name), "NAME")
    if line1:
        for seg in (s.strip() for s in line1.split(",")):
            if seg.isdigit():
                m.sub(_literal(seg, digits=True), "HOUSE")
            elif len(seg) >= 3:
                m.sub(_literal(seg), "ADDR")
    if name:
        for part in name.split():
            if len(part) >= 2:
                m.sub(_literal(part), "NAME")
    if pincode:
        m.sub(_literal(pincode, digits=True), "PIN")

    m.sub(_SPOKEN_PHONE, "PHONE")
    m.sub(_PHONE, "PHONE")
    m.sub(_SPOKEN_MIXED, "NUM")
    m.sub(_SPOKEN_NUM, "NUM")
    for p in _HOUSE_PATTERNS:
        m.sub(p, "HOUSE")
    for p in _PIN_PATTERNS:
        m.sub(p, "PIN")
    m.sub(_NUM, "NUM")
    return MaskResult(m.text, m.tokens)


def known_pii_from_ndr(ndr: Mapping) -> dict:
    """Known PII of a shipment from an NDR payload (TMS / ndr_events.jsonl shape)."""
    customer = ndr.get("customer") or {}
    address = ndr.get("address") or {}
    return {
        "name": customer.get("name") or ndr.get("name"),
        "phone": customer.get("phone") or ndr.get("phone"),
        "line1": address.get("line1") or ndr.get("line1"),
        "landmark": address.get("landmark") or ndr.get("landmark"),
        "pincode": address.get("pincode") or ndr.get("pincode"),
    }


def is_llm_safe(text: str) -> bool:
    """True only if ``text`` (normally already masked) may go to a third-party LLM."""
    text = _ascii_digits(text or "")
    if mask_pii(text).tokens:  # raw PII still present
        return False
    for tok in TOKEN_RE.findall(text):
        if tok[1:].split("_")[0] in _ADDRESS_TAGS:
            return False
    if _ADDRESS_CUES_LATIN.search(text):
        return False
    return not any(cue in text for cue in _ADDRESS_CUES_OTHER)


def normalise_phone(phone: str) -> str:
    """Digits only, Indian prefix (+91 / 0091 / 91 / 0) dropped: last 10 digits."""
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else digits


def phone_hmac(tenant: str, phone: str, secret: str | bytes) -> str:
    """HMAC-SHA256 hex digest of (tenant, normalised phone). Stored attribute only;
    opt-outs are keyed by (tenant, AWB)."""
    if not secret:
        raise ValueError("phone_hmac needs a non-empty secret")
    key = secret.encode() if isinstance(secret, str) else secret
    msg = f"{tenant}\x00{normalise_phone(phone)}".encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


# ------------------------------------------------------------------ logging

_LOG_PHONE = re.compile(r"(?<![A-Za-z\d])" + _PHONE_BODY)
_LOG_DIGITS = re.compile(r"(?<![A-Za-z\d])\d{5,}(?!\d)")

DEFAULT_LOG_TARGETS = ("", "uvicorn", "uvicorn.error", "uvicorn.access")


# Identifiers that are not PII and must stay readable in logs (R-04 F8): UUIDs (conversation ids)
# and tenant fingerprints written as `tenant=<hex12>` (key_fingerprint, C2.1).
_LOG_KEEP = re.compile(
    r"(?<![0-9A-Za-z-])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![0-9A-Za-z-])"
    r"|(?<![A-Za-z_])tenant[=:]\s?[0-9a-f]{12}(?![0-9A-Za-z])"
)


# A format string that puts an argument right after `tenant=`: render first, then mask, so the
# exemption above sees the key next to its value.
_TENANT_ARG = re.compile(r"(?<![A-Za-z_])tenant[=:]\s?%[sr]")


def _mask_log_piece(text: str) -> str:
    text = _EMAIL.sub("[EMAIL]", text)
    text = _SPOKEN_PHONE.sub("[PHONE]", text)
    text = _LOG_PHONE.sub("[PHONE]", text)
    return _LOG_DIGITS.sub("[NUM]", text)


def mask_log_text(text: str) -> str:
    text = _ascii_digits(text)
    out, pos = [], 0
    for m in _LOG_KEEP.finditer(text):
        out.append(_mask_log_piece(text[pos:m.start()]))
        out.append(m.group())
        pos = m.end()
    out.append(_mask_log_piece(text[pos:]))
    return "".join(out)


def _mask_arg(a):
    return mask_log_text(a) if isinstance(a, str) else a


class PiiLogFilter(logging.Filter):
    """Masks phones, emails and long digit runs in a record; never drops it."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str) and record.args and _TENANT_ARG.search(record.msg):
                record.msg, record.args = mask_log_text(record.getMessage()), None
            if isinstance(record.msg, str):
                record.msg = mask_log_text(record.msg)
            if isinstance(record.args, Mapping):
                record.args = {k: _mask_arg(v) for k, v in record.args.items()}
            elif isinstance(record.args, tuple):
                record.args = tuple(_mask_arg(a) for a in record.args)
            final = record.getMessage()
            masked = mask_log_text(final)
            if masked != final:  # PII hid in a non-str arg: render and mask
                record.msg, record.args = masked, None
        except Exception:
            try:
                rendered = record.getMessage()
            except Exception:
                rendered = str(record.msg)
            record.msg, record.args = mask_log_text(rendered), None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = mask_log_text(record.exc_text)
        if record.stack_info:
            record.stack_info = mask_log_text(record.stack_info)
        return True


_FILTER = PiiLogFilter()


def install_log_filter(logger_names=DEFAULT_LOG_TARGETS) -> int:
    """Attach ``PiiLogFilter`` to every handler of ``logger_names`` (idempotent)."""
    added = 0
    for name in logger_names:
        lg = logging.getLogger(name) if name else logging.getLogger()
        for h in lg.handlers:
            if not any(isinstance(f, PiiLogFilter) for f in h.filters):
                h.addFilter(_FILTER)
                added += 1
    return added
