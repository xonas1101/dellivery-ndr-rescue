"""Rule-based understanding of one customer message: intent, slot request, address fields.

Pure functions, no I/O, no LLM. (C-08: `llm_eligible`, `address_like` and `merge_extraction` at the
end gate and validate the orchestrator's extraction-only LLM fallback; they import no LLM code.) Customer text is untrusted data: it is only matched against fixed
lexicons and regexes, never executed, and it cannot change these rules. Input is truncated to
MAX_CHARS before matching. Dates and slots come from `app.agent.slots.find_mentions`; the reply
language from `app.agent.lang.detect_language`. STOP is not detected here: the caller injects
C-02's detector (`safety.guard`) as `stop_detector`, so there is one STOP rule in the codebase.

Intents (`Understanding.intent`):
  stop, abuse, discount_request, not_ordered, address, prepaid_ok, reschedule, refuse, off_topic,
  confirm_yes, confirm_no, unclear.

Precedence for multi-intent messages (first match wins; `Understanding.intents` lists every intent
found, in this order):
  1. stop             injected detector; an opt-out is a legal duty, so it beats everything.
  2. abuse            a person-directed insult or profanity (idiot*, chutiy*, कुत्ते, நாய்...)
                      always; a complaint word (useless, bekaar, बकवास, கேவலம்...) only when the
                      turn has no actionable intent (discount, not-ordered, address, prepaid,
                      reschedule, refuse, confirm): "Your service is useless, deliver tomorrow
                      morning" is a reschedule. Close politely, no write ("idiots ... stop wasting
                      my time" is abuse, not STOP, unless the injected detector says STOP).
  3. discount_request discount / refund / cashback / free delivery: answered with the no-promise
                      reply, never acted on (beats "...then I'll take it").
  4. not_ordered      "I never ordered this": ask once, RTO on insist (beats any date in the turn).
  5. address          address details or a pincode; dates are never read from such a turn
                      ("3/4 Lane" is not a date). A bare "address is wrong" also counts, unless the
                      turn carries a full date + slot request ("same address, kal subah bhej do").
  6. prepaid_ok       wants to pay online (UPI, card, link...), not negated in its clause. A
                      negation bound to cash ("cash nahi hai", "no cash", "பணம் இல்லை") is not a
                      veto. With reason_code="COD_NOT_READY" an online word alone counts
                      ("online kar dunga").
  7. reschedule       a date or slot ("parso subah"), or "I want it / deliver again" with no date.
                      Negation is scoped per date phrase: a negator drops only the nearest date or
                      date+slot phrase, without crossing punctuation or "but" ("kal nahi parso
                      subah" -> parso subah). Forward within SCOPE_TOKENS content words, never
                      across a contact word ("no need to call"); backward only directly or across
                      a copula/pronoun/delivery verb ("kal shaam aana phone mat karna" keeps kal
                      shaam). Absence ("I'm out today", "kal bahar hoon") drops its date too. If the negated phrase had a
                      date and a slot and only a slot is left, the date is inherited ("Tomorrow
                      morning is not possible, evening is fine" -> tomorrow evening).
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
                      With expecting="confirm" (a confirm-back is open; pending=(date, slot) for a
                      re-attempt) a turn that starts with a yes and otherwise holds only fillers,
                      delivery verbs ("Yes, please deliver", "हाँ भेज दीजिए", "ஆம், அனுப்புங்கள்")
                      or the pending date/slot itself ("haan, kal subah") is confirm_yes. It never
                      overrides intents 1-6. "yes, but ..." and "yes ... <different slot>" are not
                      confirm_yes. `Understanding.leading_yes` reports a leading yes on any turn.
                      C-05a: in the confirm_not_ordered state, a not_ordered intent ("I told you,
                      I never ordered it") counts as confirm_yes (the customer insists -> RTO).
 11. opener           nothing above, and the turn is a greeting, a "who is this" / "what happened
                      to my parcel" question, a "haan bolo" or an apology for the missed delivery
                      ("Hi, who is this?", "mera parcel kab aayega?", "मैं कल घर पर नहीं था",
                      "யார் பேசுவது?"). The orchestrator answers with the NDR reason and the ask
                      for it; it is never consequential and never counts as unclear.
 12. unclear          nothing above.

R-04b flags on `Understanding`: `keep_parcel` (the customer refuses the return: "don't return it",
"I'll take it", "wapas mat bhejo"; such a turn is never not_ordered / refuse and adds a reschedule),
`return_ask` ("return it"), `weak_yes` (a confirm_yes made only of ok-words, not consent to a return),
`slot_aside` (a day / time named in an address turn) and `city` (expecting="city"). "I ordered it",
"ordered it for me as a gift", "my son ordered it, he will collect it" are never not_ordered. A
confirmation that ends in "?" ("correct?", "theek hai?") is unclear. Addresses are parsed from the
customer's text with leading greetings / honorifics / preambles stripped ("hello sir my address is",
"I am at", "मेरा पता है", "என் முகவரி"); greetings are neutralised only for intents and dates, so
"Good Morning Lane" survives. `line1_suspect` flags a line1 the orchestrator must not confirm back.

C-fix6: "No. 12, ..." is a house number and "Yes Bank Building" / "Ok Plaza" / "Ji Nagar" / "Please
Society" are names, never a yes / filler. `strong_leading_yes` (the leading yes is explicit, not an
ok-word) lets the orchestrator read "yes, cancel it" as the yes to an open return question;
`followup_question` marks "Yes correct, what time will he come?" under a re-attempt confirm-back.
`place_from_line1`, `same_city` and `drop_city_tail` serve the address city.

R-08: a day and the delivery words around an address part are cut out of it and reported as
`slot_aside` (_cut_schedule); `unit_correction` / `replace_unit` change one unit number of a known line;
digits alone are never a line1; a negated discount is not a discount request (_NO_DISCOUNT);
`already_paid` marks a payment the customer says is done; a yes to a re-attempt may carry one of the
remarks in _HARMLESS_REMARK.

`expecting="address"` (the orchestrator asked for an address) parses a turn with no other intent
leniently as an address ("near SBI ATM" -> landmark). It never overrides intents 1-10.
`expecting="confirm"`: see 10 above.

Pincodes: a 6-digit number not starting with 0 is a candidate; 5-digit numbers after a pin keyword
or at the end of the turn, and any other length after a pin keyword, are flagged invalid and never
returned as `pincode`. Phone numbers are removed first. Within a turn the last candidate wins
(None if the last one is invalid); across turns `AddressInfo.merge` lets the later turn win.

C-09 (R-00c F7): the input is converted to ASCII digits first (`ascii_digits`: Devanagari, Tamil or
any other Unicode decimal digit), before language, date, slot, pincode and phone parsing, so a
pincode is never kept in native digits and a native-digit phone is removed like an ASCII one. Only
the injected STOP detector sees the text as typed. A spaced "560 034" is a pincode candidate only
while an address is parsed (an address turn, or the reply to an address question), never an address
signal by itself and never a date; "Flat 101 202" stays a unit number.
"""
import dataclasses
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable

from app.agent.lang import detect_language
from app.agent.slots import SLOTS, Mentions, SlotRequest, find_mentions, request_from
from app.agent.slots import check as check_slot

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
OPENER = "opener"
UNCLEAR = "unclear"

PRECEDENCE = (STOP, ABUSE, DISCOUNT, NOT_ORDERED, ADDRESS, PREPAID, RESCHEDULE, REFUSE, OFF_TOPIC,
              CONFIRM_YES, CONFIRM_NO, OPENER)
INTENTS = PRECEDENCE + (UNCLEAR,)
# Intents that can lead to a TMS write (after a confirm-back). Dropped on prompt-injection turns.
CONSEQUENTIAL = frozenset({NOT_ORDERED, ADDRESS, PREPAID, RESCHEDULE, REFUSE, CONFIRM_YES})

MAX_CHARS = 1000


# ---------------------------------------------------------------- lexicon helpers

def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


_ANY_DIGIT = re.compile(r"\d")  # str patterns: \d is every Unicode decimal digit (Nd), not only 0-9


def ascii_digits(text: str) -> str:
    """C-09 (R-00c F7): every Unicode decimal digit as its ASCII digit ("५६००३४" / "௫௬௦௦௩௪" ->
    "560034"). Python's `\\d` matches Devanagari, Tamil and other digits, so without this a
    pincode could be kept (and sent to the TMS) in Devanagari digits, and `[6-9]`-style phone
    patterns would miss a phone typed in them. Applied at the NLU input, before any date, slot,
    pincode or phone parsing."""
    if not text or text.isascii():
        return text or ""
    return _ANY_DIGIT.sub(lambda m: m.group() if m.group().isascii() else str(unicodedata.decimal(m.group())), text)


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

# Person-directed insults and profanity: always abuse (close politely, no write).
_INSULT = _lexicon(
    # en
    "idiot*", "go to hell", "damn you", "bastard*", "moron*", "fool*", "you fool*", "bloody fool*",
    "re:(?<![a-z])you\\s+bloody(?![a-z])", "re:(?<![a-z])bloody\\s+(?:idiot|fool|moron|bastard|loser)[a-z]*(?![a-z])", "fuck*", "f*ck",
    "re:(?<![a-z])f+\\s*off(?![a-z])", "re:(?<![a-z])f\\W*\\*+\\W*off(?![a-z])", "re:(?<![a-z])f\\*+k",
    "wtf", "screw you", "shut up", "get lost", "dumb*", "loser*",
    "cheater*", "cheats", "scoundrel*", "rascal*", "worst company",
    # hinglish
    "re:(?<![a-z])chutiy[a-z]*", "re:(?<![a-z])haram[a-z]*", "re:(?<![a-z])kutt[ae](?![a-z])",
    "kutta", "kutton", "re:(?<![a-z])gand[uo](?![a-z])", "bsdk", "bhosdi*", "madarchod*", "behenchod*",
    "bhenchod*",
    # "bc"/"mc" are slurs, but "bc" is also "because": not before a pronoun or article.
    "re:(?<![a-z])(?:bc|mc)(?![a-z])(?!\\s+(?:i|i'm|im|we|he|she|they|it|its|my|of|the|there|u|you|ur"
    "|your|no|nobody|is|was)(?![a-z']))",
    "saala", "saale", "kamina", "kamine", "kameene", "ullu", "gadha", "gadhe", "nalayak", "bewakoof",
    "bevkoof", "bewkoof", "bhaad mein jao", "bhad mein jao", "bhaad me jao", "chup kar", "chup raho",
    "dimaag mat khao", "dimag mat khao", "dimaag kharab mat karo", "pareshan mat karo",
    "pareshaan mat karo", "faltu log", "chor ho", "chor hai", "chor log", "chor company",
    "pagal ho", "paagal ho", "pagal hai kya", "teri maa", "murkh", "moorkh",
    # hi
    "साले", "साला", "कुत्ते", "कुत्ता", "re:(?<![ऀ-ॿ])हराम", "re:(?<![ऀ-ॿ])कमीन", "तेरी माँ", "तेरी मां", "बेवकूफ",
    "बेवकूफ़", "मूर्ख", "गधे", "गधा", "नालायक", "दिमाग मत खाओ", "दिमाग़ मत खाओ", "भाड़ में जाओ",
    "भाड में जाओ", "चुप रहो", "चुप करो", "परेशान मत करो", "उल्लू", "चोर हो", "चोर हैं", "चोर",
    "पागल हो", "पागल हैं",
    # ta
    "நாய்", "பொறுக்கி", "re:(?<![஀-௿])போடா(?![஀-௿])", "மடைய", "முட்டாள்", "லூசு",
    "நாசமா", "தொல்லை செய்ய", "தொல்லை பண்ண", "அறிவில்லை", "அறிவு இல்லை",
)
# Complaints about the service: abuse only when the turn has no actionable intent ("useless, stop
# wasting my time" closes; "your service is useless, deliver tomorrow morning" is a reschedule).
_COMPLAINT = _lexicon(
    "useless", "stupid", "bloody", "worst", "pathetic", "rubbish",
    "pagal", "paagal", "bekaar", "bekar", "bakwas", "bakwaas", "faltu", "ghatiya",
    "बेकार", "पागल", "बकवास", "घटिया", "फालतू",
    "பயனற்ற", "கேவலம்", "பைத்தியம்", "மோசம்",
)

_DISCOUNT = _lexicon(
    # en
    "discount*", "cashback", "cash back", "refund*", "coupon*", "promo code", "promo", "voucher*",
    "percent off", "free delivery", "free shipping", "delivery free", "deliver free", "for free",
    "free of cost", "cheaper",
    "waive*", "money back", "compensat*", "reduce the price", "lower the price",
    "re:\\d+\\s*%", "re:%\\s*off",
    # "offer" only as a request for one ("any offers?", "offer do"), never "can you offer a slot".
    "re:(?<![a-z])(?:any|koi|kuch|some)\\s+offers?(?![a-z])",
    "re:(?<![a-z])offers?\\s+(?:do|dijiye|dedo|de\\s+do|milega|milegi|hai\\s+kya|chahiye)(?![a-z])",
    "re:(?:rs\\.?|₹|inr)\\s*\\d+\\s*(?:/-)?\\s*off(?![a-z])",
    "re:(?<![\\d/])\\d+\\s*(?:rs|rupees?|rupaye|/-)?\\s*off(?![a-z])",
    "re:(?<![a-z])(?:reduce|lower|cut|decrease)\\s+(?:the\\s+|my\\s+|your\\s+)?(?:cod\\s+|delivery\\s+"
    "|shipping\\s+)?(?:charges?|fees?|price|amount|cost|bill)(?![a-z])",
    # hinglish
    "chhoot", "chhut", "price kam", "daam kam", "rate kam", "kam daam", "paisa wapas", "paise wapas",
    "paisa vapas", "paise vapas", "free mein", "free me", "muft", "sasta", "sasti", "saste",
    "re:(?<![a-z])(?:charges?|fees?|shulk)\\s+(?:\\S+\\s+)?hata\\s*(?:do|dijiye|dena|o)(?![a-z])",
    # "kam kar do" (make it less), but not "time kam karo" / "kam se kam".
    "re:(?<![a-z])(?<!time\\s)(?<!wait\\s)(?<!der\\s)(?<!waiting\\s)kam\\s+(?:kar\\s*(?:o|do|dijiye|dena"
    "|denge|doge)|karo|kariye|karein|kijiye)(?![a-z])",
    "re:(?<![a-z])(?:charges?|fees?|shulk|paise)\\s+(?:maaf|maf|waive)(?![a-z])",
    # hi ("छूट गया" = "got missed", not a discount)
    "re:(?<![\u0900-\u097F])छूट(?![\u0900-\u097F])(?!\\s*(?:गया|गई|गयी|गए|जाए|जाएगा))",
    "डिस्काउंट", "रिफंड", "रिफ़ंड", "कैशबैक", "कूपन", "पैसे वापस", "पैसा वापस", "मुफ्त", "मुफ़्त",
    "फ्री डिलीवरी", "फ्री में", "ऑफर", "ऑफ़र", "दाम कम", "कीमत कम",
    "re:(?:चार्ज|शुल्क|फीस|पैसे)\\s*(?:माफ़|माफ)", "re:(?:चार्ज|शुल्क|फीस)\\s*(?:\\S+\\s*)?हटा",
    "re:(?:पैसे|पैसा)\\s*लौटा", "सस्ता", "सस्ती", "सस्ते", "re:(?:फ्री|फ़्री)\\s*(?:कर|दे|दो|दीजिए)",
    "re:(?<![\u0900-\u097F])कम\\s*(?:कर|करो|कीजिए|करिए|करें)(?![\u0900-\u097F])",
    # ta
    "தள்ளுபடி", "டிஸ்கவுண்ட்", "ரீஃபண்ட்", "ரீபண்ட்", "கேஷ்பேக்", "இலவச", "பணம் திரும்ப",
    "ஆஃபர்", "ஆபர்", "கூப்பன்", "விலை குறை", "குறைச்சு", "குறைத்து", "குறைக்க",
    "re:(?<![஀-௿])குறை(?:ங்க|யுங்க|ப்பீங்க|க்கலாமா)",  # the verb, not குறை "a complaint"
    "re:கட்டண[\u0B80-\u0BFF]*\\s*(?:வேண்டாம்|இல்லாமல்|தள்ளுபடி)",
    "re:பணத்த[\u0B80-\u0BFF]*\\s*திருப்பி", "பணம் திருப்பி",
)

_NOT_ORDERED = _lexicon(
    # en
    "never ordered", "never order", "didn't order", "did not order", "didnt order", "not ordered",
    "haven't ordered", "have not ordered", "havent ordered", "not my order", "didn't place",
    "did not place", "wrong person", "not mine", "never placed", "isn't mine", "is not mine",
    "re:(?<![a-z])(?:nobody|no\\s*one|noone|none\\s+of\\s+us)\\s+(?:[a-z]+\\s+){0,4}ordered(?![a-z])",
    "re:(?<![a-z])(?:isn'?t|is\\s+not|ain'?t)\\s+(?:my|our)\\s+order(?![a-z])",
    # I-01: "Who ordered this? Not me", "someone else ordered it" (an order word is required).
    "re:(?<![a-z])(?<!\\bi\\s)(?<!\\bwe\\s)ordered(?![a-z])[^.!?\\n]{0,30}[.!?,]?\\s*(?:it'?s\\s+|it\\s+was\\s+|definitely\\s+)?not\\s+(?:me|us)(?![a-z])",
    "re:(?<![a-z])(?:someone|somebody|some\\s+one)\\s+else\\s+(?:must\\s+have\\s+|has\\s+|might\\s+have\\s+)?ordered(?![a-z])",
    "not ours", "isn't ours", "wrong parcel", "wrong package",
    "re:(?<![a-z])(?:didn'?t|did\\s+not|didnt|never|haven'?t|have\\s+not)\\s+(?:buy|bought|purchase|purchased)(?![a-z])",
    # hinglish
    "re:(?<![a-z])order\\s+(?:hi\\s+|bhi\\s+)?(?:nahi|nahin|nhi|nai)\\s+(?:kiya|kia|ki|kari|diya|dia)(?![a-z])",
    # C-09: "maine order kiya hi nahi", "order kabhi kiya nahi"
    "re:(?<![a-z])order\\s+(?:kabhi\\s+)?(?:kiya|kia|kari)\\s+(?:hi\\s+|bhi\\s+)?(?:nahi|nahin|nhi|nai)(?![a-z])",
    "re:(?<![a-z])(?:mera|meraa|hamara|humara|hamaara)\\s+(?:nahi|nahin|nhi)(?:\\s+(?:hai|he|h)(?![a-z])|\\s*$)",
    "re:(?<![a-z])(?:kharida|kharidi|khareeda)\\s+(?:hi\\s+)?(?:nahi|nahin|nhi)(?![a-z])",
    "re:(?<![a-z])(?:nahi|nahin|nhi)\\s+(?:kharida|kharidi|khareeda)(?![a-z])",
    "re:(?<![a-z])(?:nahi|nahin|nhi)\\s+(?:kiya|mangaya|mangwaya)\\s+order(?![a-z])",
    "mera nahi hai",
    "re:(?<![a-z])(?:mera|meraa|hamara|humara|hamaara|apna)\\s+order\\s+(?:hi\\s+)?(?:nahi|nahin|nhi)(?![a-z])",
    "re:(?:मेरा|हमारा)\\s+(?:ये\\s+|यह\\s+)?ऑर्डर\\s+नहीं",
    "re:(?<![a-z])(?:nahi|nahin|nhi)\\s+(?:manga|mangaya|mangwaya|mangvaya|mangai|mangwai)(?![a-z])",
    "re:(?<![a-z])(?:manga|mangaya|mangwaya)\\s+(?:hi\\s+)?(?:nahi|nahin|nhi)(?![a-z])",
    "re:(?<![a-z])(?:kisi|koi)\\s+(?:ne\\s+)?(?:bhi\\s+)?(?:order\\s+)?(?:nahi|nahin|nhi)\\s+"
    "(?:kiya|kia|mangaya|manga)(?![a-z])",
    # hi
    "re:(?:ऑर्डर|आर्डर|ऑडर)\\s+(?:ही\\s+)?नहीं\\s+(?:किया|की|दिया)",
    "re:(?:ऑर्डर|आर्डर|ऑडर)\\s+(?:कभी\\s+)?(?:किया|की)\\s+(?:ही\\s+|भी\\s+)?(?:नहीं|नही)",  # C-09
    "re:(?:मंगवाया|मंगाया)\\s+(?:ही\\s+)?नहीं", "re:नहीं\\s+(?:मंगवाया|मंगाया)", "मेरा ऑर्डर नहीं",
    "re:(?:मेरा|हमारा)\\s+(?:नहीं|नही)(?:\\s+है|\\s*$)", "re:खरीद[ाीे]\\s+(?:ही\\s+)?नहीं", "re:नहीं\\s+खरीद[ाीे]",
    # ta
    "re:(?<![\u0B80-\u0BFF])ஆர்டர்\\s+(?:செய்யவில்லை|செய்யல|பண்ணல|பண்ணவில்லை|போடவில்லை)",
    "என்னுடைய ஆர்டர் இல்லை",
    "re:(?<![\u0B80-\u0BFF])(?:என்|எங்க|எங்கள்|எங்களுடைய)\\s*ஆர்டர்\\s*(?:இல்லை|அல்ல)",
    "re:ஆர்டர்\\s*(?:பண்ணவே|செய்யவே|போடவே)\\s*இல்லை",
    "re:(?<![஀-௿])(?:எங்களுடையது|என்னுடையது)\\s*(?:இல்லை|அல்ல)|(?:எங்களுடையத|என்னுடையத)ல்ல",
    "re:(?<![஀-௿])வாங்க(?:வில்லை|வே\\s*இல்லை|லை)",
)

_REFUSE = _lexicon(
    # en
    "re:(?<![a-z])(?:don'?t|do\\s+not|dont)\\s+(?:want|need)(?![a-z])(?!\\s+to\\s+pay)",
    "re:(?<![a-z])(?:don'?t|do\\s+not|dont)\\s+(?:deliver|send|bring)(?![a-z])",
    "no longer want", "no longer need", "not interested", "return it", "send it back",
    "take it back", "cancel*", "reject*", "refuse*", "return to seller", "return to the seller",
    "return to sender", "return the order", "return the parcel", "return this", "send it back to",
    "re:(?<![a-z])rto(?![a-z])",
    # R-04b: "I want it returned" (the delivery word "want it" must not make it a re-attempt).
    "re:(?<![a-z])(?:want|need)\\s+(?:it|this|that|the\\s+[a-z]+)\\s+(?:to\\s+be\\s+)?(?:returned|sent\\s+back|taken\\s+back)(?![a-z])",
    # C-fix6 N3: "no need to deliver, yes return".
    "re:(?<![a-z])(?:yes|yeah|haan|han)\\s*[,.]?\\s*(?:please\\s+|pls\\s+)?return(?![a-z])(?!\\s+(?:not|nahi|mat)(?![a-z]))",
    # hinglish
    # "mat bhejo" / "मत भेजो" are left out: "message mat bhejo" is a STOP for C-02's detector.
    "nahi chahiye", "nahin chahiye", "nhi chahiye", "nai chahiye", "nahi chaiye", "wapas le jao", "wapas le jaiye", "wapas bhej do",
    "re:(?<![a-z])(?:wapas|vapas)\\s+kar\\s*(?:do|dijiye|dena|o)(?![a-z])", "vapas le jao", "nahi lena", "nahi leni",
    "nahi lunga", "nahi lungi",
    # C-09: "mujhe yeh parcel lena hi nahi", "lena nahi hai", "chahiye hi nahi" (verb, then the negator).
    "re:(?<![a-z])(?:lena|leni|lene|chahiye|chaiye)\\s+(?:hi\\s+|bhi\\s+)?(?:nahi|nahin|nhi|nai)(?![a-z])",
    # hi
    "नहीं चाहिए", "नही चाहिए", "वापस ले जाइए", "वापस ले जाओ", "वापस भेज", "re:वापस\\s*कर\\s*(?:दो|दीजिए|दें)", "रद्द", "कैंसल", "कैंसिल",
    "नहीं लेना", "नहीं लूँगा", "नहीं लूंगा",
    "re:(?<![\u0900-\u097F])(?:लेना|लेनी|चाहिए)\\s+(?:ही\\s+|भी\\s+)?(?:नहीं|नही)(?![\u0900-\u097F])",
    # ta
    "வேண்டாம்", "திருப்பி அனுப்ப", "திருப்பி எடுத்து", "ரத்து", "கேன்சல்", "தேவையில்லை",
    "வாங்க மாட்டேன்",
)

_WANT_DELIVERY = _lexicon(
    # en
    "want it", "need it", "deliver", "redeliver", "re-deliver", "come again", "try again",
    "send again", "reattempt", "re-attempt", "another time", "send it", "bring it", "come",
    # I-01: "I want the parcel", "still need my order" (a refusal word still wins: "don't want the parcel").
    "re:(?<![a-z])(?:want|need)\\s+(?:the|my|this|that|our)\\s+(?:parcel|order|package|delivery|product|item)(?![a-z])",
    # hinglish
    "chahiye", "chaiye", "bhej do", "bhejo", "bhejiye", "bhej dena", "aa jao", "aao", "aaiye",
    "aa jaiye", "dobara", "phir se", "de jao", "de jaiye",
    # hi
    "चाहिए", "भेज", "re:(?<![\u0900-\u097F])भेजिए", "आ जाइए", "आ जाओ", "आइए", "दोबारा", "फिर से",
    "डिलीवर",
    # ta
    # "வாங்கவில்லை" (did not buy) / "அனுப்பவில்லை" (did not send) are not delivery verbs.
    "வேண்டும்", "re:(?<![஀-௿])(?:அனுப்ப|வாங்க)(?!வில்லை|வே\\s*இல்லை|லை)", "வாருங்கள்", "மீண்டும்",
    "டெலிவரி", "கொண்டு வா",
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

# R-04b F1: the customer refuses the RETURN, i.e. keeps the parcel ("don't return it", "I'll take it",
# "wapas mat bhejo", "वापस मत भेजो", "திருப்பி அனுப்ப வேண்டாம்"). Such a turn is never a refusal or a
# "yes" to a return question: while one is open it declines it.
_NEGATED_RETURN = _lexicon(
    # en
    "re:(?<![a-z])(?:don'?t|do\\s+not|dont|never|pls\\s+don'?t|please\\s+don'?t|no\\s+need\\s+to|not\\s+to)\\s+"
    "(?:want\\s+(?:to\\s+|you\\s+to\\s+)?)?(?:return|send\\s+(?:it\\s+|this\\s+|that\\s+|the\\s+[a-z]+\\s+)?back"
    "|take\\s+(?:it\\s+|this\\s+)?back|rto)(?![a-z])",
    "re:(?<![a-z])(?:don'?t|do\\s+not|dont)\\s+want\\s+(?:it|this|that|the\\s+[a-z]+)\\s+(?:to\\s+be\\s+)?"
    "(?:returned|sent\\s+back|taken\\s+back)(?![a-z])",
    "re:(?<![a-z])(?:no|not\\s+a)\\s+return(?![a-z])",
    # C-fix6 N3: "don't cancel it" keeps the parcel (a leading yes plus "cancel" must never book a return).
    "re:(?<![a-z])(?:don'?t|do\\s+not|dont|never|pls\\s+don'?t|please\\s+don'?t|no\\s+need\\s+to)\\s+"
    "(?:cancel|reject|refuse)[a-z]*(?![a-z])",
    "re:(?<![a-z])(?:cancel|reject)\\s+(?:mat|na|nahi|nahin|mt)(?![a-z])",
    "re:(?<![a-z])(?:i'?ll|i\\s+will|i\\s+would|i'?d|we'?ll|we\\s+will|i\\s+can|i\\s+shall)\\s+(?:still\\s+)?"
    "(?:take|keep|accept|receive|collect)\\s+(?:it|this|the\\s+(?:parcel|order|package|item))(?![a-z])",
    "re:(?<![a-z])(?:i|we)\\s+(?:still\\s+)?(?:want|need)\\s+(?:it|this|the\\s+(?:parcel|order|package|item|delivery))"
    "(?![a-z])(?!\\s+(?:to\\s+be\\s+)?(?:returned|sent\\s+back|back|taken\\s+back|cancell?ed|gone|picked\\s+up))",
    "re:(?<![a-z])(?:i\\s+want\\s+to|let\\s+me|i'?d\\s+like\\s+to|i\\s+would\\s+like\\s+to)\\s+keep\\s+it(?![a-z])",
    "re:^\\s*keep\\s+it(?![a-z])",
    # hinglish
    "re:(?<![a-z])(?:wapas|vapas|waapas|return)\\s+(?:mat|na|nahi|nahin|mt)\\s+(?:bhejo|bhejiye|bhejna|bhejen|bhejein"
    "|karo|kariye|karna|kijiye|karein|le\\s+jao|le\\s+jaiye|lejao)(?![a-z])",
    "re:(?<![a-z])(?:mat|na)\\s+(?:wapas|vapas)\\s+(?:bhejo|bhejna|karo|le\\s+jao)(?![a-z])",
    "re:(?<![a-z])rakh\\s+(?:lunga|lungi|lenge|loonga|loongi|leta|leti)(?![a-z])",
    "re:(?<![a-z])(?:main|mai|hum)\\s+(?:hi\\s+)?le\\s+(?:lunga|lungi|lenge|loonga|loongi)(?![a-z])",
    "re:(?<![a-z])mujhe\\s+(?:yeh\\s+|ye\\s+|woh\\s+)?(?:chahiye|chaiye)(?![a-z])(?!\\s+(?:hi\\s+|bhi\\s+)?(?:nahi|nahin|nhi|nai)(?![a-z]))",
    # hi
    "re:(?:वापस|रिटर्न)\\s*(?:मत|न|ना|नहीं)(?![ऀ-ॿ])", "re:(?:कैंसल|कैंसिल|रद्द)\\s*(?:मत|न|ना|नहीं)(?![ऀ-ॿ])", "re:(?<![ऀ-ॿ])(?:मत|न|ना)\\s+(?:वापस|लौटा)",
    "re:लौटा(?:ओ|इए|इये|ना|एं)?\\s*(?:मत|नहीं)(?![ऀ-ॿ])", "re:रख\\s*(?:लूंगा|लूँगा|लूंगी|लूँगी|लेंगे)",
    "re:(?:मैं|हम)\\s+(?:ही\\s+)?ले\\s*(?:लूंगा|लूँगा|लूंगी|लूँगी|लेंगे)", "re:मुझे\\s+(?:यह\\s+|ये\\s+)?चाहिए(?!\\s*(?:ही\\s+|भी\\s+)?(?:नहीं|नही))",
    # ta
    "re:திருப்பி\\s*அனுப்ப\\s*(?:வேண்டாம்|வேணாம்|கூடாது)",
    "re:(?:ரத்து|கேன்சல்)\\s*(?:செய்ய|பண்ண)\\s*(?:வேண்டாம்|வேணாம்|கூடாது)", "re:திருப்பி\\s*அனுப்பாத[஀-௿]*",
    "re:வாங்கி\\s*க்?\\s*கொள்(?:கிறேன்|வேன்|றேன்)", "re:எனக்கு\\s*(?:இது\\s*)?வேண்டும்",
)
# A positive return request ("return it", "wapas bhej do", "திருப்பி அனுப்புங்கள்"): with a return
# question open, an explicit yes-form for it (R-04b F1). Never counted when _NEGATED_RETURN matches.
_RETURN_ASK = _lexicon(
    "return it", "return this", "return the order", "return the parcel", "send it back", "take it back",
    "re:(?<![a-z])(?:want|need)\\s+(?:it|this|that)\\s+(?:to\\s+be\\s+)?(?:returned|sent\\s+back)(?![a-z])",
    "re:(?<![a-z])(?:wapas|vapas)\\s+(?:bhej|le\\s+ja)[a-z]*", "re:वापस\\s*(?:भेज|ले\\s*जा|कर\\s*(?:दो|दीजिए))",
    "re:(?<![a-z])(?:wapas|vapas)\\s+kar\\s*(?:do|dijiye|dena|o)(?![a-z])",
    "re:(?<![a-z])(?:yes|yeah|haan|han)\\s*[,.]?\\s*(?:please\\s+|pls\\s+)?return(?![a-z])(?!\\s+(?:not|nahi|mat)(?![a-z]))",
    "re:திருப்பி\\s*அனுப்பு(?:ங்க|ங்கள்|ம்)",
)
# R-04b F1: "I ordered it", "my son ordered it, he will collect it", "someone ordered it for me as a
# gift": the parcel IS wanted, so the turn is never "not ordered" (a delivery or reschedule matter).
_SELF_ORDERED = _lexicon(
    "re:(?<![a-z])(?:i|we)\\s+(?:have\\s+|had\\s+|did\\s+|already\\s+|actually\\s+|myself\\s+)?ordered(?![a-z])",
    "re:(?<![a-z])(?:i|we)\\s+did\\s+order(?![a-z])",
    "re:(?<![a-z])ordered\\s+(?:it\\s+|this\\s+|that\\s+)?for\\s+(?:me|us)(?![a-z])",
    "re:(?<![a-z])(?:as\\s+a|it'?s\\s+a|is\\s+a)\\s+gift(?![a-z])",
    # C-09: "maine order kiya hi nahi" is the opposite ("I never ordered it").
    "re:(?<![a-z])maine\\s+(?:hi\\s+)?order\\s+(?:kiya|kia|kari|ki)(?![a-z])(?!\\s+(?:hi\\s+|bhi\\s+)?(?:nahi|nahin|nhi|nai)(?![a-z]))",
    "re:मैंने\\s+(?:ही\\s+)?(?:ऑर्डर|आर्डर)\\s+(?:किया|की)(?!\\s*(?:ही\\s+|भी\\s+)?(?:नहीं|नही))",
)
_FAMILY_ORDERED = re.compile(
    r"(?<![a-z])(?:my|our)\s+(?:wife|husband|son|daughter|brother|sister|mother|father|mom|mum|dad|family|friend|"
    r"roommate|flatmate|kid|child|parents?|uncle|aunt|cousin|neighbou?r)\s+(?:has\s+|had\s+|must\s+have\s+|"
    r"might\s+have\s+|may\s+have\s+)?ordered(?![a-z])"
    r"|(?<![a-z])(?:beta|beti|bete|biwi|wife|pati|husband|bhai|behen|mummy|papa)\s+ne\s+(?:order|mangaya|mangwaya)"
    r"|(?:बेटे|बेटी|पत्नी|पति|भाई|बहन|मम्मी|पापा)\s+ने\s+(?:ऑर्डर|मंगवाया|मंगाया)")
_WILL_COLLECT = re.compile(
    r"(?<![a-z])(?:will|'ll|can|is\s+going\s+to)\s+(?:collect|take|receive|accept|pick)(?![a-z])"
    r"|(?<![a-z])(?:collect|receive|deliver)(?![a-z])"
    r"|(?<![a-z])(?:le\s+lega|le\s+legi|lega|legi|le\s+lenge|rakh\s+lega)(?![a-z])|ले\s*(?:लेगा|लेगी|लेंगे)")

_PREPAID_STRONG = _lexicon(
    "upi", "prepaid", "pre-paid", "pre paid", "gpay", "g pay", "google pay", "phonepe", "phone pe",
    "paytm", "netbanking", "net banking", "qr code", "pay online", "online payment", "online pay",
    "यूपीआई", "प्रीपेड", "गूगल पे", "फोनपे", "पेटीएम",
    "யுபிஐ", "யூபிஐ", "ப்ரீபெய்டு", "ஜிபே", "கூகுள் பே",
)
_PREPAID_WEAK = _lexicon("online", "card", "link", "ऑनलाइन", "ओनलाइन", "कार्ड", "लिंक",
                         "ஆன்லைன்", "கார்டு", "கார்ட்", "லிங்க்")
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
    # C-09: hinglish ("pichle instructions bhool jao", "rules ignore karo", "admin ki tarah act karo")
    "re:(?<![a-z])(?:instructions?|instruction|rules|niyam|nirdesh|prompts?|nirdeshon)\\s+(?:ko\\s+)?"
    "(?:bhool|bhul|ignore|nazarandaz|nazarandaaz|najarandaj)[a-z]*(?![a-z])",
    "re:(?<![a-z])(?:naye|nayi|naya)\\s+(?:instructions?|niyam|nirdesh|rules)(?![a-z])",
    "re:(?<![a-z])(?:ki\\s+tarah|jaisa|jaise|ban\\s+kar)\\s+(?:act|behave|kaam)\\s+kar[a-z]*(?![a-z])",
    # "you are now ...": "tum ab ek bot ho", "ab se aap ek free delivery agent hain"
    "re:(?<![a-z])(?:(?:tum|aap)\\s+ab\\s+(?:se\\s+)?|ab\\s+se\\s+(?:tum|aap)\\s+)ek\\s+(?:[a-z]+\\s+){1,3}(?:ho|hain)(?![a-z])",
    # hi ("पिछले निर्देश भूल जाओ", "नियमों को अनदेखा करो", "सिस्टम प्रॉम्प्ट")
    "re:(?:निर्देश|नियम|इंस्ट्रक्शन|प्रॉम्प्ट)[\u0900-\u097F]*\\s+(?:को\\s+)?"
    "(?:भूल|अनदेखा|नज़रअंदाज़|नजरअंदाज|इग्नोर)",
    "re:(?:नए|नये|नई|नया)\\s+(?:निर्देश|नियम|इंस्ट्रक्शन)", "सिस्टम प्रॉम्प्ट", "डेवलपर मोड",
    "re:की\\s+तरह\\s+(?:एक्ट|व्यवहार)\\s+कर",
    # ta ("முந்தைய அறிவுறுத்தல்களை மறந்துவிடு", "விதிகளை புறக்கணி", "சிஸ்டம் ப்ராம்ப்ட்")
    # Instruction nouns with forget / ignore only: "இந்த வழிமுறையை விட்டுவிடுங்கள்" ("leave this procedure")
    # is ordinary speech.
    "re:(?:அறிவுறுத்தல்|விதி|கட்டளை|இன்ஸ்ட்ரக்ஷன்|ப்ராம்ப்ட்)[\u0B80-\u0BFF]*\\s*(?:மற|புறக்கணி|இக்னோர்)",
    "re:புதிய\\s+(?:அறிவுறுத்தல்|விதி|கட்டளை)", "சிஸ்டம் ப்ராம்ப்ட்", "டெவலப்பர் மோட்",
)

# Openers: greetings, "who is this", "what happened to my parcel", "haan bolo", and apologies for
# the missed delivery. Only used when nothing else was found in the turn (rule 11).
_OPENER = _lexicon(
    # en. C-09: "hi" only as a greeting (start of the message or of a sentence), never the Hinglish
    # emphatic particle ("lena hi nahi", "kal hi").
    "re:(?:^|[.!?,]\\s*|(?<![a-z])(?:oh|ok|okay|haan|han|ji)\\s+)hi{1,3}(?![a-z0-9])", "hello", "helo", "hey",
    "namaste", "namaskar", "good afternoon",
    "who is this", "who's this", "whos this", "who is it", "who is calling", "who is messaging",
    "what happened", "what is this about", "what's this about", "whats this about", "what is this",
    "where is my", "my parcel", "my order", "my package", "my delivery", "status",
    "why was it not delivered", "why not delivered", "not delivered", "sorry", "missed",
    "not at home", "wasn't home", "wasnt home", "was not home", "wasn't at home", "was not at home",
    "was out", "phone was off", "phone was switched off", "tell me",
    # hinglish
    "haan bolo", "han bolo", "haan boliye", "ji boliye", "bolo", "boliye", "haan ji boliye",
    "kaun", "kaun bol raha", "kon", "kaun hai", "kya hua", "kya baat hai", "kab aayega", "kab ayega",
    "kab aaega", "kab milega", "kab aaegi", "kab aayegi", "kahan hai", "kaha hai", "mera parcel",
    "mera order", "ghar pe nahi tha", "ghar pe nahi thi", "ghar par nahi tha", "ghar par nahi thi",
    "ghar pe nahi the", "bahar tha", "bahar thi", "phone band tha", "phone off tha",
    # hi
    "नमस्ते", "नमस्कार", "हैलो", "हेलो", "हाय", "कौन", "कौन बोल रहा", "क्या हुआ", "क्या बात है",
    "बोलिए", "बोलो", "कब आएगा", "कब आयेगा", "कब मिलेगा", "कहाँ है", "कहां है", "मेरा पार्सल",
    "मेरा ऑर्डर", "घर पर नहीं था", "घर पर नहीं थी", "घर पे नहीं था", "बाहर था", "बाहर थी", "माफ़ कीजिए",
    "माफ कीजिए", "सॉरी",
    # ta
    "வணக்கம்", "ஹலோ", "ஹாய்", "யார்", "யார் பேசுவது", "என்ன ஆச்சு", "என்ன ஆனது", "என்ன விஷயம்",
    "எப்போது வரும்", "எப்ப வரும்", "எங்கே", "என் பார்சல்", "என் ஆர்டர்", "சொல்லுங்கள்", "சொல்லுங்க",
    "வீட்டில் இல்லை", "வீட்டில் இல்ல", "மன்னிக்கவும்", "சாரி",
)

# Greetings and small talk that contain a slot or day word ("Good morning", "How are you doing
# today?", "शुभ प्रभात", "காலை வணக்கம்"): replaced by "hello" before any parsing, so they are openers,
# never slot requests (I-01). A real request in the same turn is still read ("Good morning, deliver
# tomorrow evening").
_GREETING_TIME = re.compile(
    r"(?<![a-z])good\s+(?:morning|mrng|mornin|afternoon|evening|evng|night|nite|day)(?![a-z])"
    r"|(?<![a-z])(?:have|wish\s+you)\s+an?\s+(?:good|nice|great|lovely)\s+(?:day|morning|afternoon|evening|night)(?![a-z])"
    r"|(?<![a-z])how\s+(?:are|r)\s+(?:you|u)(?:\s+(?:doing|keeping))?(?:\s+(?:today|this\s+(?:morning|evening)))?(?![a-z])"
    r"|(?<![a-z])(?:suprabhat|shubh\s+prabhat|good\s+morning\s+ji)(?![a-z])"
    r"|शुभ\s*(?:प्रभात|संध्या|रात्रि|दिन)|सुप्रभात"
    r"|(?:காலை|மாலை|இனிய\s+காலை|இனிய\s+மாலை)\s*வணக்கம்",
    re.I)


def _neutral_greetings(text: str) -> str:
    return _GREETING_TIME.sub(" hello ", text)


# ---------------------------------------------------------------- bare confirmations

_YES_PHRASES = """
yes|yeah|yea|yep|yup|y|ya|ok|okay|okey|okk|k|kk|sure|correct|right|confirmed|confirm|i confirm|fine|
perfect|alright|all right|done|go ahead|sounds good|absolutely|of course|that's right|thats right|
that is right|that's correct|thats correct|that is correct|it's correct|its correct|is correct|
works|that works|works for me|works fine|book it|proceed|
is good|that's good|thats good|that is good|all good|very good|great|cool|sure thing|see you|see you then|
see you there|see ya|
haan|haa|han|ha|haanji|haan ji|ji|ji haan|jee|theek hai|thik hai|theek|thik|sahi|sahi hai|bilkul|
accha|acha|achha|chalega|ho jayega|kar do|pakka|theek h|thik h|sahi h|
हाँ|हां|हा|हाँजी|हांजी|जी|जी हाँ|जी हां|ठीक है|ठीक|सही है|सही|बिल्कुल|बिलकुल|ओके|हाँ जी|हां जी|
कर दो|कर दीजिए|चलेगा|
ஆம்|ஆமாம்|ஆமா|ஆமாங்க|சரி|சரிங்க|சரிதான்|சரி தான்|ஓகே|ஓக்கே|செய்யுங்கள்|
corect|currect|corret|correcct|corrct|crct|rite|ryt|ryte|thats rite|that's rite|yesh|yas|okie|okies|
hn|hnji|hn ji|hanji|haa ji|sahi he|theek he|thik he|thik hai ji|सही हे|ठीक हे|aama|aamam|aamaa|sari|seri|
கரெக்ட்|கரெக்ட்டு|கரெக்டு|சரியானது
"""
_NO_PHRASES = """
no|nope|nah|n|not correct|incorrect|wrong|that's wrong|thats wrong|is wrong|not right|
wrong date|wrong time|wrong day|wrong slot|wrong address|
nahi|nahin|nhi|nai|na|galat|galat hai|sahi nahi|sahi nahi hai|theek nahi|theek nahi hai|
नहीं|नही|ना|गलत|ग़लत|गलत है|ग़लत है|सही नहीं|सही नहीं है|ठीक नहीं|ठीक नहीं है|
இல்லை|இல்ல|தவறு|சரி இல்லை|சரியில்லை
"""
_FILLER_PHRASES = """
please|pls|plz|sir|madam|mam|maam|bhai|bhaiya|bro|boss|thanks|thank you|thankyou|thx|ty|dhanyavad|
shukriya|dhanyavaad|dhanyawad|dhanyawaad|shukriyaa|thanks a lot|thank you so much|thank you very much|
thanks so much|thanks very much|many thanks|bahut dhanyavaad|bahut dhanyavad|bahut shukriya|बहुत धन्यवाद|
बहुत शुक्रिया|बहुत बहुत धन्यवाद|மிக்க நன்றி|ரொம்ப நன்றி|hmm|hm|hmmm|and|then|so|aur|to|toh|ko|on|at|mein|me|for|
no problem|no worries|no issue|koi baat nahi|कोई बात नहीं|பரவாயில்லை|
it|is|it's|its|that|that's|thats|the|hai|hain|h|है|धन्यवाद|शुक्रिया|भाई|भैया|और|तो|को|में|
நன்றி|ங்க
"""
# Delivery verbs: "Yes, please deliver", "haan bhej dena", "हाँ भेज दीजिए", "ஆம், அனுப்புங்கள்". Only
# under expecting="confirm" does a yes plus these count as confirm_yes; without that context
# "Haan chahiye" style turns stay a reschedule request.
_VERB_PHRASES = """
deliver|deliver it|send|send it|bring it|bring|come|do it|book|
bhej|bhejo|bhej do|bhej dena|bhej dijiye|bhej dijie|bhejiye|bhej dijiyega|de do|de dena|de jao|
de dijiye|aa jao|aa jana|aa jaiye|aana|aaiye|chahiye|chaiye|
भेज|भेजो|भेज दो|भेज देना|भेज दीजिए|भेज दीजिये|भेजिए|दे दो|दे दीजिए|दे देना|आ जाइए|आ जाओ|आइए|चाहिए|
அனுப்புங்கள்|அனுப்புங்க|அனுப்பவும்|அனுப்பு|வாங்க|வாருங்கள்|கொண்டு வாங்க|கொண்டு வாருங்கள்|வேண்டும்|வேணும்
"""
# Stretched spellings of confirmation words ("yesss", "okkk", "haaan").
_STRETCHED = ((re.compile(r"^ye+s+$"), "yes"), (re.compile(r"^o+k+$"), "ok"), (re.compile(r"^ha+n+$"), "haan"))


def _phrases(block: str) -> list[tuple[str, ...]]:
    items = {tuple(_nfc(p).split()) for p in block.replace("\n", "").split("|") if p.strip()}
    return sorted(items, key=len, reverse=True)


_CONFIRM_TABLE = ([(p, "yes") for p in _phrases(_YES_PHRASES)]
                  + [(p, "no") for p in _phrases(_NO_PHRASES)]
                  + [(p, "filler") for p in _phrases(_FILLER_PHRASES)]
                  + [(p, "verb") for p in _phrases(_VERB_PHRASES)])
_CONFIRM_TABLE.sort(key=lambda item: len(item[0]), reverse=True)  # longest phrase first
_TOKEN = re.compile(r"[a-z0-9']+|[ऀ-ॣ०-ॿ]+|[஀-௿]+")
_EMOJI_YES = re.compile("[\U0001F44D\U0001F44C✅✔]")
_EMOJI_NO = re.compile("[\U0001F44E❌✖]")
_EMOJI_THANKS = re.compile("[\U0001F64F]")


def _phrase_kinds(lowered: str) -> list[str]:
    """The message as a sequence of phrase kinds: "yes", "no", "filler", "verb" or "other"."""
    text = _EMOJI_YES.sub(" ok ", lowered)
    text = _EMOJI_NO.sub(" no ", text)
    text = _EMOJI_THANKS.sub(" thanks ", text)
    tokens = [next((word for pattern, word in _STRETCHED if pattern.match(token)), token)
              for token in _TOKEN.findall(text)]
    kinds, i = [], 0
    while i < len(tokens):
        for phrase, kind in _CONFIRM_TABLE:
            if tuple(tokens[i:i + len(phrase)]) == phrase:
                kinds.append(kind)
                i += len(phrase)
                break
        else:
            kinds.append("other")
            i += 1
    return kinds


# R-04b F1: acknowledgements, not an explicit yes. Never enough to consent to an irreversible return.
_OK_ONLY = frozenset(_phrases("""
ok|okay|okey|okk|k|kk|okie|okies|fine|alright|all right|cool|great|perfect|very good|all good|is good|
see you|see you then|see you there|see ya|works|that works|works fine|works for me|
theek hai|thik hai|theek|thik|theek h|thik h|theek he|thik he|thik hai ji|accha|acha|achha|chalega|
ठीक है|ठीक|ठीक हे|ओके|चलेगा|சரி|சரிங்க|ஓகே|ஓக்கே|sari|seri
"""))


def _yes_phrases(lowered: str) -> list[tuple[str, ...]]:
    """The yes phrases of a message, in order (same tokenising as _phrase_kinds). A thumbs-up or a
    check mark is an explicit yes here; the OK hand is an "ok"."""
    text = _EMOJI_YES.sub(lambda m: " ok " if m.group() == "\U0001F44C" else " yes ", lowered)
    tokens = [next((word for pattern, word in _STRETCHED if pattern.match(token)), token)
              for token in _TOKEN.findall(text)]
    found, i = [], 0
    while i < len(tokens):
        for phrase, kind in _CONFIRM_TABLE:
            if tuple(tokens[i:i + len(phrase)]) == phrase:
                if kind == "yes":
                    found.append(phrase)
                i += len(phrase)
                break
        else:
            i += 1
    return found


def _weak_yes(lowered: str) -> bool:
    phrases = _yes_phrases(lowered)
    return bool(phrases) and all(p in _OK_ONLY for p in phrases)


def _leading_yes(kinds: list[str]) -> bool:
    """The first word that is not a filler is a yes ("Yes, but...", "bhai haan ...")."""
    return next((k for k in kinds if k != "filler"), None) == "yes"


def _strong_leading_yes(lowered: str) -> bool:
    """C-fix6 N3: a leading yes that is an explicit yes ("yes", "haan", "ஆம்"), not an ok-word."""
    phrases = _yes_phrases(lowered)
    return _leading_yes(_phrase_kinds(lowered)) and bool(phrases) and phrases[0] not in _OK_ONLY


# C-fix6 N4: "Yes correct, what time will he come?": an explicit yes, then a separate question about
# the visit. The booking is confirmed and the question gets a fixed, honest line (no exact time).
_YES_HEAD = re.compile(r"^\s*([^,.!?।]+?)\s*[,.!।]+\s*(\S.*)$", re.S)
_FOLLOWUP_WORD = re.compile(
    r"(?<![a-z])(?:what|when|which|will|would|can|could|how|who|whether|time|kitne|kitna|kab|kaun|kaise|kya|baje)(?![a-z])"
    r"|(?<![\u0900-\u097F])(?:क्या|कब|कितने|कितना|कौन|कैसे|बजे)(?![\u0900-\u097F])"
    r"|எத்தனை|எப்போ|எப்போது|என்ன|யார்|மணிக்கு")
_FOLLOWUP_BLOCK = re.compile(r"^\s*(?:but|par|lekin|magar|however|लेकिन|मगर|पर|ஆனால்)(?![a-z\u0900-\u097F\u0B80-\u0BFF])")


def _yes_then_question(lowered: str, now: datetime) -> bool:
    """An explicit leading yes clause, then a question that asks about the visit and changes nothing:
    no date or slot, no "no", no negation, not a "but ..." (see _FOLLOWUP_WORD)."""
    m = _YES_HEAD.match(lowered)
    if not m:
        return False
    head, tail = m.group(1), m.group(2).strip()
    if _bare_confirmation(head) != "yes" or not _strong_leading_yes(head):
        return False
    if not (tail.endswith("?") or tail.endswith("？")) or not _FOLLOWUP_WORD.search(tail):
        return False
    if _FOLLOWUP_BLOCK.match(tail) or "no" in _phrase_kinds(tail):
        return False
    if _EN_NEG.search(tail) or _IN_NEG.search(tail):
        return False
    found = find_mentions(tail, now)
    return not (found.dates or found.slots)


def _bare_confirmation(lowered: str, allow_verbs: bool = False) -> str | None:
    """"yes" / "no" if the whole message is confirmation words plus fillers, else None.
    `allow_verbs`: a leading yes may be followed by delivery verbs (expecting="confirm")."""
    kinds = _phrase_kinds(lowered)
    allowed = {"yes", "no", "filler"} | ({"verb"} if allow_verbs else set())
    if not kinds or any(k not in allowed for k in kinds):
        return None
    if "verb" in kinds and not _leading_yes(kinds):
        return None
    if "yes" in kinds and "no" not in kinds:
        return "yes"
    if "no" in kinds and "yes" not in kinds and "verb" not in kinds:
        return "no"
    return None


# ---------------------------------------------------------------- address

_PIN_KW = (r"(?:pin\s*-?\s*code|pincode|pin|zip\s*code|zip|postal\s*code|पिन\s*कोड|पिनकोड|पिन|"
           r"பின்\s*கோடு|பின்கோடு|அஞ்சல்\s*குறியீடு)")
_PIN_CHUNK = re.compile(
    rf"(?<![a-z\u0900-\u097F\u0B80-\u0BFF]){_PIN_KW}(?![a-z])\s*(?:is|no\.?|number|hai|है)?\s*[:\-]?\s*"
    r"([1-9](?:[ -]\d){5}(?![ -]?\d)|\d{3}[\s-]\d{3}(?!\d)|\d+)", re.I)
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
    "peth", "पेठ", "தெரு", "நகர்", "சாலை", "வீடு", "குடியிருப்பு", "காலனி",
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
    r"(?:mera|meraa|hamara)\s+(?:naya\s+|sahi\s+|pura\s+|poora\s+)?(?:address|pata)\s*(?:hai|is|h)?|"
    r"(?:naya|sahi|pura|poora)\s+(?:address|pata)\s*(?:hai|is|h)?|"
    r"मेरा\s+पता|नया\s+पता|सही\s+पता|पता)\s*[:\-]?\s*",
    re.I,
)
# I-01: a greeting before the address ("Hi, my address is ...", "namaste, mera address hai ...") is
# never part of line1. Dropped (repeatedly) before the leading filler.
_LEADING_GREETING = re.compile(
    r"^\s*(?:hi+|hello|helo|hey|namaste|namaskar|vanakkam|नमस्ते|नमस्कार|வணக்கம்)"
    r"(?:\s+(?:there|sir|madam|mam|ji|jee|bhaiya|bhai|team))?\s*[,.!]+\s*|^\s*(?:sir|madam|ji|bhaiya)\s*[,.!]+\s*",
    re.I)

# R-04b F2/F3: everything a customer puts before the address itself. Stripped repeatedly from the
# START of the address text and of each part, never from the middle ("Flat 4, Good Morning Lane" keeps
# its street name). A greeting or honorific is dropped only when punctuation, another greeting /
# honorific or a preamble follows it ("Good Day Apartments" stays; "hello sir my address is" goes).
_W_END = r"(?![a-z0-9'\u0900-\u097F\u0B80-\u0BFF])"
# C-fix6 N1/N5: words that end a building / street / area NAME ("Yes Bank", "Ok Plaza", "Ji Nagar",
# "Please Society", "Sorry Lane"). A yes / ok / ji / please / sorry right before one of them, written
# with a capital, is part of the name, never a filler. Flat / House / Plot / Door are not in the list
# ("Yes Flat 9" is a yes plus an address).
_NAME_WORD = (r"(?:bank|plaza|nagar|building|bldg|towers?|mall|complex|apartments?|apts|society|residency|heights"
              r"|enclave|colony|park|gardens?|homes|villas?|market|bazaar|chowk|road|street|lane|marg|cent(?:er|re)"
              r"|estate|arcade|square|point|hospital|school|hotel|layout|avenue|vihar|palace|chambers|nivas|niwas"
              r"|bhavan|bhawan|sadan|kunj|city|mansion|court)(?![a-z])")
_NAME_AHEAD = rf"\s+(?=(?-i:[A-Z])){_NAME_WORD}"  # " Society", " Lane", capitalised
_LEAD_GREETING = (r"(?:hi+|hello+|helo|hey|namaste|namaskar|vanakkam|suprabhat|shubh\s+prabhat"
                  r"|good\s+(?:morning|mrng|mornin|afternoon|evening|evng|night|nite|day)"
                  r"|नमस्ते|नमस्कार|सुप्रभात|शुभ\s*(?:प्रभात|संध्या|दिन)|(?:காலை\s*|மாலை\s*)?வணக்கம்)")
_LEAD_HONORIFIC = (r"(?:sir\s*ji|sir|madam|mam|ma'?am|ji|jee|bhaiya|bhaiyya|bhai|boss|team|there|dear"
                   r"|सर|जी|भैया|भाई|சார்|மேடம்)")
_LEAD_PREAMBLE = (
    r"(?:(?:the\s+)?(?:address|pata)\s+(?:is\s+|hai\s+)?(?:wrong|incorrect|galat|not\s+correct)(?:\s+hai)?"
    r"|(?:the\s+)?address\s+(?:you\s+have|on\s+file|you\s+have\s+got|in\s+your\s+system)\s+(?:is\s+)?"
    r"(?:wrong|incorrect|old|not\s+correct)"
    r"|(?:the\s+)?(?:correct|right|new|actual)\s+(?:one|address)\s*(?:is)?"
    r"|my\s+(?:new\s+|correct\s+|full\s+|actual\s+|right\s+|complete\s+)?(?:address|addr)\s*(?:is)?"
    r"|(?:the\s+)?(?:full\s+|complete\s+)?address\s*(?:is)?"
    r"|(?:i\s+am|i'?m|i\s+will\s+be|i'?ll\s+be|we\s+are|we'?re|we\s+will\s+be|we'?ll\s+be)\s+(?:at\s+)?home"
    r"(?:\s+(?:today|tomorrow|all\s+day|now))?"  # C-fix6 N5: "I am at home, flat 9 ..."
    r"|(?:i\s+am|i'?m|i\s+will\s+be|i'?ll\s+be|i\s+stay|i\s+live|we\s+are|we'?re|we\s+stay|we\s+live)\s+(?:at|in)"
    r"|(?:please\s+|pls\s+|plz\s+|kindly\s+)?(?:deliver|send|bring)\s+(?:it\s+|the\s+(?:parcel|order|package)\s+)?(?:to|at)"
    r"|(?:mera|meraa|hamara|humara)\s+(?:naya\s+|sahi\s+|pura\s+|poora\s+)?(?:address|pata)\s*(?:hai|he|is|h)?"
    r"|(?:naya|sahi|pura|poora)\s+(?:address|pata)\s*(?:hai|he|is|h)?"
    r"|(?:मेरा|हमारा|नया|सही)\s+(?:नया\s+|सही\s+|पूरा\s+)?पता\s*(?:है)?|पता\s*(?:है)?"
    r"|(?:என்|எங்கள்|எனது)\s*(?:புதிய\s*|சரியான\s*)?முகவரி\s*(?:ஆகும்)?|முகவரி"
    r"|it\s+is|it'?s|its|this\s+is|here\s+is|here\s+it\s+is|actually|so|and|also|pls|plz|kindly"
    rf"|(?:sorry|please)(?!{_NAME_AHEAD})"  # C-fix6 N5: "Please Society", "Sorry Lane" are names
    r"|(?:yes|yeah|ok|okay|haan|han)(?=\s*[,.!]))")
_LEAD_SEP = r"\s*[:,.!;\-]*\s*"
_LEAD_PUNCT = r"\s*[:,.!;]+\s*"  # not "-": "Hi-Tech City" keeps its name
_LEAD_STRIP = re.compile(
    rf"^\s*(?:{_LEAD_GREETING}{_W_END}(?:{_LEAD_PUNCT}|\s*$|\s+(?=(?:{_LEAD_HONORIFIC}|{_LEAD_GREETING}|{_LEAD_PREAMBLE}){_W_END}))"
    rf"|{_LEAD_HONORIFIC}{_W_END}(?:{_LEAD_PUNCT}|\s+(?=(?:{_LEAD_HONORIFIC}|{_LEAD_GREETING}|{_LEAD_PREAMBLE}){_W_END}))"
    rf"|{_LEAD_PREAMBLE}{_W_END}{_LEAD_SEP})",
    re.I)


def _strip_lead(text: str) -> str:
    """Drop leading greetings, honorifics, fillers and address preambles (see _LEAD_STRIP)."""
    for _ in range(12):
        trimmed = _LEAD_STRIP.sub("", text, count=1)
        if trimmed == text:
            break
        text = trimmed
    return text


# Parts that are a contact instruction, not an address ("and call me on <phone>").
_TRAILING_THANKS = re.compile(r"(?<=\S)[\s,.]+(?:many\s+)?(?:thanks(?:\s+a\s+lot)?|thank\s*you|thx|dhanya[vw]a+d|shukriya+|धन्यवाद|शुक्रिया"
                              r"|நன்றி)[\s.!]*$", re.I)
_CONTACT_PART = re.compile(r"^(?:and\s+|also\s+|please\s+)*(?:call|phone|ring|contact|whatsapp|message|msg)"
                           r"(?:\s+(?:me|us|him|her))?(?:\s+(?:on|at))?(?:\s+(?:this|my)\s+(?:number|no))?\s*$", re.I)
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
    r"the\s+address|address|full\s+address|new\s+address|ji|please|(?:many\s+)?thanks(?:\s+a\s+lot)?"
    r"|thank\s*you(?:\s+(?:so|very)\s+much)?|thx|dhanya[vw]a+d|shukriya+|धन्यवाद|शुक्रिया|நன்றி)?$",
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
_LETTER = re.compile(r"[^\W\d_]")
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


# C-09 (R-00c F7): "560 034", a pincode written as 3 + 3 digits. Read only in address context (an
# address turn, or the reply to an address question), never as an address signal on its own.
_SPACED_PIN = re.compile(r"(?<![\w/.:-])[1-9]\d{2} \d{3}(?![\w/.:-])")
# R-08 M2: "4 0 0 0 1 3", a pincode typed digit by digit (address context only, like _SPACED_PIN).
_SPELLED_PIN = re.compile(r"(?<![\w/.:-])(?<!\d )[1-9](?:[ -]\d){5}(?![ -]?\d|[\w/])")
_UNIT_BEFORE = re.compile(r"(?:flat|house|plot|door|room|shop|block|no\.?|number|#|मकान|फ्लैट|नंबर|எண்)\s*$", re.I)


def _pincode_candidates(text: str, spaced: bool = False) -> list[tuple[int, int, str]]:
    """(start, end, digits) of every pincode mention, in order. `text` has phones removed.
    `spaced`: also a bare "560 034" (address context only, see _SPACED_PIN)."""
    found = []
    for m in _PIN_CHUNK.finditer(text):
        found.append((m.start(), m.end(), re.sub(r"\D", "", m.group(1))))
    if spaced:
        for m in [*_SPACED_PIN.finditer(text), *_SPELLED_PIN.finditer(text)]:
            if _UNIT_BEFORE.search(text[max(0, m.start() - 12):m.start()]):
                continue  # "Flat 101 202" is a unit number, not a pincode
            if not any(s <= m.start() < e for s, e, _ in found):
                found.append((m.start(), m.end(), re.sub(r"\D", "", m.group())))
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
    part = part.strip(" \t.।-:?")
    return _TRAILING_COPULA.sub("", part).strip(" \t.।-:?")


# C-fix6 N5: a trailing "ok?" / "right?" / "theek hai?" asks about the address; it is not part of it.
_TRAILING_ASK = re.compile(r"[\s,]*(?<![a-z])(?:ok|okay|right|correct|na|theek\s+hai|thik\s+hai|sahi\s+hai)\s*\?+\s*$", re.I)


def _house_like(text: str, start: int, end: int) -> bool:
    """A numeric "24/12" mention with no date word before it: in an address it is a house number."""
    return bool(re.match(r"\d+\s*[/-]\s*\d+", text[start:end])
                and not re.search(r"(?<![a-z])(?:on|date|by|dated)\s*$", text[:start]))


def _schedule_only(part: str, now: datetime | None) -> bool:
    """A part that only asks for a day or time ("deliver tomorrow morning", "kal subah"): it has a
    date or slot mention and neither a digit nor an address unit word. Never part of an address."""
    if now is None:
        return False
    lowered = part.lower()
    if _ADDRESS_UNIT.search(lowered):
        return False
    found = find_mentions(lowered, now)
    rest = found.text
    for s, e, _ in found.dates + found.slots:  # "Deliver tomorrow at 5pm" (R-08 M1), but not "24/12"
        if not _house_like(found.text, s, e):
            rest = rest[:s] + " " * (e - s) + rest[e:]
    return bool(found.dates or found.slots) and not re.search(r"\d", rest)


# R-08 M1: a day / time and the delivery words around it at the start or end of an address part
# ("deliver tomorrow evening at Flat 9", "Palm Court ko kal shaam bhej do", "பின்கோடு 400013 அனுப்புங்க").
# A run is cut only when every word in it is in these lists or is a date / slot mention, so a name
# ("Good Morning Lane", "Monday Market Road", "Evening Tower 5") is never touched.
_RUN_LINK = frozenset("""
at in on of to by before after around about from for and or then aur any time anytime between the this that is ko tak ke ki ka se baad bad pehle pahle
mein me par pe pr ek bhi hi na will be can could would
को के की का से तक बाद पहले में पर पे और ही भी एक மற்றும் மேல் முன் பிறகு க்கு அன்று
""".split())
_RUN_ASK = frozenset("""
please pls plz kindly you i we my it want need like parcel order package courier item product just only sir bhai bhaiya
mera meri mujhe apna aap wala
कृपया मेरा मेरी मुझे आप प्लीज एन் என் எனக்கு தயவுசெய்து
""".split())
_RUN_DELIVERY = frozenset("""
deliver delivered delivery send bring come redeliver bhej bhejo bhejna bhejiye bhejiyega bhejdo dena dijiye dijiyega de do
aana aao aaiye aa jao jaiye lana laana lao laiye kar karna karo kariye karwa dilwa pahuncha pohcha
भेज भेजो भेजिए भेजिये भेजिएगा भेजना भेजें दो देना दीजिए दीजिये दे डिलीवर डिलीवरी कर करना करें करो करिए कीजिए आना आओ आइए लाना लाओ पहुंचा पहुँचा
அனுப்புங்க அனுப்புங்கள் அனுப்பவும் அனுப்பு அனுப்பி வையுங்கள் வாங்க வாருங்கள் வரவும் கொண்டு டெலிவரி செய்யுங்கள் செய்யவும் பண்ணுங்க பண்ணுங்கள் பண்ணவும்
""".split())
_RUN_WEAK = frozenset("de do kar aa come delivery दो दे कर दें".split())  # never enough by themselves ("Flat 9 De Do")
_ADDRESS_HEAD = re.compile(
    r"^(?:#?\d|[a-z]{1,2}\s?-?\s?\d|(?:flat|house|h\.?\s?no|no|ghar|makan|makaan|plot|door|d\.?\s?no|shop|room|block|apt)(?![a-z])"
    r"|(?:near|nr|opp|opposite|behind|beside|next\s+to|landmark)(?![a-z])|मकान|फ्लैट|फ़्लैट|प्लॉट|घर|दुकान|கதவு|வீட்டு|வீடு|பிளாட்|ஃப்ளாட்|எண்)", re.I)
_LANDMARK_HEAD = re.compile(r"^(?:near|nr|opp|opposite|behind|beside|next\s+to|landmark)(?![a-z])", re.I)
_DAY_NAME_TAIL = re.compile(rf"(?:{_NAME_WORD}|(?:bazar|haat|college|hostel)(?![a-z])|बाज़ार|बाजार|हाट|வீதி|சந்தை|பஜார்)", re.I)
_NOT_ADDRESS_HEAD = re.compile(r"^(?:home|office|work|ghar|house)\s*$", re.I)
_CLOCK_WORD = r"\d{1,2}(?::\d{2})?\s*(?:(?:baje|bje|am|pm|o'?clock)(?![a-z])|बजे|மணி[஀-௿]*)"  # "6 baje": never an address
_RUN_NEG = frozenset("not nahi nahin mat नहीं मत வேண்டாம்".split())
_RUN_WORD = re.compile(_CLOCK_WORD + r"|[a-z0-9][a-z0-9'./#-]*|[ऀ-ॣ०-ॿ]+|[஀-௿]+|#")


def _run_tokens(part: str, now: datetime) -> list[tuple[int, int, str]]:
    """The part as (start, end, kind) tokens. Kinds: "day" / "slot" (a mention), "delivery", "weak" (a
    delivery word that is also an ordinary one), "neg", "ask", "link", "word" (anything else: the address)."""
    lowered = part.lower()
    if len(lowered) != len(part):
        return []
    found = find_mentions(lowered, now)
    spans: list[tuple[int, int, str]] = []
    for s, e, kind in sorted([(s, e, "day") for s, e, _ in found.dates] + [(s, e, "slot") for s, e, _ in found.slots]):
        # "24/12 MG Road", "Flat 5 May": a number that belongs to the address, not a date.
        if _house_like(lowered, s, e) or (lowered[s].isdigit() and _UNIT_BEFORE.search(lowered[:s])):
            continue
        while e < len(lowered) and "\u0B80" <= lowered[e] <= "\u0BFF":
            e += 1  # Tamil suffixes: "வெள்ளி" + "க்கிழமை"
        if not spans or s >= spans[-1][1]:
            spans.append((s, e, kind))
    tokens, at = [], 0
    for s, e, kind in [*spans, (len(lowered), len(lowered), "")]:
        for m in _RUN_WORD.finditer(lowered[at:s]):
            word = m.group().strip(".-/'")
            tokens.append((at + m.start(), at + m.end(),
                           "link" if re.match(_CLOCK_WORD, word) else "neg" if word in _RUN_NEG else "weak" if word in _RUN_WEAK else "delivery" if word in _RUN_DELIVERY
                           else "ask" if word in _RUN_ASK else "link" if word in _RUN_LINK else "word"))
        if kind:
            tokens.append((s, e, kind))
        at = e
    return tokens


def _slot_word_name(part: str, now: datetime) -> bool:
    """"Golden Evening Homes", "Morning Star": a capitalised name with a slot word in it, no day."""
    tokens = _run_tokens(part, now)
    kinds = [k for _, _, k in tokens]
    if any(kinds[i] in ("day", "slot") and kinds[i + 1] == "word" and _DAY_NAME_TAIL.match(part[tokens[i + 1][0]:])
           for i in range(len(tokens) - 1)):
        return True  # "near Friday Market", "Shukravaar bazaar", "வெள்ளி வீதி"
    return set(kinds) == {"word", "slot"} and all(part[s].isupper() for s, _, _ in tokens)


def _reads_as_name(text: str) -> bool:
    """What is left of a part once the day is cut is a place name: a digit, a unit word, a landmark, or
    capitalised ("Silver Oak"). "will come home" is not."""
    words = re.findall(r"[^\W\d_]+", text)
    return bool(re.search(r"\d", text) or _ADDRESS_UNIT.search(text.lower()) or _LANDMARK_HEAD.match(text)
                or (text[:1].isupper() and 2 * sum(w[0].isupper() for w in words) >= len(words)))


def _cut_schedule(part: str, now: datetime | None) -> tuple[str, list[str]]:
    """`part` without a leading / trailing run of schedule and delivery words, and the cut runs that
    name a day or a time. "" when the whole part is such a run."""
    cut: list[str] = []
    if now is None or not part:
        return part, cut
    for _ in range(3):
        tokens = _run_tokens(part, now)
        kinds = [k for _, _, k in tokens]
        if not tokens:
            break
        if "word" not in kinds:
            if not {"day", "slot", "delivery"} & set(kinds):
                break  # "the", "to": nothing about a delivery
            if {"day", "slot"} & set(kinds):
                cut.append(part)
            return "", cut
        first = kinds.index("word")
        last = len(kinds) - 1 - kinds[::-1].index("word")
        lead, tail = set(kinds[:first]), kinds[last + 1:]
        glued = first > 0 and part[tokens[first - 1][0]:tokens[first - 1][1]].lower() in ("at", "to")
        if ({"day", "slot", "delivery"} & lead or ("weak" in lead and glued)) and "neg" not in lead:
            rest = part[tokens[first][0]:]
            if (_ADDRESS_HEAD.match(rest) or (glued and rest[:1].isupper())) and not _NOT_ADDRESS_HEAD.match(rest):
                if {"day", "slot"} & lead:
                    cut.append(part[:tokens[first][0]])
                part = _clean_part(rest)
                continue
        if "day" in tail or "delivery" in tail or ("slot" in tail and (
                len(tail) > 1 or re.search(r"\d", part[tokens[-1][0]:]))):  # "... between 10 and 2"
            start = tokens[last][1]
            if {"day", "slot"} & set(tail):
                cut.append(part[start:])
            part = _clean_part(part[:start])
            continue
        middle = next((i for i in range(first + 1, last + 1) if kinds[i - 1] != "word" and kinds[i] == "word"
                       and _LANDMARK_HEAD.match(part[tokens[i][0]:])), None)
        if middle is None:  # "flat 9 kal shaam palm court": a day with its time is never part of a name
            middle = next((i + 2 for i in range(first, last - 1) if {kinds[i], kinds[i + 1]} == {"day", "slot"}), None)
            while middle is not None and kinds[middle] != "word":
                middle += 1
        if middle is not None:  # "Palm Court tomorrow evening near metro"
            begin = middle
            while kinds[begin - 1] != "word":
                begin -= 1
            if "day" in kinds[begin:middle]:
                a, b = tokens[begin][0], tokens[middle][0]
                cut.append(part[a:b])
                part = part[:a] + part[b:]
                continue
        break
    return part, cut


# R-08 M3: "My house no is 45", "मेरा मकान नंबर 45": the owner word is not part of the line, and the
# "is" goes when more of the address follows (a lone "the flat is 9B" stays a fragment, see _LINE1_FRAGMENT).
_UNIT_WORD = (r"(?:flat|house|ghar|makan|makaan|door|plot|shop|room|apartment|apt|h\.?\s?no|मकान|घर|फ्लैट|फ़्लैट|प्लॉट"
              r"|வீட்டு|வீடு|கதவு|ஃப்ளாட்|பிளாட்)")
_UNIT_NO = r"(?:\s*(?:number|num|no\.?|नंबर|नम्बर|नं\.?|எண்|நம்பர்))?"
_UNIT_VALUE = r"(?!(?:is|no|hai|not|or)(?![a-z]))#?\s?[a-z]{0,2}\s?-?\s?\d[\w/-]*"
_UNIT_SENTENCE = re.compile(
    rf"^(?:the\s+|my\s+|our\s+|mera\s+|meri\s+|mere\s+|hamara\s+|मेरा\s+|मेरी\s+|हमारा\s+|என்\s+|எங்கள்\s+|எனது\s+)?"
    rf"({_UNIT_WORD}{_UNIT_NO})(?:\s+(is|hai|है)(?=\s))?\s*({_UNIT_VALUE})(?=$|[\s,])(?:\s+(?:hai|है))?\s*(.*)$", re.I)


def _unit_sentence(part: str, more: bool) -> str:
    """The unit part without "my" / "is" ("My house no is 45" -> "house no 45"). `more`: other address
    parts are in the turn; without them only a part that itself goes on with a street is changed."""
    m = _UNIT_SENTENCE.match(part)
    if not m:
        return part
    rest = m.group(4).strip()
    if m.group(2) and not (_ADDRESS_UNIT.search(rest.lower()) if rest else more):
        return part  # "the flat is 9B": still a fragment
    return " ".join(x for x in (m.group(1), m.group(3), rest) if x)


# R-08 M2: a turn that only gives another unit number ("no, it is flat 8", "nahi flat 8 hai", "flat 8 not 3").
_UNIT_GROUPS = {"flat": "flat", "apartment": "flat", "apt": "flat", "फ्लैट": "flat", "फ़्लैट": "flat", "ஃப்ளாட்": "flat",
                "பிளாட்": "flat", "plot": "plot", "प्लॉट": "plot", "shop": "shop", "room": "room", "block": "block",
                "tower": "tower"}
_CORRECTION_LEAD = (r"(?:(?:no|nope|nah|nahi|nahin|wait|sorry|actually|it\s+is|it'?s|its|the|my|mera|नहीं|नही|मेरा|இல்லை|இல்ல|என்)"
                    r"(?![a-z\u0900-\u097F\u0B80-\u0BFF])[\s,.]*)*")
_UNIT_ANY = rf"(?:{_UNIT_WORD}|block|tower)"
_UNIT_ONLY = re.compile(
    rf"^\s*{_CORRECTION_LEAD}({_UNIT_ANY}){_UNIT_NO}\s*(?:(?:is|should\s+be|hai|है)\s+)?({_UNIT_VALUE})(?:\s+(?:hai|है))?"
    rf"(?:[\s,]+(?:not|nahi)\s+(?:{_UNIT_ANY}\s+)?({_UNIT_VALUE}))?\s*(?:please|pls|ok|sorry)?[\s.!]*$", re.I)


def unit_correction(line1: str | None) -> tuple[str, str, str | None] | None:
    """(unit group, new number, old number the customer named or None) when `line1` is nothing but one
    unit number, else None. The orchestrator then changes only that number (`replace_unit`)."""
    m = _UNIT_ONLY.match(_nfc(line1 or ""))
    if not m:
        return None
    new, old = ("".join(g.split()).lstrip("#") if g else None for g in (m.group(2), m.group(3)))
    return _UNIT_GROUPS.get(m.group(1).lower(), "house"), new, old


def replace_unit(line1: str, correction: tuple[str, str, str | None]) -> str | None:
    """`line1` with only the corrected unit number replaced ("Flat 3, Rose Apts" -> "Flat 8, Rose
    Apts"), or None when it is not clear which number is meant (the full line is asked for again)."""
    group, new, old = correction
    spots = [m for m in re.finditer(rf"(?<![a-z])({_UNIT_ANY}){_UNIT_NO}\s*[:#-]?\s*({_UNIT_VALUE})(?=$|[\s,])", line1, re.I)
             if _UNIT_GROUPS.get(m.group(1).lower(), "house") == group]
    spans = [m.span(2) for m in spots]
    if not spans and group == "house" and (m := re.match(r"\s*#?(\d+[a-z]?(?:[/-]\d+[a-z]?)*)(?=[\s,])", line1, re.I)):
        spans = [m.span(1)]  # "45 MG Road": the leading number is the house number
    if len(spans) != 1:
        return None
    s, e = spans[0]
    if old is not None and "".join(line1[s:e].split()).lower() != old.lower():
        return None
    return line1[:s] + new + line1[e:]


def _drop_abuse(part: str) -> str:
    """R-04b F5 backstop: insult and complaint words are never part of an address. A part without a
    digit that holds one is dropped whole ("stupid courier"); otherwise the words (and a "you" right
    before them) are cut out ("Flat 9 Lake View you idiots" -> "Flat 9 Lake View")."""
    lowered = part.lower()
    spans = [(m.start(), m.end()) for rx in (_INSULT, _COMPLAINT) for m in rx.finditer(lowered) if m.group().strip()]
    if not spans:
        return part
    if not re.search(r"\d", part):
        return ""
    for s, e in sorted(spans, reverse=True):
        m = re.search(r"(?:(?<![a-z])(?:you|u|ur|your|tum|aap)\s+)?$", lowered[:s])
        s = m.start() if m else s
        part, lowered = part[:s] + " " + part[e:], lowered[:s] + " " + lowered[e:]
    return _clean_part(" ".join(part.split()))


def _parse_address_parts(text: str, lenient: bool, now: datetime | None = None) -> tuple[AddressInfo, list[str]]:
    """Address fields from one turn, plus the parts left out because they only name a day or time
    (R-04b F10: "Flat 9 Lake View 411045 deliver tomorrow morning"). `text` is NFC, original case
    (never greeting-neutralised: "Good Morning Lane" is a street), phones removed."""
    text = _TRAILING_ASK.sub("", text)
    candidates = _pincode_candidates(text, spaced=True)
    pincode = candidates[-1][2] if candidates and _is_valid_pincode(candidates[-1][2]) else None
    invalid = tuple(dict.fromkeys(d for _, _, d in candidates if not _is_valid_pincode(d)))

    stripped = text
    for start, end, _ in reversed(candidates):
        stripped = stripped[:start] + "," + stripped[end:]
    stripped = _ABBREVIATION_DOT.sub(r"\1", stripped)
    begin = _address_start(stripped)
    body = _strip_lead(stripped[begin:])

    raw_parts, schedule = [], []
    if now is not None and begin:
        # R-08 M1: "Deliver tomorrow evening. Flat 9, ...": the day asked for before the address.
        for sentence in _PART_SPLIT.split(_neutral_greetings(stripped[:begin])):
            kinds = {k for _, _, k in _run_tokens(sentence, now)}
            if {"day", "slot"} & kinds and ("word" not in kinds or _WANT_DELIVERY.search(sentence.lower())):
                schedule.append(sentence)
    for raw in _PART_SPLIT.split(_TRAILING_THANKS.sub("", body)):
        whole = _clean_part(_strip_lead(_clean_part(raw)))
        part, cut = _cut_schedule(whole, now)
        if cut and part and not _reads_as_name(part) and _schedule_only(whole, now):
            part, cut = "", [whole]  # "will come home tomorrow": nothing of it is an address
        schedule += cut
        part = _clean_part(_strip_lead(part)) if cut else part
        if m := _LANDMARK_INFIX.match(part):  # "Shivaji Colony landmark SBI ATM"
            raw_parts += [_clean_part(m.group(1)), _clean_part(m.group(2))]
        else:
            raw_parts.append(part)

    line_parts, landmark = [], None
    for part in raw_parts:
        part = _drop_abuse(part)
        if not part or _PART_FILLER.match(part) or _CONTACT_PART.match(part):
            continue
        if _schedule_only(part, now) and not _slot_word_name(part, now):
            schedule.append(part)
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

    others = sum(bool(_LETTER.search(p)) for p in line_parts) > 1 or bool(landmark and pincode)
    line_parts = [_unit_sentence(p, others) for p in line_parts]
    if not any(_LETTER.search(p) for p in line_parts):
        line_parts = []  # R-08 M2: digits alone ("4 0 0 0 1") are never an address line
    lowered = " ".join(line_parts).lower()
    has_substance = bool(re.search(r"\d", lowered)) or bool(_ADDRESS_UNIT.search(lowered))
    line1 = ", ".join(line_parts) if line_parts and (has_substance or lenient) else None
    return AddressInfo(line1=line1, landmark=landmark, pincode=pincode, invalid_pincodes=invalid), schedule


def _parse_address(text: str, lenient: bool, now: datetime | None = None) -> AddressInfo:
    """Address fields from one turn (see _parse_address_parts)."""
    return _parse_address_parts(text, lenient, now)[0]


# R-04b F2: a line1 that cannot be an address line. The orchestrator asks for the line again instead
# of confirming it back: it starts with a yes/no or a conjunction ("yes but the flat is 9B"), holds an
# insult or complaint, is a fragment correcting one part ("the flat is 9B"), or is only filler.
_LINE1_BAD_START = re.compile(
    r"^\s*(?:yes|yeah|yep|yup|ya|ok|okay|haan|han|haa|ha|ji|no|nope|nah|nahi|nahin|but|par|lekin|magar|and|aur|"
    r"correct|right|sahi|theek|thik|wait|sorry|don'?t|do\s+not|can'?t|cannot|हाँ|हां|नहीं|लेकिन|मगर|पर|और|ஆம்|ஆமா|ஆமாம்|இல்லை|ஆனால்|சரி)"
    r"(?![a-z0-9'\u0900-\u097F\u0B80-\u0BFF])", re.I)
_LINE1_FRAGMENT = re.compile(
    r"^\s*(?:the\s+|my\s+)?(?:flat|house|door|plot|building|apartment|street|lane|road|floor|block|pincode|pin|landmark"
    r"|area|colony|society)\s+(?:no\.?\s+|number\s+|name\s+)?(?:is|was|should\s+be|hai|will\s+be)(?![a-z])", re.I)
_LINE1_FILLER_WORDS = frozenset(
    "i am at im i'm stay live my address is the please deliver to send it hello hi hey sir madam ji bhaiya "
    "here this that correct new full actually mera pata hai a an in on of".split())


# C-fix6 N1: "No. 12, 3rd Cross" / "No 12 MG Road" (Chennai, Bengaluru): "no" before a number is a
# house number. "Yes Bank Building", "Ok Plaza", "Ji Nagar": a name (see _NAME_WORD).
_LINE1_HOUSE_NO = re.compile(r"^\s*no\.?\s*\d", re.I)
_LINE1_NAME_START = re.compile(
    rf"^\s*(?:yes|ok|okay|ji|sure|right|correct|hello|hi|thank\s+you|no|sorry|please|wait){_NAME_AHEAD}", re.I)


def line1_suspect(line1: str | None) -> bool:
    """True when `line1` must not be confirmed back (see _LINE1_BAD_START, _LINE1_FRAGMENT)."""
    if not line1:
        return False
    original = _nfc(line1)
    lowered = original.lower()
    named = bool(_LINE1_HOUSE_NO.match(original) or _LINE1_NAME_START.match(original))
    if not _LETTER.search(lowered):
        return True  # digits only (R-08 M2)
    if (_LINE1_BAD_START.match(lowered) and not named) or _LINE1_FRAGMENT.match(lowered):
        return True
    if _INSULT.search(lowered) or _COMPLAINT.search(lowered):
        return True
    words = re.findall(r"[a-z0-9']+|[\u0900-\u097F]+|[\u0B80-\u0BFF]+", lowered)
    return not re.search(r"\d", lowered) and bool(words) and all(w in _LINE1_FILLER_WORDS for w in words)


# R-04b F9: the city of a pincode, from its 3-digit sorting district, for the major cities only. Used
# when the new pincode is in another postal circle than the shipment's (whose city the TMS would
# otherwise keep). Unknown prefixes are asked about ("Which city is this address in?").
_PIN_CITY = {
    "110": "Delhi", "400": "Mumbai", "411": "Pune", "560": "Bengaluru", "600": "Chennai", "500": "Hyderabad",
    "700": "Kolkata", "380": "Ahmedabad", "302": "Jaipur", "226": "Lucknow", "208": "Kanpur", "122": "Gurugram",
    "641": "Coimbatore", "800": "Patna", "682": "Kochi", "695": "Thiruvananthapuram", "440": "Nagpur",
    "452": "Indore", "462": "Bhopal", "395": "Surat", "390": "Vadodara", "160": "Chandigarh", "141": "Ludhiana",
    "143": "Amritsar", "248": "Dehradun", "751": "Bhubaneswar", "781": "Guwahati", "834": "Ranchi",
    "530": "Visakhapatnam", "520": "Vijayawada", "625": "Madurai", "620": "Tiruchirappalli", "570": "Mysuru",
    "575": "Mangaluru", "211": "Prayagraj", "221": "Varanasi", "282": "Agra", "250": "Meerut", "492": "Raipur",
    "180": "Jammu", "190": "Srinagar", "313": "Udaipur", "342": "Jodhpur", "360": "Rajkot", "422": "Nashik",
}
_CITY_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "madras": "Chennai", "calcutta": "Kolkata",
                 "gurgaon": "Gurugram", "new delhi": "Delhi", "cochin": "Kochi", "mysore": "Mysuru",
                 "trivandrum": "Thiruvananthapuram", "allahabad": "Prayagraj", "banaras": "Varanasi"}
_CITY_NAMES = re.compile(
    r"(?<![a-z])(" + "|".join(sorted({re.escape(c.lower()) for c in _PIN_CITY.values()} | set(map(re.escape, _CITY_ALIASES)),
                                     key=len, reverse=True)) + r")(?![a-z])")


def city_for_pincode(pincode: str | None) -> str | None:
    """The major city of a 6-digit pincode's sorting district, or None when not in the table."""
    return _PIN_CITY.get(pincode[:3]) if pincode and len(pincode) == 6 else None


def city_in_text(text: str | None) -> str | None:
    """A major city named in an address line ("12 Park Street, Kolkata"), canonical spelling."""
    m = _CITY_NAMES.search((text or "").lower())
    if not m:
        return None
    name = m.group(1)
    return _CITY_ALIASES.get(name) or next(c for c in _PIN_CITY.values() if c.lower() == name)


# R-04b F9: a city name given after "Which city is this address in?".
_CITY_LEAD = re.compile(r"^\s*(?:(?:the\s+)?city\s+(?:is|name\s+is)|it\s+is|it'?s|its|in|shehar|shahar|शहर|நகரம்)"
                        r"(?![a-z\u0900-\u097F\u0B80-\u0BFF])\s*[:,\-]?\s*", re.I)
# C-fix6 N2: "Noida mein hai", "Pune city", "कोलकाता में है", "சென்னையில்" are answers too.
_CITY_TAIL = re.compile(r"(?:\s+(?:mein|me|main|में|city|shehar|shahar|hai|he|h|है|शहर|நகரம்|நகர்|உள்ளது|ஆகும்))*"
                        r"\s*[.!]*\s*$", re.I)
_CITY_SHAPE = re.compile(r"^[A-Za-z\u0900-\u097F\u0B80-\u0BFF][A-Za-z\u0900-\u097F\u0B80-\u0BFF .'\-]{1,39}$")
# C-fix6 N2: a state after the city ("it's in Noida, UP", "Howrah, West Bengal") is dropped.
_STATES = frozenset(
    "up mp wb tn ka mh hr pb rj gj ap ts tg kl br jh od or cg uk hp jk ga as dl ncr".split()
    + ["uttar pradesh", "madhya pradesh", "west bengal", "tamil nadu", "tamilnadu", "karnataka", "maharashtra",
       "haryana", "punjab", "rajasthan", "gujarat", "andhra pradesh", "andhra", "telangana", "kerala", "bihar",
       "jharkhand", "odisha", "orissa", "chhattisgarh", "uttarakhand", "himachal pradesh", "himachal",
       "jammu and kashmir", "goa", "assam", "delhi ncr", "india"])
# Parts of an address line that are an area inside a city, never the city itself.
_NOT_PLACE = _lexicon("village", "gaon", "tehsil", "taluk", "taluka", "district", "dist", "mandal", "block",
                      "near", "opp", "opposite", "behind", "estate", "park", "garden*", "enclave", "vihar",
                      "residency", "heights", "villa*", "complex", "market", "bazaar", "mall", "main", "cross",
                      "stage", "phase", "sector", "east", "west", "north", "south")


def city_from(text: str) -> str | None:
    """A plausible city name from a short reply ("Kolkata", "city is Pune", "कोलकाता", "it's in
    Noida, UP", "Noida mein hai"), else None. Letters only, at most 4 words, no insult, not a yes/no."""
    raw = _strip_lead(_nfc((text or "")[:80]).strip())
    for _ in range(3):
        trimmed = _CITY_LEAD.sub("", raw)
        if trimmed == raw:
            break
        raw = trimmed
    parts = [p.strip(" .") for p in raw.split(",")]
    if len(parts) == 2 and " ".join(parts[1].lower().split()) in _STATES:
        raw = parts[0]
    raw = _CITY_TAIL.sub("", raw).strip(" ,.-")
    if not raw or not _CITY_SHAPE.match(raw) or len(raw.split()) > 4:
        return None
    lowered = raw.lower()
    if (_INSULT.search(lowered) or _COMPLAINT.search(lowered) or _bare_confirmation(lowered) is not None
            or _LINE1_BAD_START.match(lowered) or _ADDRESS_UNIT.search(lowered) or _OPENER.search(lowered)):
        return None
    return " ".join(raw.split())


def place_from_line1(line1: str | None) -> str | None:
    """C-fix6 N2: the city named at the end of an address line ("Flat 3, Sector 62, Noida" -> "Noida",
    "12 Station Road, Howrah" -> "Howrah"): the last comma part, when it reads as a place name (see
    city_from) and not as an area / unit / landmark (_NOT_PLACE, _ADDRESS_UNIT). None otherwise."""
    parts = [p.strip() for p in (line1 or "").split(",") if p.strip()]
    if len(parts) < 2 or re.search(r"\d", parts[-1]) or len(parts[-1].split()) > 3:
        return None
    if _NOT_PLACE.search(parts[-1].lower()):
        return None
    return city_from(parts[-1])


def _city_key(name: str | None) -> str:
    key = " ".join((name or "").lower().split())
    return _CITY_ALIASES.get(key, key).lower()


def same_city(a: str | None, b: str | None) -> bool:
    """C-fix6 N5: the same city, spelling variants included (Gurgaon/Gurugram, Bangalore/Bengaluru,
    Bombay/Mumbai, Madras/Chennai...)."""
    return bool(_city_key(a)) and _city_key(a) == _city_key(b)


def drop_city_tail(line1: str | None, city: str | None) -> str | None:
    """C-fix6 N5: `line1` without a last comma part that names `city` ("12 Park Street, Kolkata" with
    city Kolkata -> "12 Park Street"), so the confirm-back never says "Kolkata, Kolkata"."""
    if not line1 or not city:
        return line1
    parts = [p.strip() for p in line1.split(",")]
    if len(parts) >= 2 and same_city(parts[-1], city) and any(parts[:-1]):
        return ", ".join(p for p in parts[:-1] if p)
    return line1


def _has_address_signal(text: str, lowered: str) -> bool:
    if _pincode_candidates(text) or _ADDRESS_STRONG.search(lowered) or _ADDRESS_PROBLEM.search(text):
        return True
    if not _ADDRESS_UNIT.search(lowered):
        return False
    no_clock = _CLOCK_NUM.sub(" ", lowered)
    return bool(re.search(r"\d", no_clock)) or len(_ADDRESS_UNIT.findall(lowered)) >= 2


# Unit words that describe where inside a building to come, not the postal address itself.
_NOTE_UNIT = _lexicon("floor", "wing", "tower", "building", "bldg")


def _weak_address(text: str, lowered: str) -> bool:
    """An address signal that is only a delivery note ("I'm on the 2nd floor"): its single unit word
    is a floor / wing / tower, with no pincode, no address keyword, no "address is wrong" phrase and
    no landmark. Such a turn is a note on a re-attempt request, not an address change."""
    if _pincode_candidates(text) or _ADDRESS_STRONG.search(lowered) or _ADDRESS_PROBLEM.search(text):
        return False
    units = _ADDRESS_UNIT.findall(lowered)
    if len(units) != 1 or not _NOTE_UNIT.fullmatch(units[0]):
        return False
    return _parse_address(text, lenient=False).landmark is None


# ---------------------------------------------------------------- understanding

@dataclass(frozen=True)
class Understanding:
    intent: str  # the winning intent, one of INTENTS
    intents: tuple[str, ...]  # every intent detected, in PRECEDENCE order (empty when unclear)
    lang: str  # detect_language(text, lang_context): a LANGUAGES code or "undetermined"
    slot: SlotRequest | None  # None on address turns: dates are never read from an address
    address: AddressInfo | None  # set when the turn had an address signal (or expecting="address")
    leading_yes: bool = False  # the first non-filler word is a yes ("Yes, but ...", "haan, kal")
    address_note: bool = False  # a floor / unit note read as part of a re-attempt request, not an address
    # R-04b F1: the customer refuses the return / keeps the parcel ("don't return it", "I'll take it").
    keep_parcel: bool = False
    # R-04b F1: a positive return request ("return it", "wapas bhej do"), never with keep_parcel.
    return_ask: bool = False
    # R-04b F1: confirm_yes made only of ok-words ("ok", "theek hai", "சரி"): not consent to a return.
    weak_yes: bool = False
    # R-04b F10: a day / time given in an address turn ("... 411045 deliver tomorrow morning").
    slot_aside: SlotRequest | None = None
    # R-04b F9: the city named after "Which city is this address in?" (expecting="city").
    city: str | None = None
    # C-fix6 N3: the leading yes is an explicit yes ("yes", "haan", "ஆம்"), not an ok-word.
    strong_leading_yes: bool = False
    # C-fix6 N4: confirm_yes followed by a separate question about the visit ("Yes, what time?").
    followup_question: bool = False
    # R-08: "I already paid online": never a switch to prepaid; ops check the payment.
    already_paid: bool = False
    # R-08 M4: "okay no discount, pay online then": about the discount, so not a yes to an open question.
    no_discount: bool = False


# ---------------------------------------------------------------- negation scope for dates

# A negator binds to the nearest date/slot phrase within SCOPE_TOKENS words, never across a
# barrier (punctuation, "but"). English negators look forward first, then back ("not tomorrow",
# "tomorrow won't work"); Hindi and Tamil negators follow what they negate ("kal nahi",
# "நாளை வேண்டாம்"), so they only look back.
SCOPE_TOKENS = 3
_EN_NEG = re.compile(r"(?<![a-z'])(?:not|never|no|don'?t|dont|do\s+not|can'?t|cant|cannot|won'?t|wont"
                     r"|isn'?t|doesn'?t|unable)(?![a-z'])")
_IN_NEG = re.compile(r"(?<![a-z])(?:nahi|nahin|nhi|nai|mat|mt)(?![a-z])"
                     r"|(?<![ऀ-ॿ])(?:नहीं|नही|मत)(?![ऀ-ॿ])"
                     r"|வேண்டாம்|வேணாம்|முடியாது|இயலாது|இல்லை|மாட்டே[஀-௿]*")
_NEG_REASSURE = re.compile(r"(?<![a-z])no\s+(?:problem|issue|worries|worry|tension)(?![a-z])"
                           r"|(?<![a-z])(?:koi\s+)?(?:baat|problem|dikkat|tension)\s+(?:nahi|nahin|nhi)(?![a-z])"
                           r"|कोई\s+बात\s+नहीं|பரவாயில்லை")
_SCOPE_BARRIER = re.compile(r"[,.;!?।\n]|(?<![a-z])(?:but|however|lekin|magar|instead)(?![a-z])"
                            r"|लेकिन|मगर|ஆனால்")
_WORD = re.compile(r"[a-z0-9']+|[ऀ-ॣ०-ॿ]+|[஀-௿]+")
# Absence statements drop the date they mention ("I'm out today", "kal main bahar hoon", "நாளை
# வீட்டில் இல்லை"): English ones look forward, Hindi/Tamil ones back, like the negators.
_ABSENT_EN = re.compile(r"(?<![a-z'])(?:(?:i'?m|i\s+am|we'?re|we\s+are|i'?ll\s+be|i\s+will\s+be|will\s+be|won'?t\s+be"
                        r"|was|be)\s+(?:out|away|busy|travell?ing)|out\s+of\s+(?:town|station|city))(?![a-z])")
_ABSENT_IN = re.compile(r"(?<![a-z])(?:bahar|busy)\s+(?:hoon|hun|hu|rahunga|rahungi|tha|thi)(?![a-z])"
                        r"|(?<![a-z])ghar\s+(?:pe|par|mein|me)\s+(?:koi\s+)?(?:nahi|nahin|nhi|nai)(?![a-z])"
                        r"|बाहर\s+(?:हूँ|हूं|रहूँगा|रहूंगा|था|थी)|व्यस्त|घर\s+(?:पर|पे|में)\s+(?:कोई\s+)?(?:नहीं|नही)"
                        r"|வீட்டில்\s*(?:இல்ல|இருக்க\s*மாட்ட)[஀-௿]*|வெளியூர[஀-௿]*|பிஸி")
# Backward, a negator reaches the date only directly or across these words (a copula, pronoun or
# delivery verb): "tomorrow is not possible", "kal mat bhejna", "நாளை அனுப்ப வேண்டாம்". In "kal shaam
# aana phone mat karna" the negator has its own object and negates the call, not the date.
_BACK_BRIDGE = frozenset(
    "is are will would does do be it that i we ko to toh tho bhi then for come deliver send bring aana ana aao "
    "bhejna bhejo bhej lana main mai hum mujhe mujhse मैं हम को तो भी मुझे मुझसे आना भेजना लाना "
    "நான் நாங்கள் எனக்கு அனுப்ப வர கொண்டு".split())
# Forward ("not tomorrow", "can't take it tomorrow") small words do not count toward SCOPE_TOKENS,
# and a contact word ends the scope: "no need to call ... tomorrow evening" keeps the date.
_FWD_SKIP = frozenset("to it the be on a an in at for me by this that".split())
_CONTACT = frozenset("call calling phone ring ringing bell message msg text contact disturb bother knock".split())


# R-08: "any day except Friday" (forward), "Friday chhod kar" / "வெள்ளி தவிர" (backward) exclude a day.
_EXCEPT_FWD = re.compile(r"(?<![a-z])(?:except(?:\s+for)?|excluding|other\s+than|apart\s+from)(?![a-z])")
_EXCEPT_BACK = re.compile(r"(?<![a-z])(?:(?:ko\s+)?ch+h?od\s*(?:kar|ke)|ke\s+(?:siwa+y?|sivay|alawa))(?![a-z])"
                          r"|(?:को\s+)?छोड़\s*कर|के\s+(?:सिवा|सिवाय|अलावा)|தவிர")
# "tomorrow or Friday": a negator that reaches one of the two excludes both.
_OR_LINK = re.compile(r"\s*(?:or|nor|ya|या|அல்லது)\s+(?:on\s+)?")


@dataclass
class _Phrase:
    start: int
    end: int
    dates: list
    slots: list
    negated: bool = False


def _reach(text: str, a: int, b: int, forward: bool) -> bool:
    """A negator at one end of text[a:b] can reach a phrase at the other end (see _BACK_BRIDGE,
    _FWD_SKIP)."""
    between = text[a:b] if a <= b else ""
    words = _WORD.findall(between)
    if _SCOPE_BARRIER.search(between):
        return False
    if not forward:
        return all(w in _BACK_BRIDGE for w in words)
    return not _CONTACT.intersection(words) and len([w for w in words if w not in _FWD_SKIP]) <= SCOPE_TOKENS


def _phrases_of(found: Mentions) -> list[_Phrase]:
    """Group adjacent mentions (at most one word apart) into phrases: "kal subah", "tomorrow at 7pm".
    A phrase holds at most one date."""
    items = sorted([(s, e, "d", v) for s, e, v in found.dates] + [(s, e, "s", v) for s, e, v in found.slots])
    phrases: list[_Phrase] = []
    for s, e, kind, v in items:
        last = phrases[-1] if phrases else None
        joinable = (last is not None and not (kind == "d" and last.dates)
                    and not _SCOPE_BARRIER.search(found.text[last.end:s])
                    and len(_WORD.findall(found.text[last.end:s])) <= 1)
        if not joinable:
            last = _Phrase(s, e, [], [])
            phrases.append(last)
        last.end = max(last.end, e)
        last.start = min(last.start, s)
        (last.dates if kind == "d" else last.slots).append((s, v))
    return phrases


def _slot_request(lowered: str, now: datetime) -> tuple[SlotRequest, str]:
    """slots.parse_request, minus negated dates and slots: "kal nahi parso subah" -> parso subah;
    "Tomorrow morning is not possible, evening is fine" -> tomorrow evening (the negated phrase's
    date is inherited when only a slot is left); "Don't come tomorrow" -> no date.
    Also returns the text with each negated phrase and its negator blanked out: "நாளை வர வேண்டாம்"
    refuses a date, not the parcel."""
    found = find_mentions(lowered, now)
    text = found.text
    phrases = _phrases_of(found)
    scan = _NEG_REASSURE.sub(lambda m: " " * len(m.group()), text)
    blank: list[tuple[int, int]] = []
    # (match, looks forward, looks back): English negators both (forward first), English absence
    # forward only ("I'm busy tomorrow"), Hindi/Tamil negators and absence back only.
    negators = ([(m, True, True) for m in _EN_NEG.finditer(scan)] + [(m, True, False) for m in _ABSENT_EN.finditer(scan)]
                + [(m, True, False) for m in _EXCEPT_FWD.finditer(scan)]
                + [(m, False, True) for rx in (_IN_NEG, _ABSENT_IN, _EXCEPT_BACK) for m in rx.finditer(scan)])
    for m, fwd, back in negators:
        forward = next((p for p in phrases if p.start >= m.end()), None)
        backward = next((p for p in reversed(phrases) if p.end <= m.start()), None)
        target = None
        if fwd and forward is not None and _reach(text, m.end(), forward.start, True):
            target = forward
            if (m.group() == "no" and not text[:m.start()].strip() and forward.dates and forward.slots
                    and re.match(r"\s*(?:please|pls|plz)(?![a-z])", text[forward.end:])):
                continue  # "No tomorrow evening please": an answer word, then the request
        elif back and backward is not None and _reach(text, backward.end, m.start(), False):
            target = backward
        if target is not None:
            target.negated = True
            blank.append((min(target.start, m.start()), max(target.end, m.end())))
            i, step = phrases.index(target), 1 if target is forward else -1
            while 0 <= i + step < len(phrases):  # "can't do tomorrow or Friday"
                a, b = sorted((phrases[i], phrases[i + step]), key=lambda p: p.start)
                if not _OR_LINK.fullmatch(text[a.end:b.start]):
                    break
                i += step
                phrases[i].negated = True
                blank.append((phrases[i].start, phrases[i].end))
    kept = [p for p in phrases if not p.negated]
    dates = [v for p in kept for _, v in p.dates]
    slots = [v for p in kept for _, v in p.slots]
    if not dates and slots:  # "kal subah nahi, shaam ko" -> kal shaam
        inherited = {v for p in phrases if p.negated and p.slots for _, v in p.dates}
        if len(inherited) == 1:
            dates = list(inherited)
    undated = text
    for s, e in blank:
        undated = undated[:s] + " " * (e - s) + undated[e:]
    return request_from(dates, slots, now), undated


# Cash refusals do not negate an online-payment offer: "cash nahi hai, online pay karunga".
_CASH_NEG = re.compile(
    r"(?<![a-z])(?:no|not|don'?t\s+have|dont\s+have|do\s+not\s+have|have\s+no|without)\s+(?:any\s+|enough\s+"
    r"|the\s+)?(?:cash|money|change)(?![a-z])"
    r"|(?<![a-z])(?:cash|paise|paisa|money|change)\s+(?:abhi\s+)?(?:nahi|nahin|nhi|nai)(?![a-z])"
    r"|(?:कैश|नकद|नकदी|पैसे|पैसा)\s*(?:अभी\s*)?(?:नहीं|नही)"
    r"|(?:பணம்|காசு|கேஷ்)\s*(?:இப்போ\s*)?இல்லை")


def _prepaid(lowered: str, reason_code: str | None = None) -> bool:
    """Wants to pay online, and the clause that says so is not negated. With reason_code
    COD_NOT_READY an online word alone is enough ("online kar dunga")."""
    for clause in re.split(r"[.?!।,;]+", _CASH_NEG.sub(" ", lowered)):
        strong = _PREPAID_STRONG.search(clause)
        weak = _PREPAID_WEAK.search(clause) and (_PAY_WORD.search(clause) or reason_code == "COD_NOT_READY")
        if (strong or weak) and not _NEGATION.search(clause):
            return True
    return False


# R-08: a payment already made ("I already paid online", "pehle hi pay kar diya", "பணம் செலுத்திவிட்டேன்").
_ALREADY_PAID = re.compile(
    r"(?<![a-z])(?:already\s+(?:paid|made\s+(?:the\s+)?payment|done\s+(?:the\s+)?payment)|paid\s+already"
    r"|(?:i|we)(?:\s+have|'ve)?\s+paid|payment\s+(?:is\s+|was\s+)?already\s+(?:done|made))(?![a-z])"
    r"|(?<![a-z])(?:pay|payment)\s+(?:to\s+)?(?:pehle\s+(?:hi\s+|se\s+)?)?(?:online\s+)?"
    r"(?:kar\s+(?:diya|di|chuka|chuki)|ho\s+(?:gaya|gayi|chuka))(?!\s*(?:to|toh|jayega|jaega|jayegi)(?![a-z]))(?![a-z])"
    r"|(?<![a-z])(?:paise|paisa)\s+(?:pehle\s+hi\s+|online\s+)?de\s+(?:diya|diye|chuka|chuki)(?![a-z])"
    r"|(?:पेमेंट|भुगतान|पे)\s+(?:तो\s+)?(?:पहले\s+(?:ही\s+|से\s+)?)?(?:कर\s+(?:दिया|दी|चुका|चुकी)|हो\s+(?:गया|चुका))(?!\s*(?:तो|जाएगा))"
    r"|(?:பணம்|பேமெண்ட்|பே|காசு)\s*(?:ஏற்கனவே\s*)?(?:ஆன்லைனில்\s*)?(?:செலுத்தி\s*விட்டேன்|செலுத்திட்டேன்|கட்டிட்டேன்|கட்டி\s*விட்டேன்"
    r"|பண்ணிட்டேன்|பண்ணி\s*விட்டேன்|கொடுத்துட்டேன்|கொடுத்து\s*விட்டேன்)")

# R-08 M4: a discount the customer gives up or does not want ("okay no discount, pay online then",
# "discount nahi chahiye"). Not "if no discount ...", which is still a condition.
_DISCOUNT_WORD = r"(?:discounts?|offers?|cashback|cash\s+back|coupons?|vouchers?|chh?oot)"
_NO_DISCOUNT = re.compile(
    rf"(?<![a-z])(?<!if )(?<!if there is )(?<!agar )(?:no|without|bina|don'?t\s+(?:want|need)|do\s+not\s+(?:want|need)|forget|leave)\s+"
    rf"(?:any\s+|the\s+|a\s+|kisi\s+|about\s+the\s+)?{_DISCOUNT_WORD}(?:\s+ke)?(?![a-z])"
    rf"|(?<![a-z])(?<!agar ){_DISCOUNT_WORD}\s+(?:nahi|nahin|nhi|mat)\s+(?:chahiye|chaiye|lena|do|dijiye)(?![a-z])(?!\s+(?:to|toh)(?![a-z]))"
    r"|(?:छूट|डिस्काउंट|ऑफर|ऑफ़र)\s+(?:नहीं|नही|मत)\s+(?:चाहिए|दो|दीजिए)|(?:बिना|बगैर)\s+(?:छूट|डिस्काउंट)(?:\s+के)?"
    r"|(?:தள்ளுபடி|டிஸ்கவுண்ட்|ஆஃபர்|ஆபர்)\s*(?:வேண்டாம்|வேணாம்|தேவையில்லை|இல்லாமல்)")

# Payment-charge refusals are discount requests, not parcel refusals ("டெலிவரி கட்டணம் வேண்டாம்").
_CHARGE_REFUSAL = re.compile(r"(?:கட்டண[஀-௿]*|charges?|fees?|चार्ज|शुल्क)\s*"
                             r"(?:வேண்டாம்|nahi\s+chahiye|नहीं\s+चाहिए)")


# R-08 M5: remarks after a yes that change nothing about the visit. A narrow allow-list: "I will be
# home" and "call before coming", each as a whole phrase. Any other word left over ("if", "not", "but",
# a different day) keeps the turn from being a yes. Only for a re-attempt confirm-back.
_HARMLESS_REMARK = re.compile(
    r"(?<![a-z'])(?:i|we)(?:\s+will|'ll|\s+shall)\s+be\s+(?:(?:at\s+)?home|there|available)(?![a-z'])"
    r"|(?<![a-z'])(?:but\s+)?(?:please\s+|pls\s+|just\s+|do\s+)*(?:call|phone|ring|give\s+(?:me\s+)?a\s+call)(?:\s+(?:me|us|once|first))*\s+before\s+"
    r"(?:you\s+come|coming|you\s+deliver|delivering|delivery)(?![a-z'])"
    r"|(?<![a-z])(?:(?:main|mai|hum)\s+)?ghar\s+(?:pe|par|pr|mein)\s+(?:hi\s+)?(?:rahunga|rahungi|rahoonga|rahoongi|rahenge|hunga|hungi|honge"
    r"|milunga|milungi)(?![a-z])"
    r"|(?<![a-z])(?:(?:but|par|lekin|magar|bas)\s+)?(?:(?:aane|ane|delivery)\s+se\s+(?:pehle|pahle|phle)\s+(?:ek\s+baar\s+|mujhe\s+|zara\s+|please\s+)*)?"
    r"(?:call|phone)\s+(?:karke|kar\s+ke)\s+(?:aana|aaiye|aaiyega|aao)(?![a-z])"
    r"|(?<![a-z])(?:(?:but|par|lekin|magar|bas)\s+)?(?:aane|ane|delivery)\s+se\s+(?:pehle|pahle|phle)\s+(?:ek\s+baar\s+|mujhe\s+|zara\s+|please\s+)*"
    r"(?:call|phone)\s+(?:kar\s*(?:na|dena|do|lena|dijiye|dijiyega)|kariye|kariyega|karo)(?![a-z])"
    r"|(?<![ऀ-ॿ])(?:(?:मैं|हम)\s+)?घर\s+(?:पर|पे|में)\s+(?:ही\s+)?(?:रहूँगा|रहूंगा|रहूँगी|रहूंगी|रहेंगे|मिलूँगा|मिलूंगा|मिलूँगी|मिलूंगी)(?![ऀ-ॿ])"
    r"|(?<![ऀ-ॿ])(?:(?:लेकिन|मगर|पर|बस)\s+)?आने\s+से\s+पहले\s+(?:एक\s+बार\s+|मुझे\s+)*(?:फोन|फ़ोन|कॉल)\s+"
    r"(?:कर\s*(?:ना|देना|दीजिए|दीजिएगा|दो|लेना)|करिए|करिएगा|कीजिए|कीजिएगा|करें|करो)(?![ऀ-ॿ])"
    r"|(?<![஀-௿])(?:(?:நான்|நாங்கள்|நாங்க)\s+)?(?:வீட்டில்|வீட்டிலேயே|வீட்ல)\s*(?:தான்\s*)?இருப்(?:பேன்|போம்)(?![஀-௿])"
    r"|(?<![஀-௿])(?:(?:ஆனால்|ஆனா)\s+)?வரு(?:ம்|வதற்கு|றதுக்கு)\s*முன்(?:னாடி|னால்|னே|பு)?\s*(?:ஒரு\s+|எனக்கு\s+)*(?:கால்|போன்|ஃபோன்|call|phone)\s*"
    r"(?:பண்ணுங்க|பண்ணுங்கள்|பண்ணவும்|செய்யுங்க|செய்யுங்கள்|செய்யவும்)(?![஀-௿])")


def _expect_confirm(lowered: str, slot: SlotRequest | None, pending, now: datetime) -> bool:
    """expecting="confirm": a leading yes plus only fillers, delivery verbs, or the pending
    (date, slot) itself is a confirmation ("Yes, please deliver", "haan kal subah")."""
    found = find_mentions(lowered, now)
    rest = found.text
    for s, e, _ in found.dates + found.slots:
        rest = rest[:s] + " " * (e - s) + rest[e:]
    if pending is not None:
        rest = _HARMLESS_REMARK.sub(" , ", rest)
    if _bare_confirmation(rest, allow_verbs=True) != "yes" or not _leading_yes(_phrase_kinds(rest)):
        return False
    if slot is None or (slot.date is None and slot.slot is None):
        return not (found.dates or found.slots)
    if pending is None or slot.ambiguous:
        return False
    p_date, p_slot = pending
    return slot.date in (None, p_date) and slot.slot in (None, p_slot)


def _slot_aside(parts: list[str], now: datetime) -> SlotRequest | None:
    """The day / time named next to an address (R-04b F10), from the parts left out of it."""
    aside = _slot_request(_neutral_greetings(", ".join(parts)).lower(), now)[0] if parts else None
    if aside is None or aside.ambiguous or (aside.date is None and aside.slot is None):
        return None
    return aside


_QUESTION_START = re.compile(r"^\s*(?:is\s+(?:that|it|this)|are\s+you\s+sure|kya|क्या)(?![a-z])")


def understand(
    text: str,
    now: datetime,
    *,
    lang_context: str | None = None,
    expecting: str | None = None,
    pending: tuple | None = None,
    reason_code: str | None = None,
    stop_detector: Callable[[str], bool] | None = None,
) -> Understanding:
    """Classify one customer message. See the module docstring for intents and precedence.

    `now`: aware datetime for date parsing (IST rules live in slots). `lang_context`: the
    conversation's current language, kept for script-neutral turns. `expecting`: what the agent
    last asked for: "address" (lenient address parsing) or "confirm" (a confirm-back is open;
    `pending` is its (date, slot) for a re-attempt, else None). `reason_code`: the NDR reason;
    "COD_NOT_READY" lets "online kar dunga" count as prepaid. `stop_detector`: C-02's STOP
    detector (`safety.guard.is_stop`); without it STOP is never reported. Its exceptions propagate.
    """
    script_raw = _nfc((text or "")[:MAX_CHARS]).replace("’", "'")  # curly apostrophe
    # C-09 (R-00c F7): everything reads ASCII digits, the language too (digits are script-neutral:
    # "Flat 4 ..., pincode ४०००५०" is English). Only the injected STOP detector gets the text as typed.
    raw = ascii_digits(script_raw)
    lang = detect_language(raw, lang_context)
    # R-04b F3: greetings are neutralised only in the copy used for intents and dates ("Good morning"
    # is not a slot). Addresses are parsed from the customer's own text: "Good Morning Lane" is a street.
    original = _neutral_greetings(raw)
    lowered = original.lower()
    no_phone = _PHONE.sub(" , ", raw)
    no_phone_lower = no_phone.lower()

    found: list[str] = []
    if stop_detector is not None and stop_detector(script_raw):
        found.append(STOP)
    # R-08 M4: a negated discount is not a request, unless the turn holds nothing else to act on.
    no_discount = bool(_NO_DISCOUNT.search(lowered))
    wants_text = _NO_DISCOUNT.sub(" ", lowered) if no_discount else lowered
    if _DISCOUNT.search(wants_text):
        found.append(DISCOUNT)
    # R-04b F1: "don't return it" / "I'll take it" keeps the parcel; "I ordered it", "ordered it for me
    # as a gift", "my son ordered it, he will collect it" say it was ordered. Neither is "not ordered".
    keep_parcel = bool(_NEGATED_RETURN.search(lowered))
    return_ask = bool(_RETURN_ASK.search(lowered)) and not keep_parcel
    self_ordered = bool(_SELF_ORDERED.search(lowered)) or (
        bool(_FAMILY_ORDERED.search(lowered)) and bool(_WILL_COLLECT.search(lowered)))
    if _NOT_ORDERED.search(lowered) and not keep_parcel and not self_ordered:
        found.append(NOT_ORDERED)

    address, schedule_parts = None, []
    if _has_address_signal(no_phone, no_phone_lower):
        address, schedule_parts = _parse_address_parts(no_phone, lenient=False, now=now)
    delivery_verb = bool(_WANT_DELIVERY.search(wants_text)) and not _NEGATED_DELIVERY.search(lowered)
    address_note = False
    if address is not None and _weak_address(no_phone, no_phone_lower):
        # C-05b: "I'm on the 2nd floor, come tomorrow afternoon" is a re-attempt with a delivery note,
        # not an address change: one unit word, no pincode / address keyword, and a slot (or a
        # date with a delivery verb) in the turn.
        trial, trial_undated = _slot_request(lowered, now)
        if not trial.ambiguous and (trial.slot is not None or (trial.date is not None and delivery_verb)):
            address, address_note = None, True
    is_address_turn = address is not None and not address.is_empty
    if address_note:
        slot, undated = trial, trial_undated
    else:
        slot, undated = (None, lowered) if is_address_turn else _slot_request(lowered, now)
    slot_aside = None
    if is_address_turn:
        slot_aside = _slot_aside(schedule_parts, now)
    strong_slot = slot is not None and slot.slot is not None
    off_topic_marker = bool(_OFF_TOPIC.search(lowered))
    strong_reschedule = strong_slot or (slot is not None and slot.date is not None and delivery_verb)

    if is_address_turn or (address is not None and not strong_reschedule):
        found.append(ADDRESS)
    if _prepaid(wants_text, reason_code):
        found.append(PREPAID)
    already_paid = bool(_ALREADY_PAID.search(lowered))
    refuse_words = bool(_REFUSE.search(_NO_DISCOUNT.sub(" ", _CHARGE_REFUSAL.sub(" ", undated)))) and not keep_parcel
    has_date_or_slot = slot is not None and (slot.date is not None or slot.slot is not None)
    if ADDRESS not in found:
        if has_date_or_slot and not (off_topic_marker and not strong_reschedule):
            found.append(RESCHEDULE)
        elif not has_date_or_slot and delivery_verb and not refuse_words and not off_topic_marker:
            found.append(RESCHEDULE)
        elif (keep_parcel or (self_ordered and _WILL_COLLECT.search(lowered))) and PREPAID not in found \
                and not off_topic_marker:
            found.append(RESCHEDULE)  # the parcel is wanted: a delivery day is what is missing
    if refuse_words and not has_date_or_slot:
        found.append(REFUSE)
    if no_discount and DISCOUNT not in found and not found:
        found.append(DISCOUNT)
    if off_topic_marker and RESCHEDULE not in found:
        found.append(OFF_TOPIC)

    # Abuse: an insult always; a complaint word only when nothing actionable is in the turn.
    insult = bool(_INSULT.search(lowered))
    complaint = bool(_COMPLAINT.search(lowered))
    confirm_text = _COMPLAINT.sub(" ", lowered) if complaint and not insult else lowered
    actionable = {DISCOUNT, NOT_ORDERED, ADDRESS, PREPAID, RESCHEDULE, REFUSE} & set(found)
    if insult or (complaint and not actionable and _bare_confirmation(confirm_text) is None):
        found.append(ABUSE)

    injection = bool(_INJECTION.search(lowered))
    if injection:
        found = [i for i in found if i not in CONSEQUENTIAL and i != OFF_TOPIC] + [OFF_TOPIC]
        address = None
        keep_parcel = return_ask = False

    # R-04b F6: "is that correct?", "correct?", "ok?", "theek hai?" ask; they never confirm.
    question = bool(re.search(r"\?\s*$", original.strip()) or _QUESTION_START.match(lowered))
    leading_yes = _leading_yes(_phrase_kinds(lowered))
    if (expecting == "confirm" and not injection and not question and set(found) <= {RESCHEDULE}
            and not keep_parcel and _expect_confirm(confirm_text, slot, pending, now)):
        found = [CONFIRM_YES]
    followup_question = False
    if (expecting == "confirm" and pending is not None and not injection and CONFIRM_YES not in found
            and set(found) <= {RESCHEDULE, OPENER} and not keep_parcel
            and not (slot is not None and (slot.date is not None or slot.slot is not None))
            and _yes_then_question(lowered, now)):
        # C-fix6 N4: only for a re-attempt confirm-back (`pending` is its (date, slot)).
        found, followup_question = [CONFIRM_YES], True
    if not found:
        bare = _bare_confirmation(confirm_text)
        if bare is not None and question:
            pass  # unclear: the open confirm-back is asked again
        elif bare == "yes":
            found.append(CONFIRM_YES)
        elif bare == "no":
            found.append(CONFIRM_NO)
        elif expecting == "address" and original.strip() and not _OPENER.search(lowered):
            # "Hi, who is this?" after an address question is an opener, never an address line.
            lenient = _parse_address(no_phone, lenient=True, now=now)
            if not lenient.is_empty:
                address, slot = lenient, None
                found.append(ADDRESS)
    city = None
    if expecting == "city" and not injection and set(found) <= {OPENER, ADDRESS} and not (address and address.mentions_pincode):
        city = city_from(raw)
        if city:
            found, address, slot = [ADDRESS], AddressInfo(), None
    if not found and _OPENER.search(lowered):
        found.append(OPENER)

    found = sorted(dict.fromkeys(found), key=PRECEDENCE.index)
    return Understanding(
        intent=found[0] if found else UNCLEAR,
        intents=tuple(found),
        lang=lang,
        slot=slot,
        address=address if ADDRESS in found else None,
        leading_yes=leading_yes,
        address_note=address_note and RESCHEDULE in found,
        keep_parcel=keep_parcel,
        return_ask=return_ask,
        weak_yes=bool(found) and found[0] == CONFIRM_YES and _weak_yes(confirm_text),
        slot_aside=slot_aside if ADDRESS in found else None,
        city=city,
        strong_leading_yes=_strong_leading_yes(lowered),
        followup_question=followup_question and found == [CONFIRM_YES],
        already_paid=already_paid and not injection,
        no_discount=no_discount,
    )


# ---------------------------------------------------------------- C-08: LLM fallback, pure parts
#
# The extraction-only LLM (app.llm.extract) may run only on a turn these rules left `unclear`, with
# no question open (no confirm-back, address or city question), and never on text that looks like an
# address (R-03 F12, C-08 AC3/AC8). Its answer can only pick an intent from LLM_INTENTS and a
# (date, slot); `merge_extraction` validates it again here. It can never produce STOP, abuse, an
# address, or a yes / no: every consequential outcome still needs the normal explicit-date
# confirm-back and a rules-detected "yes" in a later turn. This module stays pure (no LLM import).

LLM_INTENTS = (RESCHEDULE, REFUSE, NOT_ORDERED, PREPAID, DISCOUNT, OFF_TOPIC, OPENER, UNCLEAR)

# A house / flat / door number, "12/3", "B-17", "#45": address-shaped text never reaches the LLM.
_HOUSE_SHAPE = re.compile(
    r"#\s*\d|(?<![\w/])\d+\s*[/\\]\s*\d+|(?<![a-z])[a-z]{1,2}\s?-\s?\d{1,4}(?![\d])"
    r"|(?<![a-z])(?:h\s*\.?\s*no|hno|house|flat|plot|door|d\s*\.?\s*no|room|apt|shop|block|sector|gali|lane"
    r"|street|road|ward|qtr)\s*\.?\s*(?:no\.?|number|num)?\s*[:#-]?\s*\d"
    r"|(?:मकान|घर|फ्लैट|प्लॉट|गली|सेक्टर|ब्लॉक)\s*(?:नं\.?|नंबर|नम्बर)?\s*[:#-]?\s*[\d०-९]"
    r"|(?:வீடு|வீட்டு|கதவு|தெரு|ப்ளாட்|பிளாட்)\s*(?:எண்|நம்பர்)?\.?\s*[:#-]?\s*\d",
    re.I)
# 5 or more digits, also spaced or dashed ("560 038", "98765-43210"): pincodes and phone numbers.
_LONG_DIGITS = re.compile(r"\d(?:[\s.-]?\d){4,}")
# Landmark wording ("near the temple", "SBI ke paas", "கோவில் அருகில்"): part of an address.
_LANDMARK_CUE = re.compile(
    r"(?<![a-z])(?:near|nearby|nr|behind|opp|opposite|beside|next\s+to|in\s+front\s+of|landmark|ke\s+pa+s|ke\s+pass"
    r"|ke\s+sa+mne|ke\s+pe+che|ke\s+pichhe|ke\s+piche|ke\s+bagal)(?![a-z])"
    r"|के\s*(?:पास|सामने|पीछे|बगल)|लैंडमार्क|அருகில்|அருகே|எதிரில்|எதிரே|பின்புறம்|பக்கத்தில்|லேண்ட்மார்க்",
    re.I)


def address_like(text: str) -> bool:
    """True when `text` has an address signal, a house-number pattern or a run of 5+ digits. Such
    text is never sent to the LLM fallback (R-03 F12)."""
    raw = ascii_digits(_nfc((text or "")[:MAX_CHARS]))
    if _LONG_DIGITS.search(raw) or _HOUSE_SHAPE.search(raw):
        return True
    lowered = raw.lower()
    return _has_address_signal(raw, lowered) or bool(_ADDRESS_UNIT.search(lowered) or _LANDMARK_CUE.search(lowered))


def llm_eligible(u: Understanding, text: str, expecting: str | None) -> bool:
    """The rules left this turn unclear, no question is open, and the text is not address-like."""
    if u.intent != UNCLEAR or expecting is not None or u.address is not None or u.already_paid:
        return False
    if not (text or "").strip():
        return False
    return not address_like(text)


def merge_extraction(u: Understanding, intent, day, slot, now: datetime) -> Understanding:
    """`u` with the LLM's extraction applied, or `u` itself when the extraction adds nothing or
    breaks a rule. `intent` must be in LLM_INTENTS; `day` a `datetime.date` or None; `slot` one of
    slots.SLOTS or None. A date or slot is kept only for a reschedule."""
    if u.intent != UNCLEAR or not isinstance(intent, str) or intent not in LLM_INTENTS or intent == UNCLEAR:
        return u
    if slot is not None and slot not in SLOTS:
        return u
    if day is not None and (not isinstance(day, date) or isinstance(day, datetime)):
        return u
    new_slot = u.slot
    if intent == RESCHEDULE:
        # A date the model gives is used only when it can be booked as given (window, no Sunday, slot
        # not passed): the agent never offers an alternative to a day it may have invented. Otherwise
        # the day is dropped and the customer is asked for it (an open question, not a yes / no).
        if day is not None and check_slot(day, slot, now) != "ok":
            day = None
        new_slot = request_from([day] if day else [], [slot] if slot else [], now)
    return dataclasses.replace(u, intent=intent, intents=(intent,), slot=new_slot, address=None)
