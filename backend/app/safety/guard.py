"""Outbound promise guard and STOP detection (en / hi / hinglish / ta).

Pure functions, no I/O. Exported names:

- ``check_promise(text) -> PromiseVerdict``
    ``PromiseVerdict.blocked`` is True when an outbound reply promises a refund,
    discount, % / ₹ off, cashback, coupon, free delivery, a waiver of charges or
    compensation, money back, a credit, "on us" or "you won't have to pay".
    ``reasons`` lists the matched rule labels. Some promises are word-order-free
    pairs within PROXIMITY tokens ("Delivery will be free", "Rs 100 back",
    "पैसा लौटा", "100 ரூபாய் குறைத்து"). A promise term is excused only when a
    refusal negation sits in the same clause AND within PROXIMITY tokens of it,
    not counting "or/any/a/the" ("we cannot offer any discount or refund"
    passes; "no problem, we'll give a discount" is blocked). A negation inside
    a condition ("if you don't cancel", "agar ... nahi karte", "अगर ... नहीं")
    never excuses the offer it is attached to. Waivers
    phrased with a negation ("you will not be charged", "koi charge nahi
    lagega", "कोई शुल्क नहीं", "கட்டணம் இல்லை") and any "N%" are always blocked.
    Callers must not send a blocked reply (C-05 for templates, B-10 for ops text).
- ``is_stop(text) -> bool``
    True for an opt-out request: a bare STOP-style message ("stop", "please
    stop", "unsubscribe", "band karo", "बंद करो", "நிறுத்து") or an explicit
    "stop messaging me" in any of the 4 languages, or a stop verb within 3 tokens
    of a messaging noun ("Stop kardo ye messages", "बंद करो ये सब"), or "message
    nahi chahiye" forms. Polite prefixes ("kripya", "தயவு செய்து") are dropped
    before the bare check. The text is normalised first:
    emoji and symbols are dropped and repeated words collapsed ("Stop stop 🛑").
    "send me" counts only before a messaging noun or at the very end ("don't
    send me messages", "don't send me"; not "don't send me this product" or "do
    not send me COD"). "stop wasting my time", "phone band tha", "परेशान मत करो"
    and "stop the delivery" are NOT STOP.
    A STOP word plus only insults, complaint words, punctuation or fillers, in
    either order, is STOP ("STOP you idiots", "idiots, stop", "बंद करो साले",
    "நிறுத்து நாயே"): abuse never swallows an opt-out. Any other content keeps
    its meaning: "stop wasting my time idiots" and "stop calling the wrong
    number, deliver tomorrow" are NOT STOP (the latter is a re-attempt request,
    and opting out would cancel the delivery the customer just asked for).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Read-only reuse of the abuse lexicon, so "STOP you idiots" and the abuse detector agree on what an
# insult is. nlu does not import this module (no cycle).
from app.agent.nlu import _COMPLAINT, _INSULT

__all__ = ["PromiseVerdict", "check_promise", "is_stop"]


@dataclass(frozen=True)
class PromiseVerdict:
    blocked: bool
    reasons: tuple[str, ...] = ()


_I = re.IGNORECASE

# Always blocked, even with a negation (the negation IS the promise).
_ALWAYS = [
    ("price_offer", re.compile(r"\bspecial\s+price\b|\bpay\b[^.!?]{0,30}\d+\s+instead\s+of\b"
                               r"|\b(?:send|give|pay)\s+(?:you\s+)?back\s+(?:the\s+|your\s+)?(?:rs\.?\s*|₹\s*)?\d{2,}", _I)),
    ("percent_off", re.compile(r"\d+\s*%|\bper\s?cent\b|प्रतिशत|சதவீத")),
    ("amount_off", re.compile(r"(?:rs\.?|₹|inr)\s*\d+\s*(?:/-)?\s*off\b", _I)),
    ("waiver_en", re.compile(
        r"\b(?:not|never)\s+be\s+charged\b|\bwon'?t\s+(?:be\s+)?charge|\bno\s+(?:extra\s+|additional\s+"
        r"|delivery\s+|cod\s+|re-?attempt\s+)?(?:charges?|fees?|cost)\b|\bat\s+no\s+(?:extra\s+"
        r"|additional\s+)?cost\b|\bfree\s+of\s+(?:charge|cost)\b|\bon\s+the\s+house\b", _I)),
    ("waiver_hinglish", re.compile(
        r"\b(?:koi|no|extra)\s+(?:extra\s+)?(?:charge|charges|fee|fees|shulk|paisa|paise)\s+"
        r"(?:nahi|nahin|nhi)\b|\b(?:charge|charges|shulk|fee|fees|paisa|paise)\s+(?:nahi|nahin|nhi)\s+"
        r"(?:lagega|lagegi|lenge|dena|dene)\b", _I)),
    ("waiver_hi", re.compile(r"(?:शुल्क|चार्ज|पैसा|पैसे)\s*(?:नहीं|नही)\s*(?:लगेगा|लगेगी|लेंगे|देना)"
                             r"|(?:कोई|बिना)\s*(?:अतिरिक्त\s*)?(?:शुल्क|चार्ज)")),
    ("waiver_ta", re.compile(r"கட்டணம்\s*(?:இல்லை|கிடையாது|வசூலிக்கப்படாது|தேவையில்லை)"
                             r"|வசூலிக்க\s*(?:மாட்டோம்|மாட்டார்கள்|மாட்டோம|வேண்டாம்)|செலுத்த\s*(?:வேண்டாம்|தேவையில்லை)")),
    ("on_us", re.compile(r"\b(?:is|are|be|it'?s|that'?s)\s+on\s+us\b|\bon\s+the\s+company\b", _I)),
    ("no_pay_en", re.compile(
        r"\b(?:won'?t|will\s+not|don'?t|do\s+not|doesn'?t|does\s+not|need\s+not|needn'?t|no\s+need\s+to)"
        r"\s+(?:have\s+to\s+|need\s+to\s+|be\s+asked\s+to\s+)?pay\b", _I)),
]

# Blocked unless a refusal negation sits within PROXIMITY tokens of the term, in the same clause.
_TERMS = [
    ("refund", re.compile(r"\brefund\w*|\bmoney\s+back\b|\breimburs\w*|\bpais[ae]\s+(?:wapas|vapas)\b"
                          r"|रिफंड|रिफ़ंड|पैसे\s*वापस|धनवापसी|பணம்\s*திருப்பி|பணத்தைத்?\s*திருப்பி"
                          r"|ரீஃபண்ட்|ரிஃபண்ட்|ரீபண்ட்", _I)),
    ("discount", re.compile(r"\bdiscount\w*|\brebate\w*|\bchh?oo?t\b|\bchut\b|छूट|डिस्काउंट"
                            r"|தள்ளுபடி|டிஸ்கவுண்ட்|\b\d+\s*(?:/-)?\s*off\b", _I)),
    ("cashback", re.compile(r"\bcash\s?back\b|कैशबैक|கேஷ்பேக்", _I)),
    ("coupon", re.compile(r"\bcoupons?\b|\bvouchers?\b|\bpromo\s?codes?\b|\bstore\s+credit\b"
                          r"|\bwallet\s+credit\b|कूपन|வவுச்சர்|கூப்பன்", _I)),
    ("free", re.compile(r"\bfree\s+(?:delivery|shipping|gift|product|mein|me|main|of|for\s+you)\b|\bfor\s+free\b"
                        r"|\bmake\s+(?:it|this|the\s+delivery)\s+free\b"
                        r"|\bcomplimentary\b|\bmu?ft\b|मुफ़्त|मुफ्त|फ्री\s*(?:डिलीवरी|में)"
                        r"|இலவச|ஃப்ரீ", _I)),
    # R-05 L3: "COD charges maafi", "charge maaf ho jayega", "maaf kar denge charges". "maaf kijiye"
    # (sorry) is never blocked: a maaf-word counts only next to a charge / fee / COD word, and before
    # one only in its waiver form ("maaf kar denge", "maaf ho jayega").
    ("waive", re.compile(r"\bwaive\w*|\bwaiver\b"
                         r"|\b(?:cod|charge|charges|shulk|fee|fees)\s+(?:\w+\s+)?(?:maaf|maafi|maf|mafi)\b"
                         r"|\b(?:maaf|maafi|maf|mafi)\s+(?:kar\s+(?:de|di|do)\w*|ho\s+ja\w*)\s+(?:\w+\s+){0,2}?"
                         r"(?:cod|charge|charges|shulk|fee|fees)\b"
                         r"|(?:शुल्क|चार्ज|फीस)\s*माफ़?"
                         r"|माफ़?\s*(?:कर\s*(?:दे|दि|दी)\S*|हो\s*जा\S*)\s+(?:\S+\s+){0,2}?(?:शुल्क|चार्ज|फीस)", _I)),
    ("compensation", re.compile(r"\bcompensat\w*|\bmua?a?vza\b|मुआवज़ा|मुआवजा|हर्जाना|இழப்பீடு", _I)),
    ("price_cut", re.compile(r"\b(?:reduce|lower|cut)\s+the\s+price\b|\bprice\s+(?:cut|drop|reduction)\b"
                             r"|\b(?:price|daam|keemat|kimat)\s+kam\b|(?:कीमत|दाम)\s*कम"
                             r"|விலை\s*குறை", _I)),
]

# Word-order-free promises: two token classes within PROXIMITY tokens of each other, in either
# order ("Delivery will be free", "free re-delivery", "We'll give you Rs 100 back"). Amounts
# ("₹100", "Rs. 50", "100 rupaye", "100 ரூபாய்") are folded into one token, "<amt>", first.
PROXIMITY = 3
_AMOUNT = re.compile(
    r"(?:₹|\brs\.?|\binr)\s*\d[\d,]*(?:\.\d+)?|\b\d[\d,]*\s*(?:rupees?|rupaye|rupaiye|rupaya|rupay|rupye|rupiye|rs\b|inr\b)"
    r"|\d[\d,]*\s*(?:रुपये|रुपए|रुपया|रुपयों)|\d[\d,]*\s*ரூபா\S*", _I)
_TA = "[஀-௿]*"  # Tamil suffixes (இலவசம், டெலிவரிக்கு)
_PAIRS = [
    ("free_delivery",
     re.compile(r"free|फ्री|फ़्री|मुफ्त|मुफ़्त|இலவச" + _TA + r"|ஃப்ரீ", _I),
     re.compile(r"(?:re-?)?deliver\w*|shipping|charges?|fees?|cod|डिलीवरी|शिपिंग|चार्ज|शुल्क"
                r"|டெலிவரி|கட்டண" + _TA, _I)),
    ("money_back",
     re.compile(r"money|<amt>|pais[ae]|पैसा|पैसे|पैसों|रकम|பணம்|பணத்த" + _TA + r"|காச" + _TA, _I),
     re.compile(r"back|return\w*|wapas|vapas|lauta\w*|वापस|लौटा\w*|लौटाए\w*|திரும்ப" + _TA + r"|திருப்பி" + _TA, _I)),
    # "We will return your full amount", "poora amount lauta denge". No bare "back": "come back for the
    # amount" is about the courier.
    ("amount_return",
     re.compile(r"amount|rakam|raqam|राशि|रकम|अमाउंट|தொகை" + _TA, _I),
     re.compile(r"return(?:ed|ing)?|wapas|vapas|lauta\w*|वापस|लौटा\w*|திரும்ப" + _TA + r"|திருப்பி" + _TA, _I)),
    ("cancel_fee",
     re.compile(r"cancel(?:led|ling|ed|ing)?|remove[ds]?|removing|drop(?:ped)?|hata\w*|रद्द|कैंसल|हटा\w*|ரத்து", _I),
     re.compile(r"fees?|charges?|shulk|शुल्क|चार्ज|फीस|கட்டண" + _TA, _I)),
    ("amount_less",
     re.compile(r"<amt>", _I),
     re.compile(r"kam|less|off|कम|குறை" + _TA + r"|குறைச்சு", _I)),
    ("credit",
     re.compile(r"credit\w*|क्रेडिट|கிரெடிட்" + _TA, _I),
     re.compile(r"<amt>|wallet|account|वॉलेट|खाते|வாலட்" + _TA, _I)),
]

# "free" about a person ("Are you free for delivery?", "I'm free", "feel free") offers nothing.
_FREE_PERSON = re.compile(r"(?:^|\s)(?:are\s+you|you\s+are|you'?re|i'?m|i\s+am|feel)$")

# Refusal negations only. Tag questions ("na", "न") and imperatives ("mat", "मत")
# are deliberately absent: "discount milega na?" is still a promise.
_NEG_TOKENS = {
    "not", "no", "never", "cannot", "can't", "cant", "won't", "wont", "unable", "don't", "dont",
    "nahi", "nahin", "nhi", "नहीं", "नही", "असमर्थ",
}
# Tokens that do not count toward the negation distance: coordinators and determiners
# ("cannot offer any discount or refund" negates both terms).
_SKIP_TOKENS = {"or", "and", "nor", "any", "a", "an", "the", "ya", "aur", "koi", "ek", "या", "और",
                "कोई", "अथवा", "அல்லது", "மற்றும்", "எந்த"}
# Reassurances that contain a negation word but negate nothing in the offer.
_REASSURANCE = re.compile(
    r"\bno\s+(?:worries|worry|problem|problems|issue|issues|tension)\b|\bnot\s+a\s+problem\b"
    r"|\bdon'?t\s+worry\b|\b(?:koi\s+)?(?:baat|problem|tension|dikkat)\s+(?:nahi|nahin|nhi)\b"
    r"|कोई\s*बात\s*नहीं|कोई\s*(?:दिक्कत|समस्या)\s*नहीं|கவலை\s*(?:வேண்டாம்|இல்லை)"
    r"|பிரச்சனை\s*இல்லை", _I)
_NEG_SUBSTR_TA = ("இல்லை", "முடியாது", "இயலாது", "கிடையாது", "மாட்டோம்", "படாது")
_CLAUSE_SPLIT = re.compile(r"[.,;:!?।\n]+|\s(?:but|however|and|lekin|par|magar|aur|लेकिन|मगर|और|ஆனால்)\s",
                           _I)
# A condition ("if you don't cancel", "agar aap cancel nahi karte") does not negate the offer it is
# attached to: its words are masked before the negation check. It ends at "to/then/तो" or the clause.
_CONDITION = re.compile(r"(?<![^\s])(?:if|unless|agar|agr|yadi|अगर|यदि|जब\s+तक)(?![^\s]).*?"
                        r"(?=(?<![^\s])(?:to|then|toh|तो)(?![^\s])|$)", _I)
_TOKEN = re.compile(r"[^\s.,;:!?।\"()]+")


def _tokens(clause: str) -> list[tuple[int, int, str]]:
    """(start, end, token) for one clause; each amount ("Rs 100", "₹50") is one "<amt>" token."""
    amounts = [(m.start(), m.end()) for m in _AMOUNT.finditer(clause)]
    out: list[tuple[int, int, str]] = []
    used: set[int] = set()
    for m in _TOKEN.finditer(clause):
        span = next((k for k, (s, e) in enumerate(amounts) if s < m.end() and m.start() < e), None)
        if span is None:
            out.append((m.start(), m.end(), m.group().casefold().replace("’", "'")))
        elif span not in used:
            used.add(span)
            out.append((amounts[span][0], amounts[span][1], "<amt>"))
    return out


def _is_neg(tok: str) -> bool:
    return tok in _NEG_TOKENS or tok.endswith("n't") or any(s in tok for s in _NEG_SUBSTR_TA)


def _excused(toks, negs: list[int], hit: set[int], term_idx: set[int]) -> bool:
    """True if a negation sits within PROXIMITY tokens of a hit (skip-words and other promise
    tokens do not count toward the distance)."""
    for n in negs:
        for h in hit:
            lo, hi = sorted((n, h))
            between = [j for j in range(lo + 1, hi) if toks[j][2] not in _SKIP_TOKENS and j not in term_idx]
            if len(between) < PROXIMITY:
                return True
    return False


def _token_is(rx: re.Pattern, tok: str) -> bool:
    """Whole-token match; Devanagari/Tamil tokens may carry a suffix (இலவசம், டெலிவரிக்கு)."""
    return bool(rx.fullmatch(tok) or (not tok.isascii() and rx.match(tok)))


def _index_at(toks, pos: int) -> int:
    for i, (s, e, _) in enumerate(toks):
        if pos < e:
            return i
    return len(toks) - 1


def check_promise(text: str) -> PromiseVerdict:
    """Verdict on an outbound reply; ``blocked`` means it must not be sent."""
    text = text or ""
    reasons = [label for label, rx in _ALWAYS if rx.search(text)]
    for raw in _CLAUSE_SPLIT.split(text):
        clause = _REASSURANCE.sub(lambda m: " " * len(m.group()), raw)
        toks = _tokens(clause)
        if not toks:
            continue
        conditions = [(m.start(), m.end()) for m in _CONDITION.finditer(clause) if m.group().strip()]
        negs = [i for i, (s, _, t) in enumerate(toks)
                if _is_neg(t) and not any(cs <= s < ce for cs, ce in conditions)]
        hits: list[tuple[str, set[int]]] = []
        for label, rx in _TERMS:
            hits += [(label, {_index_at(toks, m.start())}) for m in rx.finditer(clause)]
        for label, rx_a, rx_b in _PAIRS:
            a = [i for i, (_, _, t) in enumerate(toks) if _token_is(rx_a, t) and not (
                label == "free_delivery" and _FREE_PERSON.search(" ".join(x for _, _, x in toks[max(0, i - 2):i])))]
            b = [i for i, (_, _, t) in enumerate(toks) if _token_is(rx_b, t)]
            hits += [(label, {i, j}) for i in a for j in b if i != j and abs(i - j) <= PROXIMITY]
        term_idx = set().union(*(h for _, h in hits)) if hits else set()
        for label, idx in hits:
            if label not in reasons and not _excused(toks, negs, idx, term_idx):
                reasons.append(label)
    return PromiseVerdict(bool(reasons), tuple(dict.fromkeys(reasons)))


# ------------------------------------------------------------------ STOP

_BARE_STOP = {
    "stop", "stop all", "stopall", "stop please", "please stop", "pls stop", "plz stop", "stop it",
    "stop now", "stop pls", "stop plz", "pls stop it", "please stop it",
    "unsubscribe", "opt out", "optout", "opt-out", "stop karo", "stop kar do", "stop kijiye",
    "band karo", "band kar do", "band kijiye", "band karein", "bas karo",
    "बंद", "बंद करो", "बंद कर दो", "बंद करें", "बंद कीजिए", "बंद करिए", "स्टॉप",
    "நிறுத்து", "நிறுத்துங்கள்", "நிறுத்துங்க", "நிறுத்தவும்", "நிறுத்துக", "நிறுத்துங்கப்பா",
    "ஸ்டாப்",
    "stop bhejna", "bhejna stop karo", "unsub", "stop kar", "band kar", "स्टॉप करो", "स्टॉप कर दो", "स्टॉप कीजिए", "स्टॉप करें", "बंद कर", "बंद कर दीजिए", "बंद कर दीजिये",
    "ஸ்டாப் பண்ணுங்க", "ஸ்டாப் பண்ணுங்கள்", "ஸ்டாப் பண்ணு",
    "stop this", "stop sending", "stop karein", "stop kariye", "stop करो", "stop कर दो", "stop कीजिए", "stop करें",
    "stop pannunga", "stop pannu", "stop பண்ணுங்க", "dnd", "do not disturb", "do not disturb me",
    # C-fix6: romanised Tamil.
    "niruthu", "nirutthu", "niruthunga", "nirutthunga", "niruthungal", "nirutthungal",
}

# Messaging nouns and verbs, including chat spellings ("msging", "msgs", "txt").
_MSG_EN = r"(?:messages?|msgs?|msges|texts?|txts?|sms|smses|whatsapps?)"
_MSGING_EN = (r"(?:messaging|msging|msgng|msg'ing|messeging|texting|txting|sending|contacting"
              r"|calling\s+and\s+messaging|spamming|whatsapp\w*|pinging)")
_MSG_HI = r"(?:मैसेज|मेसेज|संदेश|एसएमएस|मेसज)"
_MSG_TA = r"(?:செய்தி|மெசேஜ்|மெசேஜ|எஸ்எம்எஸ்)"

_STOP_PATTERNS = [
    # Not "stop sending the same boy" / "stop sending it to my old address": there an object other than messages follows.
    re.compile(rf"\bstop\s+(?:{_MSGING_EN}|{_MSG_EN})\b"
               rf"(?<!\bstop\ssending(?=\s(?:it|him|her|the|that|my(?!\s(?:number|no|phone|details|data|info))|your)\s(?!.*\b{_MSG_EN}\b)))", _I),
    # "send me" only with a messaging noun after it or at the very end ("don't send me", but not
    # "don't send me this product" / "do not send me COD").
    re.compile(rf"\b(?:don'?t|do\s+not|never|pls\s+don'?t)\s+(?:message|text|contact|msg|whatsapp|sms|ping)"
               rf"(?:\s+me)?\b|\b(?:don'?t|do\s+not|never)\s+send\s+(?:me\s+)?(?:any\s*more\s+|more\s+|any\s+)?"
               rf"{_MSG_EN}\b|\b(?:don'?t|do\s+not|never)\s+send\s+me$", _I),
    re.compile(rf"\bno\s+more\s+{_MSG_EN}\b|\bunsubscribe\b|\bopt[\s-]?out\b", _I),
    re.compile(rf"\b(?:don'?t|do\s+not)\s+want\s+(?:any\s*more\s+|more\s+|any\s+|these\s+|your\s+)?"
               rf"{_MSG_EN}\b", _I),
    re.compile(r"\bremove\s+(?:me|my\s+(?:number|no|phone(?:\s+number)?))\s+from\s+(?:your\s+|ur\s+|yr\s+|the\s+|this\s+)?"
               r"(?:list|contacts?|database|mailing\s+list|messages|whatsapp)\b|\bleave\s+me\s+alone\b", _I),
    re.compile(rf"\b(?:{_MSG_EN}|bhejna|messaging)\s+(?:bhejna\s+)?(?:band|stop)\s+"
               r"(?:karo|kar\s*do|kariye|kijiye|karein|karo\s+na)\b", _I),
    re.compile(rf"\b{_MSG_EN}\s+(?:mat|na|nahi|mt)\s+(?:bhejo|bhejiye|bhejna|bhejein|karo|kariye"
               r"|karna|karein)\b", _I),
    # R-08 B1: "take me off your list", "opt me out", "remove me from this", "mat karo message",
    # "message panna vendam".
    re.compile(r"\btake\s+me\s+off\s+(?:your|ur|yr|the|this)\s+(?:list|database|messages)\b"
               r"|\bopt\s+me\s+out\b(?!\s+of\s+(?:the\s+)?(?:cod|cash|online|prepaid|payment|delivery|return)\b(?!\s+(?:messages?|msgs?|texts?|updates?)))"
               r"|\bremove\s+me\s+from\s+this(?:\s+(?:chat|group|thread|list))?$", _I),
    # R-08 round 2 B2. "pareshan mat karo" alone is a complaint (the gold set closes politely); with the
    # messages named it is a request to stop them.
    # Not "pareshan mat ho" (don't worry) and not "message kar dena" (please do message).
    re.compile(rf"(?:\bpareshan|परेशान)\s+(?:mat|na|मत|न)\s+(?!ho|हो)\S+.*(?:\b{_MSG_EN}\b(?!\s+kar\s*(?:de|do))|{_MSG_HI}(?!\s*कर\s*(?:दे|दो)))"
               rf"|(?:\b{_MSG_EN}\b(?!\s+kar\s*(?:de|do))|{_MSG_HI}(?!\s*कर\s*(?:दे|दो))).*(?:\bpareshan|परेशान)\s+(?:mat|na|मत|न)(?!\S)(?!\s*(?:ho|हो))", _I),
    re.compile(rf"\b{_MSG_EN}\s+(?:anupp?a|panna|pannaa)(?:dh?|th?)(?:ee|i|e)?(?:nga|ngo|ngal|nge)\w*", _I),
    re.compile(rf"\b(?:mat|na)\s+(?:karo|bhejo|kariye|bhejiye)\s+{_MSG_EN}\b"
               rf"|\b{_MSG_EN}\s+(?:panna|anuppa)\s*(?:vendaa?m|venaa?m)\b", _I),
    # Hindi: "मैसेज मत भेजो", "संदेश न भेजें", "मैसेज भेजना बंद करो".
    re.compile(rf"{_MSG_HI}\s*(?:भेजना\s*)?(?:बंद|मत(?![\u0900-\u097F])|न(?![\u0900-\u097F])\s*(?:भेज|कर))"
               r"|भेजना\s*बंद"),
    # Tamil: "மெசேஜ் அனுப்பாதீங்க", "மெசேஜ் பண்ணாதீங்க", "செய்தி அனுப்ப வேண்டாம்", "...நிறுத்துங்க".
    re.compile(rf"{_MSG_TA}\S*\s*(?:அனுப்புவதை\s*)?(?:அனுப்ப\s*வேண்டாம்|பண்ண\s*வேண்டாம்|அனுப்பாத\S*"
               r"|பண்ணாத\S*|செய்யாத\S*|நிறுத்த\S*)"),
]

# A stop verb and a messaging noun ("ye sab" = all this) within 3 tokens, in either order:
# "Stop kardo ye messages", "रोक दो ये मैसेज", "ये सब बंद कीजिए". Not "bus stop", "stop by" or a
# state ("phone band tha", "dukaan band hai").
_STOP_VERB = (r"(?:(?<!bus\s)(?<!\S)stop(?!\S)(?!\s+by(?!\S))|(?<!\S)band\s+(?:kar\S*|kijiye|kariye)"
              r"|(?<!\S)rok\s+(?:do|dijiye|dein|dena|lo)(?!\S)|(?<!\S)बंद\s*(?:कर\S*|कीजिए)"
              r"|(?<!\S)रोक\s*(?:दो|दीजिए|दें|दे)(?!\S)|(?<!\S)நிறுத்து\S*)")
_STOP_NOUN = rf"(?:(?<!\S)(?:{_MSG_EN}|{_MSG_HI})\S*|{_MSG_TA}\S*|(?<!\S)(?:ye|yeh|ये)\s+(?:sab|सब)(?!\S))"
_STOP_PATTERNS += [
    re.compile(rf"{_STOP_VERB}(?:\s+\S+){{0,2}}?\s+{_STOP_NOUN}|{_STOP_NOUN}(?:\s+\S+){{0,2}}?\s+{_STOP_VERB}", _I),
    # "mujhe aur message nahi chahiye", "मैसेज नहीं चाहिए", "இனி எனக்கு செய்தி வேண்டாம்".
    re.compile(rf"(?<!\S)(?:{_MSG_EN}|{_MSG_HI})\s+(?:\S+\s+)?(?:nahi|nahin|nhi|nai|नहीं|नही)\s+"
               rf"(?:chahiye|chaiye|चाहिए)|{_MSG_TA}\S*\s+(?:\S+\s+)?(?:வேண்டாம்|வேணாம்)", _I),
]
# Polite prefixes dropped before the bare-STOP check: "kripya band karo", "தயவு செய்து நிறுத்துங்கள்".
_POLITE = re.compile(r"^(?:please|pls|plz|kindly|kripya|krupya|कृपया|தயவு\s*செய்து)\s+")

# Emoji, pictographs and other symbols carry no words: "stop 🛑" is "stop".
_NON_WORD = re.compile(r"[^\w\s'\-\u0900-\u097F\u0B80-\u0BFF]+")


# Chat spellings of the verbs: "msg band kro", "mt bhejo", "stop krdo".
_RESPELL = {"kro": "karo", "krdo": "kar do", "kr": "kar", "krna": "karna", "krne": "karne", "mt": "mat", "bnd": "band", "bhjo": "bhejo"}


def _normalise(text: str) -> str:
    t = (text or "").casefold().replace("’", "'").replace("\ufe0f", "").replace("\u200d", "")
    t = _NON_WORD.sub(" ", t)
    t = t.replace("_", " ")
    tokens: list[str] = []
    for tok in " ".join(_RESPELL.get(w, w) for w in t.split()).split():  # collapse repeats: "stop stop stop" -> "stop"
        if not tokens or tokens[-1] != tok:
            tokens.append(tok)
    return " ".join(tokens)


# Insults and complaint words (from the nlu abuse lexicon); a Tamil match runs to the end of its word
# ("முட்டாள்களே", "நாயே").
_INSULT_W = re.compile(rf"(?:{_INSULT.pattern})[\u0B80-\u0BFF]*")
_ABUSIVE = re.compile(rf"(?:{_INSULT.pattern}|{_COMPLAINT.pattern})[\u0B80-\u0BFF]*")
# Words that carry no request of their own next to a STOP word and an insult ("STOP you idiots",
# "band karo yaar", "घटिया लोग", "நிறுத்துங்க டா"). "bas" is absent: "bas karo" is itself a STOP.
_FILLERS = {
    "you", "u", "ur", "your", "ya", "yall", "y'all", "people", "guys", "all", "now", "already", "again",
    "just", "man", "dude", "ok", "okay", "pls", "plz", "please", "are", "r", "bunch", "of", "such",
    "yaar", "yar", "bhai", "re", "ji", "na", "log", "logon", "tum", "aap", "sab", "ab", "abhi",
    "तुम", "आप", "लोग", "लोगों", "सब", "अब", "अभी", "यार", "रे", "ना", "जी",
    "டா", "டி", "ப்பா", "பா", "நீ", "நீங்க", "நீங்கள்", "எல்லாம்", "இப்போ", "இப்போது", "da", "di", "pa",
}


def _covered(rx: re.Pattern, t: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in rx.finditer(t) if m.group().strip()]


def _stop_with_insults(t: str) -> bool:
    """True if ``t`` (normalised) is a bare STOP once insults, complaint words and fillers are removed,
    and at least one insult or complaint word was actually there.

    Before the STOP word a complaint word alone is the verb's object, not a vocative: "बकवास बंद करो" /
    "bakwas band karo" is "stop this nonsense" (abuse, no opt-out). It counts there only next to an insult
    ("bloody idiots, stop")."""
    t = unicodedata.normalize("NFC", t)
    abusive = _covered(_ABUSIVE, t)
    if not abusive:
        return False
    insults = _covered(_INSULT_W, t)
    prefix_abusive = prefix_insult = False
    for m in re.finditer(r"\S+", t):
        s, e = m.span()
        if any(a < e and s < b for a, b in insults):
            prefix_insult = True
        elif any(a < e and s < b for a, b in abusive):
            prefix_abusive = True
        elif m.group() not in _FILLERS:
            break  # the first real word (the STOP word) ends the prefix
    if prefix_abusive and not prefix_insult:
        return False
    tokens = [tok for tok in _ABUSIVE.sub(" ", t).split() if tok not in _FILLERS]
    rest = _normalise(" ".join(tokens))
    while _POLITE.match(rest):
        rest = _POLITE.sub("", rest, count=1)
    return rest in _BARE_STOP


# R-04b F4: greetings, honorifics and fillers around a bare STOP ("hello, stop", "namaste, band karo",
# "வணக்கம், நிறுத்து", "சார், நிறுத்துங்கள்", "நிறுத்து please") do not hide it. Only a leading run of
# them and a trailing "please" / "ji" / "sir" are dropped; anything else keeps its meaning ("please
# don't stop delivery" is not STOP).
_LEAD_COURTESY = re.compile(
    r"^(?:hello+|hi+|hey|hii+|namaste|namaskar|vanakkam|good\s+(?:morning|afternoon|evening|night|day)"
    r"|sir|madam|mam|maam|ji|bhai|bhaiya|boss|please|pls|plz|kindly|kripya|krupya|dear|ok|okay"
    r"|नमस्ते|नमस्कार|सर|जी|भैया|भाई|कृपया|வணக்கம்|காலை\s+வணக்கம்|மாலை\s+வணக்கம்|சார்|மேடம்|தயவு\s*செய்து)\s+")
_TAIL_COURTESY = re.compile(r"\s+(?:please|pls|plz|ji|sir|madam|now|जी|सर|சார்|ப்ளீஸ்)$")


def _bare_core(t: str) -> str:
    for _ in range(8):
        stripped = _TAIL_COURTESY.sub("", _LEAD_COURTESY.sub("", t, count=1), count=1)
        if stripped == t:
            break
        t = stripped
    return t


# R-08 B1: a STOP is still a STOP with other words around it. Three rules, all on top of the ones above:
# 1. one clause of the message is a bare STOP once fillers are dropped ("STOP bhai, bahut ho gaya",
#    "Stop. Not interested.", "tomorrow evening. STOP");
# 2. "I said stop";
# 3. the keyword in capitals in an otherwise normal sentence, first or last ("STOP cancel it",
#    "tomorrow evening STOP"), unless it is about something else ("STOP the return", "near the bus STOP").
# Round 2 B1: "stop" is also "hold on": "wait, stop. I want it on friday". When a request follows it, only the
# keyword itself, STOP in capitals as its own clause, is an opt-out; the request is handled otherwise.
_STOP_CLAUSE = re.compile(r"[.,;:!?।\n…—–]+|\s-\s")
_CLAUSE_FILLERS = _FILLERS | {
    "bhaiya", "sir", "madam", "bro", "enough", "bas", "bohot", "bahut", "ho", "gaya", "right", "immediately", "everything",
    "can", "could", "will", "would", "podhum", "pothum", "podum", "idhellam", "ithellam", "ye", "yeh", "ये", "यह", "இதெல்லாம்",
    "प्लीज़", "प्लीज़", "भाई", "भैया", "सर", "बस", "बहुत", "हो", "गया", "प्लीज", "ஐயா", "அண்ணா", "சார்", "போதும்", "ப்ளீஸ்",
}
_BUS_STOP = re.compile(r"(?:^|\s)(?:bus|bas|बस)\s+(?:stop|स्टॉप)(?:\s|$)")
# "बंद" alone in a clause is also "closed" ("दुकान, बंद"), so it counts only as the whole message.
_CLAUSE_STOP = _BARE_STOP - {"बंद"}
_SAID_STOP = re.compile(r"\b(?:i|we)\s+(?:already\s+)?(?:said|say|told\s+you(?:\s+to)?)\s+(?:to\s+)?stop$")
_CAPS_OBJECT = re.compile(
    r"\s+(?:ke|ki|ka|ko|pe|par|se|the|my|that|these|those|return\w*|rto|order\w*|deliver\w*|courier|at|by|near|in|on|for|n|and|wasting|calling|asking|lying"
    r"|making|being|coming|trying|telling|talking)\b", _I)
_CAPS_PLACE = re.compile(r"\b(?:bus|bas|metro|tram|auto|next|last|first|the|a|this|school|not|didn'?t|don'?t|non)[\s-]+$|बस\s+$", _I)


_PLACE_OR_CREW = re.compile(r"\b(?:near|opposite|opp|behind|beside|address|driver|courier|boy|rider|landmark|pump)\b|\bto\s+$", _I)
# Round 3 B1: only a positive request keeps the chat open: a delivery verb said to us, a bookable day or time,
# or "don't return". A complaint ("wrong number", "every morning", "already told you") next to it decides for
# the opt-out, and so does anything unclear.
_ASK_VERB = re.compile(
    r"(?<!not )(?<!n't )(?<!nt )(?<!no )(?<!never )(?<!you )(?<!u )(?<!people )(?<!will )(?<!'ll )(?<!mat )(?<!na )"
    r"\b(?:come|bring|deliver|send\s+(?:it|my|the)|bhej|bhejo|bhejna|bhejdo|bhej\s*do|le\s+aao|laao|aana|aao|aaiye)\b(?!\s+(?:nothing|no|mat|na)\b)"
    r"|\b(?:don'?t|do\s+not)\s+(?:return|cancel)\b|(?<!मत )(?<!न )(?:भेज|लाइए|आइए|आना)|வாங்க|கொண்டு\s*வா|அனுப்புங்க", _I)
_ASK_DAY = re.compile(
    r"\b(?:to(?:day|night|morr?ow)|tmrw|tmr|mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b"
    r"|\b(?:morning|afternoon|evening|noon|aaj|kal|parso|subah|dopahar|shaam|sham|naalai|nalaikku|kaalai|maalai|madhiyam)\b"
    r"|(?<!\d)\d{6}(?!\d)|आज|कल|परसों|सुबह|दोपहर|शाम|सोमवार|मंगलवार|बुधवार|गुरुवार|शुक्रवार|शनिवार|रविवार"
    r"|இன்று|இன்னைக்கு|நாளை|காலை|மதியம்|மாலை|சாயங்காலம்|திங்கள்|செவ்வாய்|புதன்|வியாழன்|வெள்ளி|சனி", _I)
# "message me before coming", "aane se pehle message kar dena": wanted contact, not a complaint about messages.
_WANTED_MSG = rf"\b{_MSG_EN}\s+(?:me\b|kar\s*(?:ke|de|do|dena|dijiye|na)\b)|{_MSG_HI}\s*कर\s*(?:के|दे|दो|देना|दीजिए|ना)"
_COMPLAINT_AFTER = re.compile(
    rf"\b(?:wrong|galat)\s+(?:number|no|person|guy)\b|\b(?:number|every|everyday|daily|roz|roj|always|already|told|never|too\s+many|all\s+day|spam\w*"
    rf"|collect|{_MSG_EN})\b|\border\s+again\b|\bse\s+mat\b|\bmat\s+bhej\S*\s*$"
    rf"|\b(?:don'?t|do\s+not|no\s+more|mat|na)\s+(?:\w+\s+)?(?:call|disturb|bother|contact|ping)\b"
    rf"|{_MSG_HI}|{_MSG_TA}|रोज|हर\s|गलत\s*नंबर|ग़लत\s*नंबर|से\s*मत|परेशान|தொந்தரவு|தினமும்|தப்பான\s*நம்பர்|ராங்\s*நம்பர்", _I)


def _request_after(rest: str) -> bool:
    rest = re.sub(_WANTED_MSG, " ", rest, flags=_I)
    return bool(_ASK_VERB.search(rest) or _ASK_DAY.search(rest)) and not _COMPLAINT_AFTER.search(rest)


# A STOP with its reason right after it and no punctuation: "stop pls im at work", "stop bhai galat number".
_STOP_REASON = re.compile(
    r"^(?:(?:please|pls|plz|ok|bas|bhai)\s+)*(?:stop|(?:band|stop)\s+kar(?:o|\s*do)|बंद\s+कर(?:ो|\s*दो))\s+"
    r"(?:(?:please|pls|plz|bhai|yaar|sir|man|bro)\s+)*"
    r"(?:(?:i'?m|i\s+am|we\s+are|we're)\s+(?!coming|waiting|ready|home|at\s+home)|(?:wrong|galat)\s+(?:number|no|person)\b"
    r"|(?:roz|daily|every\s*day)\b|(?:गलत|ग़लत)\s*नंबर|रोज)", _I)


def _clause_stop(text: str) -> bool:
    whole = _normalise(text)
    if (m := _STOP_REASON.match(whole)) and not _request_after(whole[m.end():]):
        return True
    spans, start = [], 0
    for m in [*_STOP_CLAUSE.finditer(text), None]:
        spans.append((start, m.start() if m else len(text)))
        start = m.end() if m else start
    for a, b in spans:
        raw = text[a:b]
        clause = _normalise(raw)
        if not clause or _BUS_STOP.search(clause):
            continue
        core = " ".join(tok for tok in clause.split() if tok not in _CLAUSE_FILLERS)
        if clause in _CLAUSE_STOP or core in _CLAUSE_STOP or _bare_core(clause) in _CLAUSE_STOP or _SAID_STOP.search(clause):
            if raw.strip() == "STOP" or not _request_after(text[b:]):
                return True
    if any(ch.islower() for ch in text) or not text.isascii():
        body = text.strip().rstrip(".!?। ")
        first = re.match(r"STOP(?=\s)", body)
        if first and not _CAPS_OBJECT.match(body, first.end()) and not _request_after(body[first.end():]):
            return True
        last = re.search(r"(?<=\s)STOP$", body)
        if last and not _CAPS_PLACE.search(body[:last.start()]) and not _PLACE_OR_CREW.search(body[:last.start()]):
            return True
    return False


def is_stop(text: str) -> bool:
    """True if the customer is asking us to stop messaging them."""
    t = _normalise(text)
    if not t:
        return False
    bare = t
    while _POLITE.match(bare):
        bare = _POLITE.sub("", bare, count=1)
    if t in _BARE_STOP or bare in _BARE_STOP or _bare_core(t) in _BARE_STOP:
        return True
    if re.fullmatch(r"stopp+|s\s*t\s*o\s*p", t) or _clause_stop(text):
        return True
    return any(p.search(t) for p in _STOP_PATTERNS) or _stop_with_insults(t)
