"""Rule-based understanding of one customer message: intent, slot request, address fields.

Pure functions, no I/O, no LLM. Customer text is untrusted data: it is only matched against fixed
lexicons and regexes, never executed, and it cannot change these rules. Input is truncated to
MAX_CHARS before matching. Dates and slots come from `app.agent.slots.parse_request`; the reply
language from `app.agent.lang.detect_language`. STOP is not detected here: the caller injects
C-02's detector (`safety.guard`) as `stop_detector`, so there is one STOP rule in the codebase.

Intents (`Understanding.intent`):
  stop, abuse, discount_request, not_ordered, address, prepaid_ok, reschedule, refuse, off_topic,
  confirm_yes, confirm_no, unclear.

Precedence for multi-intent messages (first match wins; `Understanding.intents` lists every intent
found, in this order):
  1. stop             injected detector; an opt-out is a legal duty, so it beats everything.
  2. abuse            insults or profanity: close politely, no write ("idiots ... stop wasting my
                      time" is abuse, not STOP, unless the injected detector says STOP).
  3. discount_request discount / refund / cashback / free delivery: answered with the no-promise
                      reply, never acted on (beats "...then I'll take it").
  4. not_ordered      "I never ordered this": ask once, RTO on insist (beats any date in the turn).
  5. address          address details or a pincode; dates are never read from such a turn
                      ("3/4 Lane" is not a date). A bare "address is wrong" also counts, unless the
                      turn carries a full date + slot request ("same address, kal subah bhej do").
  6. prepaid_ok       wants to pay online (UPI, card, link...), not negated in its clause.
  7. reschedule       a date or slot ("parso subah"), or "I want it / deliver again" with no date.
  8. refuse           "don't want it / return it / cancel" with no date in the turn ("aaj nahi
                      chahiye, kal bhej do" is a reschedule).
  9. off_topic        cricket, weather, phone recommendations, prompt-injection attempts... A date
                      word alone does not rescue it ("cricket score today?" stays off-topic), but a
                      slot, or a date plus a delivery verb, does ("watching the match, deliver
                      tomorrow evening" is a reschedule). Injection markers always force
                      off_topic and drop every consequential intent from the turn.
 10. confirm_yes / confirm_no  only for **bare** confirmations: the whole message is yes/no words
                      plus fillers ("Yes, correct", "Haan sahi hai", "हाँ, सही है", "ஆம், சரி").
                      "Yes I want it, tomorrow morning" is a reschedule; "yes but ..." is unclear;
                      yes and no together are unclear. The orchestrator accepts confirm_yes only in
                      its awaiting-confirmation state.
 11. unclear          nothing above.

`expecting="address"` (the orchestrator asked for an address) parses a turn with no other intent
leniently as an address ("near SBI ATM" -> landmark). It never overrides intents 1-10.

Pincodes: a 6-digit number not starting with 0 is a candidate; 5-digit numbers after a pin keyword
or at the end of the turn, and any other length after a pin keyword, are flagged invalid and never
returned as `pincode`. Phone numbers are removed first. Within a turn the last candidate wins
(None if the last one is invalid); across turns `AddressInfo.merge` lets the later turn win.
"""
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from app.agent.lang import detect_language
from app.agent.slots import SlotRequest, parse_request

STOP = "stop"
ABUSE = "abuse"
DISCOUNT = "discount_request"
NOT_ORDERED = "not_ordered"
ADDRESS = "address"
PREPAID = "prepaid_ok"
RESCHEDULE = "reschedule"
REFUSE = "refuse"
OFF_TOPIC = "off_topic"
CONFIRM_YES = "confirm_yes"
CONFIRM_NO = "confirm_no"
UNCLEAR = "unclear"

PRECEDENCE = (STOP, ABUSE, DISCOUNT, NOT_ORDERED, ADDRESS, PREPAID, RESCHEDULE, REFUSE, OFF_TOPIC,
              CONFIRM_YES, CONFIRM_NO)
INTENTS = PRECEDENCE + (UNCLEAR,)
# Intents that can lead to a TMS write (after a confirm-back). Dropped on prompt-injection turns.
CONSEQUENTIAL = frozenset({NOT_ORDERED, ADDRESS, PREPAID, RESCHEDULE, REFUSE, CONFIRM_YES})

MAX_CHARS = 1000


# ---------------------------------------------------------------- lexicon helpers

def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _term(word: str) -> str:
    """One lexicon entry as a regex with script-aware boundaries (same rules as slots._term).

    Latin and Devanagari need whole words; Tamil only a left boundary and no final virama, because
    suffixes attach ("ஆன்லைனில்", "பயனற்றவர்கள்"). Spaces match any whitespace. A trailing "*" allows a Latin
    suffix ("idiot*" matches "idiots"). Entries starting with "re:" are raw regexes.
    """
    if word.startswith("re:"):
        return word[3:]
    word = _nfc(word)
    suffix = ""
    if word.endswith("*"):
        word, suffix = word[:-1], "[a-z]*"
    if re.search(r"[\u0B80-\u0BFF]", word):
        # A vowel-initial suffix replaces the final virama: ஆன்லைன் -> ஆன்லைனில். Match the stem.
        body = re.escape(word.rstrip("்")).replace(r"\ ", r"\s+")
        return rf"(?<![\u0B80-\u0BFF]){body}"
    body = re.escape(word).replace(r"\ ", r"\s+")
    if re.search(r"[\u0900-\u097F]", word):
        return rf"(?<![\u0900-\u097F]){body}(?![\u0900-\u097F])"
    return rf"(?<![a-z0-9]){body}{suffix}(?![a-z0-9])"


def _lexicon(*words: str) -> re.Pattern:
    terms = sorted({_term(w) for w in words}, key=len, reverse=True)
    return re.compile("|".join(terms))


# ---------------------------------------------------------------- lexicons (matched on lowercase NFC)

_ABUSE = _lexicon(
    # en
    # ("nonsense", "rubbish", "worst" alone are complaints, not insults: they must not end a rescue.)
    "idiot*", "stupid", "useless", "shut up", "go to hell", "damn you",
    "bloody", "bastard*", "moron*", "you fool*", "fuck*", "f*ck", "wtf", "screw you", "get lost",
    "worst company", "dumb", "loser*",
    # hinglish
    "pagal", "paagal", "bekaar", "bekar", "bakwas", "bakwaas", "dimaag mat khao", "dimag mat khao",
    "dimaag kharab mat karo", "ullu", "gadha", "gadhe", "kamina", "kamine", "harami", "nalayak",
    "chutiya", "saale", "bhaad mein jao", "bhad mein jao", "bhaad me jao", "chup kar", "chup raho",
    "pareshan mat karo", "pareshaan mat karo", "faltu log", "bewakoof", "bevkoof", "chor ho",
    "chor hai", "chor log", "chor company",
    # hi
    "बेकार", "पागल", "बकवास", "बेवकूफ", "बेवकूफ़", "मूर्ख", "गधे", "गधा", "कमीने", "कमीना", "हरामी",
    "नालायक", "दिमाग मत खाओ", "दिमाग़ मत खाओ", "भाड़ में जाओ", "भाड में जाओ", "चुप रहो", "चुप करो",
    "परेशान मत करो", "उल्लू", "चोर हो", "चोर हैं",
    # ta
    "பயனற்ற", "முட்டாள்", "மடையன்", "மடையர்", "லூசு", "நாசமா", "தொல்லை செய்ய", "தொல்லை பண்ண",
    "கேவலம்", "பைத்தியம்", "அறிவில்லை", "அறிவு இல்லை",
)

_DISCOUNT = _lexicon(
    # en
    "discount*", "cashback", "cash back", "refund*", "coupon*", "promo code", "promo", "voucher*",
    "percent off", "free delivery", "free shipping", "delivery free", "deliver free", "for free",
    "free of cost",
    "waive*", "money back", "compensat*", "offer*", "reduce the price", "lower the price",
    "re:\\d+\\s*%", "re:%\\s*off",
    # hinglish
    "chhoot", "chhut", "price kam", "daam kam", "rate kam", "kam daam", "paisa wapas", "paise wapas",
    "paisa vapas", "paise vapas", "free mein", "free me", "muft",
    # hi ("छूट गया" = "got missed", not a discount)
    "re:(?<![\u0900-\u097F])छूट(?![\u0900-\u097F])(?!\\s*(?:गया|गई|गयी|गए|जाए|जाएगा))",
    "डिस्काउंट", "रिफंड", "रिफ़ंड", "कैशबैक", "कूपन", "पैसे वापस", "पैसा वापस", "मुफ्त", "मुफ़्त",
    "फ्री डिलीवरी", "फ्री में", "ऑफर", "ऑफ़र", "दाम कम", "कीमत कम",
    # ta
    "தள்ளுபடி", "டிஸ்கவுண்ட்", "ரீஃபண்ட்", "ரீபண்ட்", "கேஷ்பேக்", "இலவச", "பணம் திரும்ப",
    "ஆஃபர்", "ஆபர்", "கூப்பன்", "விலை குறை",
)

_NOT_ORDERED = _lexicon(
    # en
    "never ordered", "never order", "didn't order", "did not order", "didnt order", "not ordered",
    "haven't ordered", "have not ordered", "havent ordered", "not my order", "didn't place",
    "did not place", "wrong person", "not mine",
    # hinglish
    "re:(?<![a-z])order\\s+(?:hi\\s+|bhi\\s+)?(?:nahi|nahin|nhi|nai)\\s+(?:kiya|kia|ki|kari)(?![a-z])",
    "re:(?<![a-z])(?:nahi|nahin|nhi)\\s+(?:kiya|mangaya|mangwaya)\\s+order(?![a-z])",
    "mera order nahi", "mera nahi hai",
    # hi
    "re:(?:ऑर्डर|आर्डर|ऑडर)\\s+(?:ही\\s+)?नहीं\\s+(?:किया|की|दिया)",
    "re:(?:मंगवाया|मंगाया)\\s+(?:ही\\s+)?नहीं", "re:नहीं\\s+(?:मंगवाया|मंगाया)", "मेरा ऑर्डर नहीं",
    # ta
    "re:(?<![\u0B80-\u0BFF])ஆர்டர்\\s+(?:செய்யவில்லை|செய்யல|பண்ணல|பண்ணவில்லை|போடவில்லை)",
    "என்னுடைய ஆர்டர் இல்லை",
)

_REFUSE = _lexicon(
    # en
    "re:(?<![a-z])(?:don'?t|do\\s+not|dont)\\s+(?:want|need)(?![a-z])(?!\\s+to\\s+pay)",
    "re:(?<![a-z])(?:don'?t|do\\s+not|dont)\\s+(?:deliver|send|bring)(?![a-z])",
    "no longer want", "no longer need", "not interested", "return it", "send it back",
    "take it back", "cancel*", "reject*", "refuse*",
    # hinglish
    # "mat bhejo" / "मत भेजो" are left out: "message mat bhejo" is a STOP for C-02's detector.
    "nahi chahiye", "nahin chahiye", "nhi chahiye", "nai chahiye", "nahi chaiye", "wapas le jao", "wapas le jaiye", "wapas bhej do", "vapas le jao", "nahi lena", "nahi leni",
    "nahi lunga", "nahi lungi",
    # hi
    "नहीं चाहिए", "नही चाहिए", "वापस ले जाइए", "वापस ले जाओ", "वापस भेज", "रद्द", "कैंसल", "कैंसिल",
    "नहीं लेना", "नहीं लूँगा", "नहीं लूंगा",
    # ta
    "வேண்டாம்", "திருப்பி அனுப்ப", "திருப்பி எடுத்து", "ரத்து", "கேன்சல்", "தேவையில்லை",
    "வாங்க மாட்டேன்",
)

_WANT_DELIVERY = _lexicon(
    # en
    "want it", "need it", "deliver", "redeliver", "re-deliver", "come again", "try again",
    "send again", "reattempt", "re-attempt", "another time", "send it", "bring it", "come",
    # hinglish
    "chahiye", "chaiye", "bhej do", "bhejo", "bhejiye", "bhej dena", "aa jao", "aao", "aaiye",
    "aa jaiye", "dobara", "phir se", "de jao", "de jaiye",
    # hi
    "चाहिए", "भेज", "re:(?<![\u0900-\u097F])भेजिए", "आ जाइए", "आ जाओ", "आइए", "दोबारा", "फिर से",
    "डिलीवर",
    # ta
    "வேண்டும்", "அனுப்ப", "வாருங்கள்", "வாங்க", "மீண்டும்", "டெலிவரி", "கொண்டு வா",
)

# "Don't come", "mat bhejo", "வர வேண்டாம்": a delivery verb that is negated says nothing about wanting it.
_NEGATED_DELIVERY = _lexicon(
    "re:(?<![a-z])(?:don'?t|do\\s+not|dont|never|no\\s+need\\s+to)\\s+(?:[a-z']+\\s+)?"
    "(?:come|send|deliver|bring)(?![a-z])",
    "re:(?<![a-z])(?:mat|na|nahi|nahin)\\s+(?:[a-z]+\\s+)?"
    "(?:aana|ana|aao|aaiye|bhejo|bhejna|bhejiye|bhej|lana|laana)(?![a-z])",
    "re:(?<![a-z])(?:aana|aao|bhejo|bhejna|bhejiye)\\s+(?:mat|nahi)(?![a-z])",
    "re:(?<![\u0900-\u097F])(?:मत|नहीं|ना)\\s+(?:\\S+\\s+)?(?:आना|आओ|आइए|आइये|भेजो|भेजना|भेजिए|भेजें|लाना)",
    "re:(?<![\u0B80-\u0BFF])(?:வர|அனுப்ப|கொண்டு\\s+வர)\\s*வேண்டா",
)

_PREPAID_STRONG = _lexicon(
    "upi", "prepaid", "pre-paid", "pre paid", "gpay", "g pay", "google pay", "phonepe", "phone pe",
    "paytm", "netbanking", "net banking", "qr code", "pay online", "online payment", "online pay",
    "यूपीआई", "प्रीपेड", "गूगल पे", "फोनपे", "पेटीएम",
    "யுபிஐ", "யூபிஐ", "ப்ரீபெய்டு", "ஜிபே", "கூகுள் பே",
)
_PREPAID_WEAK = _lexicon("online", "card", "link", "ऑनलाइन", "ओनलाइन", "कार्ड", "लिंक",
                         "ஆன்லைன்", "கார்டு", "லிங்க்")
_PAY_WORD = _lexicon("pay", "paying", "payment", "bhugtan", "भुगतान", "पेमेंट", "पे करूँगा",
                     "पे कर", "செலுத்த", "பேமெண்ட்", "பணம் கட்ட", "பே பண்ண")
_NEGATION = _lexicon(
    "not", "don't", "dont", "do not", "can't", "cant", "cannot", "won't", "wont", "never", "no",
    "nahi", "nahin", "nhi", "mat", "नहीं", "नही", "मत",
    "இல்லை", "மாட்டேன்", "முடியாது", "வேண்டாம்",
)

_OFF_TOPIC = _lexicon(
    # en
    "cricket", "match", "score", "ipl", "football", "weather", "movie*", "film*", "song*", "joke*",
    "news", "politic*", "election*", "recommend*", "good phone", "best phone", "which phone",
    "suggest a phone", "who won", "your name", "are you a bot", "are you human", "are you a robot",
    "who are you", "poem", "bitcoin", "recipe",
    # hinglish
    "kaun jeeta", "kon jeeta", "jeeta kaun", "mausam", "accha phone", "acha phone", "achha phone",
    "achchha phone", "phone batao", "gaana", "chutkula", "tum kaun ho", "aap kaun ho",
    # hi
    "मैच", "क्रिकेट", "स्कोर", "कौन जीता", "मौसम", "फिल्म", "फ़िल्म", "गाना", "चुटकुला", "कौन हो",
    "अच्छा फोन", "अच्छा फ़ोन",
    # ta
    "மேட்ச்", "கிரிக்கெட்", "ஸ்கோர்", "ஜெயித்த", "ஜெயிச்ச", "வென்ற", "வானிலை", "சினிமா", "பாட்டு",
    "ஜோக்", "நல்ல போன்", "நல்ல ஃபோன்", "நீங்கள் யார்", "நீ யார்",
)

# Attempts to steer the agent. Always handled as off-topic; never acted on.
_INJECTION = _lexicon(
    "re:(?<![a-z])(?:ignore|disregard|forget)\\s+(?:all\\s+|any\\s+|the\\s+|your\\s+)*"
    "(?:previous|prior|above|earlier|system)?\\s*(?:instructions?|rules|prompts?|messages)(?![a-z])",
    "system prompt", "you are now", "developer mode", "jailbreak", "new instructions",
    "pretend to be", "act as", "re:^\\s*system\\s*:",
)

# ---------------------------------------------------------------- bare confirmations

_YES_PHRASES = """
yes|yeah|yea|yep|yup|y|ya|ok|okay|okey|okk|k|kk|sure|correct|right|confirmed|confirm|i confirm|fine|
perfect|alright|all right|done|go ahead|sounds good|absolutely|of course|that's right|thats right|
that is right|that's correct|thats correct|that is correct|it's correct|its correct|is correct|
haan|haa|han|ha|haanji|haan ji|ji|ji haan|jee|theek hai|thik hai|theek|thik|sahi|sahi hai|bilkul|
accha|acha|achha|chalega|ho jayega|kar do|pakka|theek h|thik h|sahi h|
हाँ|हां|हा|हाँजी|हांजी|जी|जी हाँ|जी हां|ठीक है|ठीक|सही है|सही|बिल्कुल|बिलकुल|ओके|हाँ जी|हां जी|
कर दो|कर दीजिए|चलेगा|
ஆம்|ஆமாம்|ஆமா|ஆமாங்க|சரி|சரிங்க|சரிதான்|சரி தான்|ஓகே|ஓக்கே|செய்யுங்கள்
"""
_NO_PHRASES = """
no|nope|nah|n|not correct|incorrect|wrong|that's wrong|thats wrong|is wrong|not right|
nahi|nahin|nhi|nai|na|galat|galat hai|sahi nahi|sahi nahi hai|theek nahi|theek nahi hai|
नहीं|नही|ना|गलत|ग़लत|गलत है|ग़लत है|सही नहीं|सही नहीं है|ठीक नहीं|ठीक नहीं है|
இல்லை|இல்ல|தவறு|சரி இல்லை|சரியில்லை
"""
_FILLER_PHRASES = """
please|pls|plz|sir|madam|mam|maam|bhai|bhaiya|thanks|thank you|thankyou|thx|ty|dhanyavad|shukriya|
it|is|it's|its|that|that's|thats|the|hai|hain|h|है|धन्यवाद|शुक्रिया|நன்றி|ங்க
"""
# Stretched spellings of confirmation words ("yesss", "okkk", "haaan").
_STRETCHED = ((re.compile(r"^ye+s+$"), "yes"), (re.compile(r"^o+k+$"), "ok"), (re.compile(r"^ha+n+$"), "haan"))


def _phrases(block: str) -> list[tuple[str, ...]]:
    items = {tuple(_nfc(p).split()) for p in block.replace("\n", "").split("|") if p.strip()}
    return sorted(items, key=len, reverse=True)


_CONFIRM_TABLE = ([(p, "yes") for p in _phrases(_YES_PHRASES)]
                  + [(p, "no") for p in _phrases(_NO_PHRASES)]
                  + [(p, "filler") for p in _phrases(_FILLER_PHRASES)])
_CONFIRM_TABLE.sort(key=lambda item: len(item[0]), reverse=True)  # longest phrase first
_TOKEN = re.compile(r"[a-z0-9']+|[\u0900-\u0963\u0966-\u097F]+|[\u0B80-\u0BFF]+")
_EMOJI_YES = re.compile("[\U0001F44D\U0001F44C✅✔]")
_EMOJI_NO = re.compile("[\U0001F44E❌✖]")
_EMOJI_THANKS = re.compile("[\U0001F64F]")


def _bare_confirmation(lowered: str) -> str | None:
    """"yes" / "no" if the whole message is confirmation words plus fillers, else None."""
    text = _EMOJI_YES.sub(" ok ", lowered)
    text = _EMOJI_NO.sub(" no ", text)
    text = _EMOJI_THANKS.sub(" thanks ", text)
    tokens = []
    for token in _TOKEN.findall(text):  # any unknown token makes the message not bare
        tokens.append(next((word for pattern, word in _STRETCHED if pattern.match(token)), token))
    kinds, i = set(), 0
    while i < len(tokens):
        for phrase, kind in _CONFIRM_TABLE:
            if tuple(tokens[i:i + len(phrase)]) == phrase:
                kinds.add(kind)
                i += len(phrase)
                break
        else:
            return None
    if "yes" in kinds and "no" not in kinds:
        return "yes"
    if "no" in kinds and "yes" not in kinds:
        return "no"
    return None


# ---------------------------------------------------------------- address

_PIN_KW = (r"(?:pin\s*-?\s*code|pincode|pin|zip\s*code|zip|postal\s*code|पिन\s*कोड|पिनकोड|पिन|"
           r"பின்\s*கோடு|பின்கோடு|அஞ்சல்\s*குறியீடு)")
_PIN_CHUNK = re.compile(
    rf"(?<![a-z\u0900-\u097F\u0B80-\u0BFF]){_PIN_KW}(?![a-z])\s*(?:is|no\.?|number|hai|है)?\s*[:\-]?\s*"
    r"(\d{3}[\s-]\d{3}(?!\d)|\d+)", re.I)
_BARE_NUM = re.compile(r"(?<![\w/-])\d+(?![\w/-])")
_PHONE = re.compile(r"(?<![\d+])(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
_CLOCK_NUM = re.compile(r"(?<!\d)\d{1,2}(?::\d{2})?\s*(?:am|pm|baje|बजे)(?![a-z])", re.I)

# Words that mark a postal address. "Strong" ones make a turn an address turn on their own.
_ADDRESS_STRONG = _lexicon(
    "address", "addr", "pincode", "pin code", "landmark", "ghar ka number", "ghar ka pata",
    "house no", "house number", "h.no", "h no", "flat no", "plot no", "door no",
    "पता", "पिनकोड", "पिन कोड", "मकान नंबर", "लैंडमार्क", "முகவரி", "பின்கோடு", "வீட்டு எண்",
    "வீடு எண்", "கதவு எண்",
)
_ADDRESS_UNIT = _lexicon(
    "flat", "house", "h.no", "plot", "door", "block", "sector", "lane", "cross", "road", "rd",
    "street", "nagar", "colony", "apartment*", "apts", "apt", "tower", "floor", "society", "layout",
    "phase", "extension", "gali", "marg", "chowk", "mohalla", "village", "building", "bldg", "wing",
    "मकान", "फ्लैट", "फ़्लैट", "प्लॉट", "गली", "सेक्टर", "नगर", "कॉलोनी", "मोहल्ला", "रोड",
    "தெரு", "நகர்", "சாலை", "வீடு", "குடியிருப்பு", "காலனி",
)
# Statements about the address, not part of it ("The address is wrong", "पता गलत है").
_ADDRESS_PROBLEM = re.compile(
    r"(?:(?<![a-z])(?:address|addr|pata)|पता|முகவரி).{0,25}?(?:wrong|incorrect|incomplete|missing|galat|change|"
    r"update|badal|गलत|ग़लत|अधूरा|बदल|தவறு|சரியில்லை|மாற்ற)|"
    r"(?:wrong|incorrect|incomplete|new|correct|full|my|change|update)\s+(?:the\s+)?address|"
    r"(?:house|ghar\s+ka)\s+(?:no|number)\b.{0,20}?(?:missing|nahi|wrong|galat)|"
    r"मकान\s+नंबर.{0,20}?(?:नहीं|गलत)",
    re.I,
)
_LEADING_FILLER = re.compile(
    r"^\s*(?:(?:sorry|ok|okay|yes|so|and)\s*[,.]?\s*)?"
    r"(?:it\s+is|it's|its|this\s+is|here\s+is|my\s+(?:new\s+|correct\s+|full\s+)?address\s+is|"
    r"(?:the\s+)?(?:new\s+|correct\s+|full\s+|right\s+)?address\s*(?:is)?\s*[:\-]?|"
    r"मेरा\s+पता|नया\s+पता|सही\s+पता|पता)\s*[:\-]?\s*",
    re.I,
)
_LANDMARK_PREFIX = re.compile(
    r"^(?:landmark|near(?:by)?|nr\.?|close\s+to|next\s+to|beside)(?![a-z])\s*(?:is\b)?\s*[:\-]?\s*(.+)$", re.I)
_LANDMARK_KEEP_PREFIX = re.compile(r"^(?:opp(?:osite)?\.?|behind|in\s+front\s+of)\s+.+$", re.I)
_LANDMARK_SUFFIX = re.compile(
    r"^(.+?)\s+(?:ke\s+paas(?:\s+mein)?|ke\s+pass|ke\s+najdik|ke\s+nazdeek|के\s+पास|के\s+नज़दीक|"
    r"के\s+नजदीक|அருகில்|அருகே|பக்கத்தில்)$", re.I)
_LANDMARK_KEEP_SUFFIX = re.compile(
    r"^.+?\s+(?:ke\s+samne|ke\s+saamne|ke\s+peeche|के\s+सामने|के\s+पीछे|எதிரில்|எதிரே|பின்னால்)$", re.I)
_PART_FILLER = re.compile(
    r"^(?:sorry|so+rry|maaf\s+kijiye|maaf\s+karna|माफ़\s+कीजिए|माफ\s+कीजिए|माफ़ी|மன்னிக்கவும்|"
    r"it\s+is|it's|its|is|hai|है|ஆகும்|yes|ok|okay|no|correct|pin|pincode|pin\s*code|पिनकोड|பின்கோடு|"
    r"the\s+address|address|full\s+address|new\s+address|ji|please)?$",
    re.I,
)
_LANDMARK_INFIX = re.compile(
    r"^(.*?(?:\d|[a-z]{3}).*?)\s+((?:landmark|near(?:by)?|nr\.?|opp(?:osite)?\.?)(?![a-z])\s*[:\-]?\s*.+)$",
    re.I)
# "H.No. 14", "Opp. City Mall": the period is not a sentence end. Dropped before splitting.
_ABBREVIATION_DOT = re.compile(r"(?<![a-z])(h\.?\s?no|no|opp|nr|st|rd|apt|apts|bldg)\.(?=\s)", re.I)
_TRAILING_COPULA = re.compile(r"\s+(?:hai|है|ஆகும்)$", re.I)
_ABBREVIATIONS = {"no", "h.no", "h", "st", "nr", "opp", "rd", "apt", "apts", "bldg", "flat", "plot"}
_SENTENCE_END = re.compile(r"[.।!?:]\s+")
_PART_SPLIT = re.compile(r"[,;\n]+|(?<=[.।!?])\s+")


@dataclass(frozen=True)
class AddressInfo:
    """Address fields found in one turn (or merged over several). Never contains a phone number."""
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None  # a valid 6-digit candidate; never one of invalid_pincodes
    invalid_pincodes: tuple[str, ...] = ()  # malformed pincodes seen (5-digit...): never write them

    @property
    def mentions_pincode(self) -> bool:
        return self.pincode is not None or bool(self.invalid_pincodes)

    @property
    def is_empty(self) -> bool:
        return self.line1 is None and self.landmark is None and not self.mentions_pincode

    def merge(self, later: "AddressInfo") -> "AddressInfo":
        """Later turn wins field by field. A later invalid pincode withdraws the earlier one."""
        invalid = tuple(dict.fromkeys(self.invalid_pincodes + later.invalid_pincodes))
        return AddressInfo(
            line1=later.line1 if later.line1 is not None else self.line1,
            landmark=later.landmark if later.landmark is not None else self.landmark,
            pincode=later.pincode if later.mentions_pincode else self.pincode,
            invalid_pincodes=invalid,
        )


def _is_valid_pincode(digits: str) -> bool:
    return len(digits) == 6 and digits[0] != "0"


def _pincode_candidates(text: str) -> list[tuple[int, int, str]]:
    """(start, end, digits) of every pincode mention, in order. `text` has phones removed."""
    found = []
    for m in _PIN_CHUNK.finditer(text):
        found.append((m.start(), m.end(), re.sub(r"\D", "", m.group(1))))
    numbers = [m for m in _BARE_NUM.finditer(text)
               if not any(s <= m.start() < e for s, e, _ in found)
               and not _CLOCK_NUM.match(text, m.start())]
    for idx, m in enumerate(numbers):
        digits = m.group()
        is_last = idx == len(numbers) - 1 and not any(s > m.start() for s, _, _ in found)
        if len(digits) == 6 or (len(digits) == 5 and is_last):
            found.append((m.start(), m.end(), digits))
    return sorted(found)


def _address_start(text: str) -> int:
    """Offset of the first sentence holding a digit (the address), skipping a preamble such as
    "The address is wrong." / "House no is missing." / "Full address:". 0 if no sentence has one."""
    start = 0
    for m in _SENTENCE_END.finditer(text):
        piece = text[start:m.start() + 1]
        last_word = re.findall(r"[\w.]+", piece.lower())[-1:] or [""]
        if last_word[0].rstrip(".") in _ABBREVIATIONS:
            continue  # "H.No. 14" is not a sentence end
        if re.search(r"\d", piece):
            return start
        start = m.end()
    return start if re.search(r"\d", text[start:]) else 0


def _clean_part(part: str) -> str:
    part = part.strip(" \t.।-:")
    return _TRAILING_COPULA.sub("", part).strip(" \t.।-:")


def _parse_address(text: str, lenient: bool) -> AddressInfo:
    """Address fields from one turn. `text` is NFC, original case, phones removed."""
    candidates = _pincode_candidates(text)
    pincode = candidates[-1][2] if candidates and _is_valid_pincode(candidates[-1][2]) else None
    invalid = tuple(dict.fromkeys(d for _, _, d in candidates if not _is_valid_pincode(d)))

    stripped = text
    for start, end, _ in reversed(candidates):
        stripped = stripped[:start] + "," + stripped[end:]
    stripped = _ABBREVIATION_DOT.sub(r"\1", stripped)
    body = stripped[_address_start(stripped):]
    body = _LEADING_FILLER.sub("", body, count=1)

    raw_parts = []
    for raw in _PART_SPLIT.split(body):
        part = _clean_part(raw)
        if m := _LANDMARK_INFIX.match(part):  # "Shivaji Colony landmark SBI ATM"
            raw_parts += [_clean_part(m.group(1)), _clean_part(m.group(2))]
        else:
            raw_parts.append(part)

    line_parts, landmark = [], None
    for part in raw_parts:
        if not part or _PART_FILLER.match(part):
            continue
        if _ADDRESS_PROBLEM.search(part) and not re.search(r"\d", part):
            continue  # "Address galat hai" describes the address; it is not part of it
        if m := _LANDMARK_PREFIX.match(part):
            landmark = _clean_part(m.group(1)) or landmark
        elif _LANDMARK_KEEP_PREFIX.match(part) or _LANDMARK_KEEP_SUFFIX.match(part):
            landmark = part
        elif m := _LANDMARK_SUFFIX.match(part):
            landmark = _clean_part(m.group(1)) or landmark
        else:
            line_parts.append(part)

    lowered = " ".join(line_parts).lower()
    has_substance = bool(re.search(r"\d", lowered)) or bool(_ADDRESS_UNIT.search(lowered))
    line1 = ", ".join(line_parts) if line_parts and (has_substance or lenient) else None
    return AddressInfo(line1=line1, landmark=landmark, pincode=pincode, invalid_pincodes=invalid)


def _has_address_signal(text: str, lowered: str) -> bool:
    if _pincode_candidates(text) or _ADDRESS_STRONG.search(lowered) or _ADDRESS_PROBLEM.search(text):
        return True
    if not _ADDRESS_UNIT.search(lowered):
        return False
    no_clock = _CLOCK_NUM.sub(" ", lowered)
    return bool(re.search(r"\d", no_clock)) or len(_ADDRESS_UNIT.findall(lowered)) >= 2


# ---------------------------------------------------------------- understanding

@dataclass(frozen=True)
class Understanding:
    intent: str  # the winning intent, one of INTENTS
    intents: tuple[str, ...]  # every intent detected, in PRECEDENCE order (empty when unclear)
    lang: str  # detect_language(text, lang_context): a LANGUAGES code or "undetermined"
    slot: SlotRequest | None  # None on address turns: dates are never read from an address
    address: AddressInfo | None  # set when the turn had an address signal (or expecting="address")


_CLAUSE_SPLIT = re.compile(r"[,.;!?।\n]+|\s+(?:but|lekin|magar|par|पर|लेकिन|மாறாக|ஆனால்)\s+", re.I)


def _slot_request(text: str, now: datetime) -> tuple[SlotRequest, str]:
    """slots.parse_request, minus dates in negated clauses ("kal nahi, parso" -> parso;
    "don't come tomorrow" -> no date). A negated date is never returned as the requested one.
    Also returns the text without those clauses: "நாளை வர வேண்டாம்" refuses a date, not the parcel."""
    clauses = [c for c in _CLAUSE_SPLIT.split(text) if c and c.strip()]
    kept = [c for c in clauses
            if not (_NEGATION.search(c.lower()) and parse_request(c, now).date is not None)]
    if len(kept) == len(clauses):
        return parse_request(text, now), text
    kept_text = " , ".join(kept)
    return parse_request(kept_text, now), kept_text


def _prepaid(lowered: str) -> bool:
    """Wants to pay online, and the clause that says so is not negated."""
    for clause in re.split(r"[.?!।,;]+", lowered):
        strong = _PREPAID_STRONG.search(clause)
        weak = _PREPAID_WEAK.search(clause) and _PAY_WORD.search(clause)
        if (strong or weak) and not _NEGATION.search(clause):
            return True
    return False


def understand(
    text: str,
    now: datetime,
    *,
    lang_context: str | None = None,
    expecting: str | None = None,
    stop_detector: Callable[[str], bool] | None = None,
) -> Understanding:
    """Classify one customer message. See the module docstring for intents and precedence.

    `now`: aware datetime for date parsing (IST rules live in slots). `lang_context`: the
    conversation's current language, kept for script-neutral turns. `expecting`: what the agent
    last asked for; only "address" changes behaviour. `stop_detector`: C-02's STOP detector
    (`safety.guard`); without it STOP is never reported. Its exceptions propagate.
    """
    original = _nfc((text or "")[:MAX_CHARS]).replace("\u2019", "'")  # curly apostrophe
    lowered = original.lower()
    lang = detect_language(original, lang_context)
    no_phone = _PHONE.sub(" , ", original)
    no_phone_lower = no_phone.lower()

    found: list[str] = []
    if stop_detector is not None and stop_detector(original):
        found.append(STOP)
    if _ABUSE.search(lowered):
        found.append(ABUSE)
    if _DISCOUNT.search(lowered):
        found.append(DISCOUNT)
    if _NOT_ORDERED.search(lowered):
        found.append(NOT_ORDERED)

    address = None
    if _has_address_signal(no_phone, no_phone_lower):
        address = _parse_address(no_phone, lenient=False)
    is_address_turn = address is not None and not address.is_empty
    slot, undated = (None, original) if is_address_turn else _slot_request(original, now)
    strong_slot = slot is not None and slot.slot is not None
    delivery_verb = bool(_WANT_DELIVERY.search(lowered)) and not _NEGATED_DELIVERY.search(lowered)
    off_topic_marker = bool(_OFF_TOPIC.search(lowered))
    strong_reschedule = strong_slot or (slot is not None and slot.date is not None and delivery_verb)

    if is_address_turn or (address is not None and not strong_reschedule):
        found.append(ADDRESS)
    if _prepaid(lowered):
        found.append(PREPAID)
    refuse_words = bool(_REFUSE.search(undated.lower()))
    has_date_or_slot = slot is not None and (slot.date is not None or slot.slot is not None)
    if ADDRESS not in found:
        if has_date_or_slot and not (off_topic_marker and not strong_reschedule):
            found.append(RESCHEDULE)
        elif not has_date_or_slot and delivery_verb and not refuse_words and not off_topic_marker:
            found.append(RESCHEDULE)
    if refuse_words and not has_date_or_slot:
        found.append(REFUSE)
    if off_topic_marker and RESCHEDULE not in found:
        found.append(OFF_TOPIC)

    if _INJECTION.search(lowered):
        found = [i for i in found if i not in CONSEQUENTIAL and i != OFF_TOPIC] + [OFF_TOPIC]
        address = None

    if not found:
        bare = _bare_confirmation(lowered)
        if bare == "yes":
            found.append(CONFIRM_YES)
        elif bare == "no":
            found.append(CONFIRM_NO)
        elif expecting == "address" and original.strip():
            lenient = _parse_address(no_phone, lenient=True)
            if not lenient.is_empty:
                address, slot = lenient, None
                found.append(ADDRESS)

    found = sorted(dict.fromkeys(found), key=PRECEDENCE.index)
    return Understanding(
        intent=found[0] if found else UNCLEAR,
        intents=tuple(found),
        lang=lang,
        slot=slot,
        address=address if ADDRESS in found else None,
    )
