"""Language detection for customer messages: en, hi (Devanagari), hinglish (Roman Hindi), ta (Tamil).

Pure functions, no I/O. Rules, in order:
1. Script decides first: any Devanagari -> "hi", any Tamil -> "ta" (the larger count wins if both).
   Roman fragments inside them (addresses, "SBI ATM") do not matter.
2. Script-neutral turns ("STOP", "ok", "yes", digits, a pincode, emoji) carry no language signal,
   so they keep `context` (the conversation's current language, or the NDR's preferred_language).
3. Roman text: count Hinglish words and English function words. Hinglish speakers mix in a lot of
   English ("sorry", "phone", "order"), but English speakers never write "hai", "nahi", "kal", so a
   Hinglish word weighs twice an English one. Code-mixed nouns (phone, address, pincode, cancel, pay,
   sorry...) are in neither list. No signal at all (e.g. only an address) -> keep `context`.
   Romanised Tamil words ("aama", "naalaiku") weigh the same as Hinglish ones and give "ta".
4. No signal and no usable context -> UNDETERMINED ("undetermined"). The caller then keeps its own
   default (the greeting language); it is never a reply language by itself.
"""
import re
import unicodedata

LANGUAGES = ("en", "hi", "hinglish", "ta")
UNDETERMINED = "undetermined"

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_TAMIL = re.compile(r"[\u0B80-\u0BFF]")
_LATIN_WORD = re.compile(r"[a-z]+(?:'[a-z]+)?")

# Bare words that say nothing about the language (STOP itself is handled by the safety layer).
_NEUTRAL_WORDS = frozenset({
    "stop", "ok", "okay", "okk", "k", "kk", "yes", "y", "yeah", "yep", "no", "n", "nope",
    "hi", "hello", "hey", "thanks", "thx",
})

# Roman-script Hindi words. Words that are also English ("do", "to", "main", "band", "hi") are left out.
_HINGLISH_WORDS = frozenset("""
    hai hain ho hoon hu hun tha thi nahi nahin nhi nai mat kya kyun kyu kyon kab kaise kaun kahan
    yahan wahan haan haa ji accha acha achha theek thik sahi galat bhej bhejo bhejna bhejiye bhejdo
    karo karna karta karti karte karunga karungi kiya kijiye kar diya dena dijiye de lunga lungi le lo
    jao jaiye aao aaiye aa aana aaya chahiye chahie chaiye abhi kal aaj parso parson narso subah subha
    dopahar dopehar dupahar shaam sham ghar paas wapas mujhe mera meri mere tum tumhara aap aapka
    hum humko log baar bhaiya bhai didi pagal bekaar bekar dimaag dimag khao pehle phir toh batao ek
    ab mein se ka ki ke ko pe bhi aur lekin magar agar sakta sakti sakte raha rahi rahe gaya gayi
    mila milega jeeta paisa paise nakad rupaye din baje wala wali liye kuch koi sab bas yaar matlab
    ruko chalega chalo zaroor jaldi tak hoga hogi wahi yahi isko usko
""".split())

_ENGLISH_WORDS = frozenset("""
    i you he she we they it this that these those the a an is are am was were be been to of in on at
    for with from my me your our their please can could will would should shall not yes want wants
    did does do have has had and or but what when where which who how why give send come deliver
    today tomorrow morning afternoon evening day after works work correct right never anymore don't
    dont i'm im it's go people worst company useless wasting time score recommend good travelling
    missed instead there here just only also any some again need
""".split())
# English words that are also common Hinglish tokens are kept out of both lists.
_ENGLISH_WORDS = _ENGLISH_WORDS - _HINGLISH_WORDS


# Romanised Tamil ("naalai maalai vaanga", "aama"): the reply is in Tamil script. Words that are also names or
# Hindi ("anna", "aana", "pa") are left out.
_TAMIL_ROMAN_WORDS = frozenset("""
    aama aamam aamaa aamanga aamaanga seri vendam vendaam venam venaam naalai nalai naalaiku nalaiku naalaikku marunaal innaiku innaikku
    kaalai kaalaila maalai maalaila madhiyam mathiyam saayangalam sayangalam saayandhiram vaanga anuppunga anupunga kudunga
    pannunga pannidunga pannitten panniten pannala pannave illa illai irukku irukka irundha irupen iruppen irukkum mattum naan naanga
    enaku enakku veetla veettla yaarum yaarume mudiyathu mudiyadhu mudiyuma munnadi thaan romba nandri appadiye
""".split())

# C-fix6 N1: a capitalised word right before a place-name word is part of a name ("Ji Nagar",
# "Sahi Colony", "Kal Marg"), never a language signal. Matched on the original case.
_PLACE_NAME = re.compile(
    r"\b[A-Z][a-z]*\s+(?:Nagar|Colony|Marg|Chowk|Bazaar|Road|Street|Lane|Society|Apartments?|Towers?|Plaza"
    r"|Bank|Building|Vihar|Enclave|Park|Gardens?|Market|Complex|Residency|Heights|Layout|Puram|Pur|Ganj|Bagh)\b")


def normalize_language(value) -> str | None:
    """Map a stored/declared language (e.g. NDR preferred_language) to a code, or None."""
    if not isinstance(value, str):
        return None
    code = value.strip().lower()
    return code if code in LANGUAGES else None


def _latin_words(text: str) -> list[str]:
    return _LATIN_WORD.findall(unicodedata.normalize("NFC", text).lower())


def is_script_neutral(text: str) -> bool:
    """True for turns with no language signal: neutral words, digits, punctuation, emoji, empty."""
    if _DEVANAGARI.search(text) or _TAMIL.search(text):
        return False
    return all(w in _NEUTRAL_WORDS for w in _latin_words(text))


def detect_language(text: str, context: str | None = None) -> str:
    """Return one of LANGUAGES, or UNDETERMINED when `text` carries no signal and there is no context.

    `context`: the conversation's current language, else the NDR's preferred_language. An unknown
    value (None, "fr") counts as no context.
    """
    fallback = normalize_language(context) or UNDETERMINED
    text = unicodedata.normalize("NFC", text or "")
    deva, tamil = len(_DEVANAGARI.findall(text)), len(_TAMIL.findall(text))
    if deva or tamil:
        return "hi" if deva >= tamil else "ta"
    words = _latin_words(_PLACE_NAME.sub(" ", text))
    if all(w in _NEUTRAL_WORDS for w in words):
        return fallback
    hinglish = sum(w in _HINGLISH_WORDS for w in words)
    english = sum(w in _ENGLISH_WORDS for w in words)
    tamil_roman = sum(w in _TAMIL_ROMAN_WORDS for w in words)
    if tamil_roman > hinglish and 2 * tamil_roman >= english:
        return "ta"
    if hinglish == 0 and english == 0:
        return fallback
    return "hinglish" if 2 * hinglish >= english else "en"
