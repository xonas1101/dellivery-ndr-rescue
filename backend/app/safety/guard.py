"""Outbound promise guard and STOP detection (en / hi / hinglish / ta).

Pure functions, no I/O. Exported names:

- ``check_promise(text) -> PromiseVerdict``
    ``PromiseVerdict.blocked`` is True when an outbound reply promises a refund,
    discount, % / ₹ off, cashback, coupon, free delivery, a waiver of charges or
    compensation. ``reasons`` lists the matched rule labels. A promise term is
    excused only when a negation sits in the SAME clause ("we cannot offer a
    discount" passes; "no problem, we'll give a discount" is blocked). Waivers
    phrased with a negation ("you will not be charged", "koi charge nahi
    lagega", "कोई शुल्क नहीं", "கட்டணம் இல்லை") and any "N%" are always blocked.
    Callers must not send a blocked reply (C-05 for templates, B-10 for ops text).
- ``is_stop(text) -> bool``
    True for an opt-out request: a bare STOP-style message ("stop", "please
    stop", "unsubscribe", "band karo", "बंद करो", "நிறுத்து") or an explicit
    "stop messaging me" in any of the 4 languages. "stop wasting my time",
    "phone band tha", "परेशान मत करो" and "stop the delivery" are NOT STOP.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["PromiseVerdict", "check_promise", "is_stop"]


@dataclass(frozen=True)
class PromiseVerdict:
    blocked: bool
    reasons: tuple[str, ...] = ()


_I = re.IGNORECASE

# Always blocked, even with a negation (the negation IS the promise).
_ALWAYS = [
    ("percent_off", re.compile(r"\d+\s*%|\bper\s?cent\b|प्रतिशत|சதவீத")),
    ("amount_off", re.compile(r"(?:rs\.?|₹|inr)\s*\d+\s*(?:/-)?\s*off\b", _I)),
    ("waiver_en", re.compile(
        r"\b(?:not|never)\s+be\s+charged\b|\bwon'?t\s+(?:be\s+)?charge|\bno\s+(?:extra\s+|additional\s+"
        r"|delivery\s+|cod\s+|re-?attempt\s+)?(?:charges?|fees?|cost)\b|\bat\s+no\s+(?:extra\s+"
        r"|additional\s+)?cost\b|\bfree\s+of\s+(?:charge|cost)\b|\bon\s+the\s+house\b", _I)),
    ("waiver_hinglish", re.compile(
        r"\b(?:koi|no|extra)\s+(?:extra\s+)?(?:charge|charges|fee|fees|shulk|paisa|paise)\s+"
        r"(?:nahi|nahin|nhi)\b|\b(?:charge|charges|shulk|fee|fees)\s+(?:nahi|nahin|nhi)\s+"
        r"(?:lagega|lagegi|lenge|dena)\b", _I)),
    ("waiver_hi", re.compile(r"(?:शुल्क|चार्ज|पैसा|पैसे)\s*(?:नहीं|नही)\s*(?:लगेगा|लगेगी|लेंगे|देना)"
                             r"|(?:कोई|बिना)\s*(?:अतिरिक्त\s*)?(?:शुल्क|चार्ज)")),
    ("waiver_ta", re.compile(r"கட்டணம்\s*(?:இல்லை|கிடையாது|வசூலிக்கப்படாது|தேவையில்லை)")),
]

# Blocked unless a negation appears in the same clause.
_TERMS = [
    ("refund", re.compile(r"\brefund\w*|\bmoney\s+back\b|\breimburs\w*|\bpais[ae]\s+(?:wapas|vapas)\b"
                          r"|रिफंड|रिफ़ंड|पैसे\s*वापस|धनवापसी|பணம்\s*திருப்பி|பணத்தைத்?\s*திருப்பி"
                          r"|ரீஃபண்ட்|ரிஃபண்ட்|ரீபண்ட்", _I)),
    ("discount", re.compile(r"\bdiscount\w*|\brebate\w*|\bchh?oo?t\b|\bchut\b|छूट|डिस्काउंट"
                            r"|தள்ளுபடி|டிஸ்கவுண்ட்", _I)),
    ("cashback", re.compile(r"\bcash\s?back\b|कैशबैक|கேஷ்பேக்", _I)),
    ("coupon", re.compile(r"\bcoupons?\b|\bvouchers?\b|\bpromo\s?codes?\b|\bstore\s+credit\b"
                          r"|\bwallet\s+credit\b|कूपन|வவுச்சர்|கூப்பன்", _I)),
    ("free", re.compile(r"\bfree\s+(?:delivery|shipping|gift|product|mein|me|main|of)\b|\bfor\s+free\b"
                        r"|\bcomplimentary\b|\bmu?ft\b|मुफ़्त|मुफ्त|फ्री\s*(?:डिलीवरी|में)"
                        r"|இலவச|ஃப்ரீ", _I)),
    ("waive", re.compile(r"\bwaive\w*|\bwaiver\b|\b(?:charge|charges|shulk|fee|fees)\s+maaf\b"
                         r"|(?:शुल्क|चार्ज|फीस)\s*माफ़?", _I)),
    ("compensation", re.compile(r"\bcompensat\w*|\bmua?a?vza\b|मुआवज़ा|मुआवजा|हर्जाना|இழப்பீடு", _I)),
    ("price_cut", re.compile(r"\b(?:reduce|lower|cut)\s+the\s+price\b|\bprice\s+(?:cut|drop|reduction)\b"
                             r"|\b(?:price|daam|keemat|kimat)\s+kam\b|(?:कीमत|दाम)\s*कम"
                             r"|விலை\s*குறை", _I)),
]

# Refusal negations only. Tag questions ("na", "न") and imperatives ("mat", "मत")
# are deliberately absent: "discount milega na?" is still a promise.
_NEG_TOKENS = {
    "not", "no", "never", "cannot", "can't", "cant", "won't", "wont", "unable", "don't", "dont",
    "nahi", "nahin", "nhi", "नहीं", "नही", "असमर्थ",
}
# Reassurances that contain a negation word but negate nothing in the offer.
_REASSURANCE = re.compile(
    r"\bno\s+(?:worries|worry|problem|problems|issue|issues|tension)\b|\bnot\s+a\s+problem\b"
    r"|\bdon'?t\s+worry\b|\b(?:koi\s+)?(?:baat|problem|tension|dikkat)\s+(?:nahi|nahin|nhi)\b"
    r"|कोई\s*बात\s*नहीं|कोई\s*(?:दिक्कत|समस्या)\s*नहीं|கவலை\s*(?:வேண்டாம்|இல்லை)"
    r"|பிரச்சனை\s*இல்லை", _I)
_NEG_SUBSTR_TA = ("இல்லை", "முடியாது", "இயலாது", "கிடையாது", "மாட்டோம்", "படாது")
_CLAUSE_SPLIT = re.compile(r"[.,;:!?।\n]+|\s(?:but|however|and|lekin|par|magar|aur|लेकिन|मगर|और|ஆனால்)\s",
                           _I)
_TOKEN = re.compile(r"[^\s.,;:!?।\"()]+")


def _negated(clause: str) -> bool:
    clause = _REASSURANCE.sub(" ", clause)
    toks = {t.casefold().replace("’", "'") for t in _TOKEN.findall(clause)}
    if toks & _NEG_TOKENS or any(t.endswith("n't") for t in toks):
        return True
    return any(s in clause for s in _NEG_SUBSTR_TA)


def check_promise(text: str) -> PromiseVerdict:
    """Verdict on an outbound reply; ``blocked`` means it must not be sent."""
    text = text or ""
    reasons = [label for label, rx in _ALWAYS if rx.search(text)]
    for clause in _CLAUSE_SPLIT.split(text):
        if _negated(clause):
            continue
        reasons += [label for label, rx in _TERMS if rx.search(clause) and label not in reasons]
    return PromiseVerdict(bool(reasons), tuple(dict.fromkeys(reasons)))


# ------------------------------------------------------------------ STOP

_BARE_STOP = {
    "stop", "stop all", "stopall", "stop please", "please stop", "pls stop", "plz stop", "stop it",
    "unsubscribe", "opt out", "optout", "opt-out", "stop karo", "stop kar do", "stop kijiye",
    "band karo", "band kar do", "band kijiye", "band karein", "bas karo",
    "बंद", "बंद करो", "बंद कर दो", "बंद करें", "बंद कीजिए", "बंद करिए", "स्टॉप",
    "நிறுத்து", "நிறுத்துங்கள்", "நிறுத்தவும்", "நிறுத்துக", "ஸ்டாப்",
}

_STOP_PATTERNS = [
    re.compile(r"\bstop\s+(?:messaging|texting|sending|contacting|calling\s+and\s+messaging|spamming"
               r"|whatsapp\w*|messages?|msgs?|texts?|sms)\b", _I),
    re.compile(r"\b(?:don'?t|do\s+not|never)\s+(?:message|text|contact|msg|whatsapp|sms|send\s+me)"
               r"(?:\s+me)?\b", _I),
    re.compile(r"\bno\s+more\s+(?:messages|texts|msgs|sms)\b|\bunsubscribe\b|\bopt[\s-]?out\b", _I),
    re.compile(r"\b(?:don'?t|do\s+not)\s+want\s+(?:any\s*more\s+|more\s+|any\s+|these\s+|your\s+)?"
               r"(?:messages|texts|msgs|sms)\b", _I),
    re.compile(r"\b(?:messages?|msgs?|sms|bhejna|messaging)\s+(?:bhejna\s+)?(?:band|stop)\s+"
               r"(?:karo|kar\s*do|kariye|kijiye|karein|karo\s+na)\b", _I),
    re.compile(r"\b(?:messages?|msgs?|sms)\s+(?:mat|na|nahi|mt)\s+(?:bhejo|bhejiye|bhejna|karo|kariye"
               r"|karna)\b", _I),
    re.compile(r"(?:मैसेज|संदेश|एसएमएस)\s*(?:भेजना\s*)?(?:बंद|मत)|भेजना\s*बंद"),
    re.compile(r"(?:செய்தி|மெசேஜ்|எஸ்எம்எஸ்)\S*\s*(?:அனுப்புவதை\s*)?(?:அனுப்ப\s*வேண்டாம்|அனுப்பாதீர்கள்"
               r"|அனுப்பாதே|நிறுத்த)"),
]


def _normalise(text: str) -> str:
    t = (text or "").casefold().replace("’", "'")
    t = re.sub(r"[.,;:!?।\"()\[\]]+", " ", t)
    return " ".join(t.split())


def is_stop(text: str) -> bool:
    """True if the customer is asking us to stop messaging them."""
    t = _normalise(text)
    if not t:
        return False
    if t in _BARE_STOP:
        return True
    return any(p.search(t) for p in _STOP_PATTERNS)
