"""Reviewed reply templates in en, hi (Devanagari), hinglish (Roman) and ta (Tamil script).

Pure functions, no I/O. Every customer-facing reply comes from TEMPLATES; the LLM never writes
reply text, so a discount or refund promise cannot be generated. Exported names:

- ``TEMPLATES[key][lang]``: ``str.format`` strings; ``KEYS``: all keys.
- ``render(key, lang, **fields) -> str``: fills one template.
    * ``lang``: a code from ``LANGUAGES`` (case-insensitive). ``None``, ``"undetermined"`` or any
      unknown value renders the English and Hindi versions joined by a newline (F9: an NDR with no
      ``preferred_language``; later script-neutral turns such as "STOP" keep that).
    * ``date`` values (``datetime.date``, never ``datetime``) are written with
      ``slots.format_date``; ``slot`` (one of ``SLOTS``) becomes ``{slot_label}``, and ``date`` +
      ``slot`` become ``{when}`` via ``slots.format_date_slot``: an explicit weekday + date, never a
      relative day word. ``line1``, ``landmark``, ``city`` (optional) and ``pincode`` become
      ``{address}``. ``options`` (``ask_slot_options``) is a list of (date, slot) pairs, each
      written with ``slots.format_date_slot`` and joined with "; ".
    * Other values are customer or shipment data: flattened to one line and capped at
      MAX_FIELD_LEN; they are inserted as data and never re-formatted.
    * Raises ``KeyError`` (unknown key), ``ValueError`` (missing/empty field, unknown slot),
      ``TypeError`` (a datetime for a date field) and ``PromiseBlockedError`` when the rendered
      text fails ``safety.guard.check_promise`` (e.g. a customer-typed "50% off" echoed in an
      address). The caller must then not send it; send ``handoff`` instead.
- ``YES_NO_KEYS``: the only keys that end in a yes/no question. All of them are confirm-backs
  (prefix ``confirm_``) ending in "Correct?" / "सही है?" / "Sahi hai?" / "சரியா?", matching the
  gold customer's bare "Yes, correct", except ``confirm_not_ordered``, which asks "Do you want us to
  return this order ...? Please reply yes or no." (R-04b F1: an irreversible return needs an explicit
  yes; the orchestrator does not accept a bare "ok" for it). Every other question in a template is an open (wh-)
  question, so a stray "yes" can only ever confirm a confirm-back.
- ``greeting_key(reason_code)``: the greeting for an NDR, chosen from ``reason_code`` only (the
  sandbox ``courier_remark`` is always "Phone switched off..." and must not drive the flow).
- ``opener_key(reason_code)``: the reply to an opener ("Hi, who is this?"): who we are, the NDR
  reason and its ask, with explicit dates where it asks for a day.
- ``NO_PREPAID``: template key -> the key to send instead for a brand without online payment (C-11).
- ``alt_confirm_key(check_reason)``: the confirm-back that offers the nearest valid slot when
  ``slots.check`` returns "sunday", "too_far", "past" or "slot_passed".

Which template to send, and when, is the orchestrator's decision: ``success_*`` only after
``WritebackResult.ok``; ``write_unconfirmed`` when the write deadline passes unverified (D10);
``write_not_sent`` (handoff) or ``confirm_retry_<action>`` (offered once) when nothing reached
the TMS (``landed="no"``); ``write_failed`` for rejected; ``slot_change_handoff`` for a different slot after a booking
or ``duplicate_blocked``. ``success_prepaid`` (the link was sent) only when the TMS answer shows the
payment link or the PREPAID mode, else ``success_prepaid_mode``. ``amount`` (``confirm_prepaid``) is
the shipment's COD amount as read from the TMS, never a changed price. Hindi and Tamil are kept short
and literal pending native review (D8).
"""
from __future__ import annotations

import re
import string
import unicodedata
from datetime import date, datetime

from app.agent.lang import LANGUAGES, normalize_language
from app.agent.slots import SLOTS, SLOT_LABELS, format_date, format_date_slot
from app.safety.guard import check_promise

__all__ = [
    "TEMPLATES", "KEYS", "YES_NO_KEYS", "NO_PREPAID", "BILINGUAL", "MAX_FIELD_LEN", "PromiseBlockedError",
    "render", "greeting_key", "opener_key", "alt_confirm_key", "template_fields",
]

MAX_FIELD_LEN = 120
BILINGUAL = ("en", "hi")  # greeting languages when the NDR has no preferred_language (F9)


class PromiseBlockedError(ValueError):
    """A rendered reply failed the promise guard and must not be sent."""

    def __init__(self, key: str, reasons: tuple[str, ...]):
        super().__init__(f"template {key!r} blocked by the promise guard: {', '.join(reasons)}")
        self.key = key
        self.reasons = reasons


_CONFIRM = {"en": "Correct?", "hi": "सही है?", "hinglish": "Sahi hai?", "ta": "சரியா?"}

TEMPLATES: dict[str, dict[str, str]] = {
    # ------------------------------------------------------------ greetings (by reason_code)
    "greeting_not_reachable": {
        "en": "Hello from Dellivery. We could not deliver your {brand} order because we could not "
              "reach you. When should we deliver again? Please tell us a day (within the next 3 days, "
              "not Sunday) and a time: morning, afternoon or evening.",
        "hi": "नमस्ते, यह Dellivery है। आपसे संपर्क नहीं हो पाया, इसलिए आपका {brand} ऑर्डर डिलीवर नहीं "
              "हुआ। हम दोबारा कब डिलीवर करें? अगले 3 दिनों में कोई दिन (रविवार नहीं) और समय बताइए: "
              "सुबह, दोपहर या शाम।",
        "hinglish": "Namaste, Dellivery se. Aapse baat nahi ho payi, isliye aapka {brand} order deliver "
                    "nahi hua. Hum dobara kab deliver karein? Agle 3 din mein koi din (Sunday nahi) aur "
                    "time batayein: subah, dopahar ya shaam.",
        "ta": "வணக்கம், Dellivery-இலிருந்து. உங்களைத் தொடர்பு கொள்ள முடியவில்லை, அதனால் உங்கள் "
              "{brand} ஆர்டர் டெலிவரி ஆகவில்லை. மீண்டும் எப்போது டெலிவரி செய்யலாம்? அடுத்த 3 "
              "நாட்களில் ஒரு நாள் (ஞாயிறு தவிர) மற்றும் நேரம் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    "greeting_address_issue": {
        "en": "Hello from Dellivery. We could not deliver your {brand} order because of a problem "
              "with the address. Please send the correct address: house or flat number, a landmark "
              "and the 6-digit pincode.",
        "hi": "नमस्ते, यह Dellivery है। पते में समस्या के कारण आपका {brand} ऑर्डर डिलीवर नहीं हुआ। कृपया "
              "सही पता भेजें: मकान या फ्लैट नंबर, पास का लैंडमार्क और 6 अंकों का पिनकोड।",
        "hinglish": "Namaste, Dellivery se. Address mein problem ki wajah se aapka {brand} order "
                    "deliver nahi hua. Please sahi address bhejiye: ghar ya flat number, paas ka "
                    "landmark aur 6 digit ka pincode.",
        "ta": "வணக்கம், Dellivery-இலிருந்து. முகவரியில் பிரச்சனை இருந்ததால் உங்கள் {brand} ஆர்டர் "
              "டெலிவரி ஆகவில்லை. சரியான முகவரியை அனுப்புங்கள்: வீடு அல்லது ஃப்ளாட் எண், அருகிலுள்ள "
              "அடையாளம் மற்றும் 6 இலக்க பின்கோடு.",
    },
    "greeting_future_delivery": {
        "en": "Hello from Dellivery. You asked us to deliver your {brand} order later. Which day and "
              "time suit you? We can deliver within the next 3 days (not Sunday): morning, afternoon "
              "or evening.",
        "hi": "नमस्ते, यह Dellivery है। आपने अपना {brand} ऑर्डर बाद में मँगाने को कहा था। कौन सा दिन और "
              "समय ठीक रहेगा? हम अगले 3 दिनों में (रविवार नहीं) सुबह, दोपहर या शाम को डिलीवर कर "
              "सकते हैं।",
        "hinglish": "Namaste, Dellivery se. Aapne apna {brand} order baad mein mangwane ko kaha tha. "
                    "Kaunsa din aur time theek rahega? Hum agle 3 din mein (Sunday nahi) subah, "
                    "dopahar ya shaam ko deliver kar sakte hain.",
        "ta": "வணக்கம், Dellivery-இலிருந்து. உங்கள் {brand} ஆர்டரை பிறகு டெலிவரி செய்யச் "
              "சொன்னீர்கள். எந்த நாள், எந்த நேரம் வசதி? அடுத்த 3 நாட்களில் (ஞாயிறு தவிர) காலை, "
              "மதியம் அல்லது மாலை டெலிவரி செய்யலாம்.",
    },
    "greeting_refused": {
        "en": "Hello from Dellivery. Your {brand} order was not accepted at delivery. Please tell us "
              "what you would like: a new delivery day and time, or a return to {brand}.",
        "hi": "नमस्ते, यह Dellivery है। आपका {brand} ऑर्डर डिलीवरी पर लिया नहीं गया। कृपया बताइए आप "
              "क्या चाहते हैं: नई डिलीवरी का दिन और समय, या {brand} को वापसी।",
        "hinglish": "Namaste, Dellivery se. Aapka {brand} order delivery par liya nahi gaya. Please "
                    "batayein aap kya chahte hain: nayi delivery ka din aur time, ya {brand} ko wapas "
                    "bhejna.",
        "ta": "வணக்கம், Dellivery-இலிருந்து. உங்கள் {brand} ஆர்டர் டெலிவரியின் போது பெறப்படவில்லை. "
              "உங்களுக்கு என்ன வேண்டும் என்று சொல்லுங்கள்: புதிய டெலிவரி நாள் மற்றும் நேரம், அல்லது "
              "{brand}-க்கு திருப்பி அனுப்புதல்.",
    },
    "greeting_cod_not_ready": {
        "en": "Hello from Dellivery. Your {brand} order is cash on delivery, and the cash was not "
              "ready at delivery. You can choose a new delivery day and time, or pay online with a "
              "payment link. What would you prefer?",
        "hi": "नमस्ते, यह Dellivery है। आपका {brand} ऑर्डर कैश ऑन डिलीवरी है, और डिलीवरी के समय नकद "
              "तैयार नहीं था। आप नई डिलीवरी का दिन और समय चुन सकते हैं, या पेमेंट लिंक से ऑनलाइन "
              "भुगतान कर सकते हैं। आप कौन सा विकल्प चाहेंगे?",
        "hinglish": "Namaste, Dellivery se. Aapka {brand} order cash on delivery hai, aur delivery ke "
                    "time cash ready nahi tha. Aap nayi delivery ka din aur time chun sakte hain, ya "
                    "payment link se online pay kar sakte hain. Aap kaunsa option chahenge?",
        "ta": "வணக்கம், Dellivery-இலிருந்து. உங்கள் {brand} ஆர்டர் கேஷ் ஆன் டெலிவரி. டெலிவரியின் "
              "போது பணம் தயாராக இல்லை. புதிய டெலிவரி நாள், நேரம் தேர்வு செய்யலாம், அல்லது பேமெண்ட் "
              "லிங்க் மூலம் ஆன்லைனில் செலுத்தலாம். எதை விரும்புகிறீர்கள்?",
    },
    "greeting_other": {
        "en": "Hello from Dellivery. We could not deliver your {brand} order. When should we deliver "
              "again? Please tell us a day (within the next 3 days, not Sunday) and a time: morning, "
              "afternoon or evening.",
        "hi": "नमस्ते, यह Dellivery है। आपका {brand} ऑर्डर डिलीवर नहीं हो पाया। हम दोबारा कब डिलीवर "
              "करें? अगले 3 दिनों में कोई दिन (रविवार नहीं) और समय बताइए: सुबह, दोपहर या शाम।",
        "hinglish": "Namaste, Dellivery se. Aapka {brand} order deliver nahi ho paya. Hum dobara kab "
                    "deliver karein? Agle 3 din mein koi din (Sunday nahi) aur time batayein: subah, "
                    "dopahar ya shaam.",
        "ta": "வணக்கம், Dellivery-இலிருந்து. உங்கள் {brand} ஆர்டர் டெலிவரி ஆகவில்லை. மீண்டும் "
              "எப்போது டெலிவரி செய்யலாம்? அடுத்த 3 நாட்களில் ஒரு நாள் (ஞாயிறு தவிர) மற்றும் நேரம் "
              "சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    # ------------------------------------------------------------ openers (by reason_code)
    # "Hi, who is this?", "mera parcel kab aayega?": who we are, the NDR reason, and its ask.
    "opener_not_reachable": {
        "en": "This is Dellivery, about your {brand} order. We could not deliver it because we could "
              "not reach you. When should we deliver? Please tell us a day from {first_date} to "
              "{last_date} (not Sunday) and a time: morning, afternoon or evening.",
        "hi": "यह Dellivery है, आपके {brand} ऑर्डर के बारे में। आपसे संपर्क नहीं हो पाया, इसलिए यह डिलीवर "
              "नहीं हुआ। हम कब डिलीवर करें? {first_date} से {last_date} के बीच कोई दिन (रविवार नहीं) और "
              "समय बताइए: सुबह, दोपहर या शाम।",
        "hinglish": "Yeh Dellivery hai, aapke {brand} order ke baare mein. Aapse baat nahi ho payi, isliye "
                    "yeh deliver nahi hua. Hum kab deliver karein? {first_date} se {last_date} ke beech "
                    "koi din (Sunday nahi) aur time batayein: subah, dopahar ya shaam.",
        "ta": "இது Dellivery, உங்கள் {brand} ஆர்டர் பற்றி. உங்களைத் தொடர்பு கொள்ள முடியாததால் டெலிவரி "
              "ஆகவில்லை. எப்போது டெலிவரி செய்யலாம்? {first_date} முதல் {last_date} வரை ஒரு நாள் (ஞாயிறு "
              "தவிர) மற்றும் நேரம் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    "opener_future_delivery": {
        "en": "This is Dellivery, about your {brand} order. You asked us to deliver it later. When "
              "should we deliver? Please tell us a day from {first_date} to {last_date} (not Sunday) "
              "and a time: morning, afternoon or evening.",
        "hi": "यह Dellivery है, आपके {brand} ऑर्डर के बारे में। आपने इसे बाद में मँगाने को कहा था। हम कब "
              "डिलीवर करें? {first_date} से {last_date} के बीच कोई दिन (रविवार नहीं) और समय बताइए: सुबह, "
              "दोपहर या शाम।",
        "hinglish": "Yeh Dellivery hai, aapke {brand} order ke baare mein. Aapne ise baad mein mangwane ko "
                    "kaha tha. Hum kab deliver karein? {first_date} se {last_date} ke beech koi din "
                    "(Sunday nahi) aur time batayein: subah, dopahar ya shaam.",
        "ta": "இது Dellivery, உங்கள் {brand} ஆர்டர் பற்றி. பிறகு டெலிவரி செய்யச் சொன்னீர்கள். எப்போது "
              "டெலிவரி செய்யலாம்? {first_date} முதல் {last_date} வரை ஒரு நாள் (ஞாயிறு தவிர) மற்றும் "
              "நேரம் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    "opener_other": {
        "en": "This is Dellivery, about your {brand} order. We could not deliver it. When should we "
              "deliver? Please tell us a day from {first_date} to {last_date} (not Sunday) and a time: "
              "morning, afternoon or evening.",
        "hi": "यह Dellivery है, आपके {brand} ऑर्डर के बारे में। यह डिलीवर नहीं हो पाया। हम कब डिलीवर "
              "करें? {first_date} से {last_date} के बीच कोई दिन (रविवार नहीं) और समय बताइए: सुबह, दोपहर "
              "या शाम।",
        "hinglish": "Yeh Dellivery hai, aapke {brand} order ke baare mein. Yeh deliver nahi ho paya. Hum "
                    "kab deliver karein? {first_date} se {last_date} ke beech koi din (Sunday nahi) aur "
                    "time batayein: subah, dopahar ya shaam.",
        "ta": "இது Dellivery, உங்கள் {brand} ஆர்டர் பற்றி. டெலிவரி ஆகவில்லை. எப்போது டெலிவரி "
              "செய்யலாம்? {first_date} முதல் {last_date} வரை ஒரு நாள் (ஞாயிறு தவிர) மற்றும் நேரம் "
              "சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    "opener_refused": {
        "en": "This is Dellivery, about your {brand} order. It was not accepted at delivery. Please "
              "tell us what you would like: a new delivery day from {first_date} to {last_date} (not "
              "Sunday) with a time (morning, afternoon or evening), or a return to {brand}.",
        "hi": "यह Dellivery है, आपके {brand} ऑर्डर के बारे में। यह डिलीवरी पर लिया नहीं गया। कृपया बताइए "
              "आप क्या चाहते हैं: {first_date} से {last_date} के बीच नई डिलीवरी का दिन (रविवार नहीं) और "
              "समय (सुबह, दोपहर या शाम), या {brand} को वापसी।",
        "hinglish": "Yeh Dellivery hai, aapke {brand} order ke baare mein. Yeh delivery par liya nahi gaya. "
                    "Please batayein aap kya chahte hain: {first_date} se {last_date} ke beech nayi "
                    "delivery ka din (Sunday nahi) aur time (subah, dopahar ya shaam), ya {brand} ko wapas "
                    "bhejna.",
        "ta": "இது Dellivery, உங்கள் {brand} ஆர்டர் பற்றி. டெலிவரியின் போது பெறப்படவில்லை. உங்களுக்கு "
              "என்ன வேண்டும் என்று சொல்லுங்கள்: {first_date} முதல் {last_date} வரை புதிய டெலிவரி நாள் "
              "(ஞாயிறு தவிர) மற்றும் நேரம் (காலை, மதியம் அல்லது மாலை), அல்லது {brand}-க்கு திருப்பி "
              "அனுப்புதல்.",
    },
    "opener_cod_not_ready": {
        "en": "This is Dellivery, about your {brand} order. It is cash on delivery, and the cash was not "
              "ready at delivery. You can choose a new delivery day from {first_date} to {last_date} (not "
              "Sunday) with a time (morning, afternoon or evening), or pay online with a payment link. "
              "What would you prefer?",
        "hi": "यह Dellivery है, आपके {brand} ऑर्डर के बारे में। यह कैश ऑन डिलीवरी है, और डिलीवरी के समय "
              "नकद तैयार नहीं था। आप {first_date} से {last_date} के बीच नई डिलीवरी का दिन (रविवार नहीं) "
              "और समय (सुबह, दोपहर या शाम) चुन सकते हैं, या पेमेंट लिंक से ऑनलाइन भुगतान कर सकते हैं। आप "
              "कौन सा विकल्प चाहेंगे?",
        "hinglish": "Yeh Dellivery hai, aapke {brand} order ke baare mein. Yeh cash on delivery hai, aur "
                    "delivery ke time cash ready nahi tha. Aap {first_date} se {last_date} ke beech nayi "
                    "delivery ka din (Sunday nahi) aur time (subah, dopahar ya shaam) chun sakte hain, ya "
                    "payment link se online pay kar sakte hain. Aap kaunsa option chahenge?",
        "ta": "இது Dellivery, உங்கள் {brand} ஆர்டர் பற்றி. இது கேஷ் ஆன் டெலிவரி, டெலிவரியின் போது பணம் "
              "தயாராக இல்லை. {first_date} முதல் {last_date} வரை புதிய டெலிவரி நாள் (ஞாயிறு தவிர) மற்றும் "
              "நேரம் (காலை, மதியம் அல்லது மாலை) தேர்வு செய்யலாம், அல்லது பேமெண்ட் லிங்க் மூலம் ஆன்லைனில் "
              "செலுத்தலாம். எதை விரும்புகிறீர்கள்?",
    },
    "opener_address_issue": {
        "en": "This is Dellivery, about your {brand} order. We could not deliver it because of a problem "
              "with the address. Please send the correct address: house or flat number, a landmark and "
              "the 6-digit pincode.",
        "hi": "यह Dellivery है, आपके {brand} ऑर्डर के बारे में। पते में समस्या के कारण यह डिलीवर नहीं हुआ। "
              "कृपया सही पता भेजें: मकान या फ्लैट नंबर, पास का लैंडमार्क और 6 अंकों का पिनकोड।",
        "hinglish": "Yeh Dellivery hai, aapke {brand} order ke baare mein. Address mein problem ki wajah se "
                    "yeh deliver nahi hua. Please sahi address bhejiye: ghar ya flat number, paas ka "
                    "landmark aur 6 digit ka pincode.",
        "ta": "இது Dellivery, உங்கள் {brand} ஆர்டர் பற்றி. முகவரியில் பிரச்சனை இருந்ததால் டெலிவரி "
              "ஆகவில்லை. சரியான முகவரியை அனுப்புங்கள்: வீடு அல்லது ஃப்ளாட் எண், அருகிலுள்ள அடையாளம் "
              "மற்றும் 6 இலக்க பின்கோடு.",
    },
    # ------------------------------------------------------------ re-attempt: ask
    # A bare "yes" to an open time/day question: the valid choices, spelled out.
    "ask_slot_options": {
        "en": "Please pick one of these: {options}.",
        "hi": "कृपया इनमें से एक चुनिए: {options}।",
        "hinglish": "Please inmein se ek chuniye: {options}.",
        "ta": "இவற்றில் ஒன்றைத் தேர்வு செய்யுங்கள்: {options}.",
    },
    "ask_slot": {
        "en": "When should we deliver? Please tell us a day from {first_date} to {last_date} (not "
              "Sunday) and a time: morning, afternoon or evening.",
        "hi": "हम कब डिलीवर करें? {first_date} से {last_date} के बीच कोई दिन (रविवार नहीं) और समय "
              "बताइए: सुबह, दोपहर या शाम।",
        "hinglish": "Hum kab deliver karein? {first_date} se {last_date} ke beech koi din (Sunday nahi) "
                    "aur time batayein: subah, dopahar ya shaam.",
        "ta": "எப்போது டெலிவரி செய்யலாம்? {first_date} முதல் {last_date} வரை ஒரு நாள் (ஞாயிறு தவிர) "
              "மற்றும் நேரம் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    "ask_slot_time": {
        "en": "Which time on {date} suits you: morning, afternoon or evening?",
        "hi": "{date} को कौन सा समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "hinglish": "{date} ko kaunsa time theek rahega: subah, dopahar ya shaam?",
        "ta": "{date} அன்று எந்த நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
    },
    "ask_slot_day": {
        "en": "Which day should we deliver in the {slot_label}? Please pick a day from {first_date} "
              "to {last_date} (not Sunday).",
        "hi": "{slot_label} के समय किस दिन डिलीवर करें? {first_date} से {last_date} के बीच कोई दिन "
              "चुनिए (रविवार नहीं)।",
        "hinglish": "{slot_label} mein kis din deliver karein? {first_date} se {last_date} ke beech koi "
                    "din chuniye (Sunday nahi).",
        "ta": "{slot_label} நேரத்தில் எந்த நாள் டெலிவரி செய்யலாம்? {first_date} முதல் {last_date} "
              "வரை ஒரு நாள் தேர்வு செய்யுங்கள் (ஞாயிறு தவிர).",
    },
    "clarify_slot": {
        "en": "You mentioned more than one day or time. Which one should we use?",
        "hi": "आपने एक से ज़्यादा दिन या समय बताए। हम कौन सा रखें?",
        "hinglish": "Aapne ek se zyada din ya time bataye. Hum kaunsa rakhein?",
        "ta": "நீங்கள் ஒன்றுக்கு மேற்பட்ட நாள் அல்லது நேரம் சொன்னீர்கள். எதை எடுத்துக்கொள்ளலாம்?",
    },
    # ------------------------------------------------------------ re-attempt: confirm-backs
    "confirm_reattempt": {
        "en": "We will deliver again on {when}. " + _CONFIRM["en"],
        "hi": "दोबारा डिलीवरी: {when}। " + _CONFIRM["hi"],
        "hinglish": "Dobara delivery: {when}. " + _CONFIRM["hinglish"],
        "ta": "மீண்டும் டெலிவரி: {when}. " + _CONFIRM["ta"],
    },
    "confirm_alt_sunday": {
        "en": "We do not deliver on Sundays. The nearest option is {when}. " + _CONFIRM["en"],
        "hi": "रविवार को डिलीवरी नहीं होती। सबसे नज़दीकी समय: {when}। " + _CONFIRM["hi"],
        "hinglish": "Sunday ko delivery nahi hoti. Sabse nazdeek option: {when}. " + _CONFIRM["hinglish"],
        "ta": "ஞாயிறு அன்று டெலிவரி இல்லை. கிடைக்கக்கூடிய நேரம்: {when}. " + _CONFIRM["ta"],
    },
    "confirm_alt_too_far": {
        "en": "We can deliver only until {last_date}. The nearest option is {when}. " + _CONFIRM["en"],
        "hi": "हम केवल {last_date} तक डिलीवर कर सकते हैं। सबसे नज़दीकी समय: {when}। " + _CONFIRM["hi"],
        "hinglish": "Hum sirf {last_date} tak deliver kar sakte hain. Sabse nazdeek option: {when}. "
                    + _CONFIRM["hinglish"],
        "ta": "{last_date} வரை மட்டுமே டெலிவரி செய்ய முடியும். கிடைக்கக்கூடிய நேரம்: {when}. " + _CONFIRM["ta"],
    },
    "confirm_alt_slot_passed": {
        "en": "That time has already passed. The next option is {when}. " + _CONFIRM["en"],
        "hi": "वह समय निकल चुका है। अगला समय: {when}। " + _CONFIRM["hi"],
        "hinglish": "Woh time nikal chuka hai. Agla option: {when}. " + _CONFIRM["hinglish"],
        "ta": "அந்த நேரம் கடந்துவிட்டது. அடுத்த நேரம்: {when}. " + _CONFIRM["ta"],
    },
    # ------------------------------------------------------------ address
    "ask_address": {
        "en": "Please send the full address: house or flat number, a landmark and the 6-digit pincode.",
        "hi": "कृपया पूरा पता भेजें: मकान या फ्लैट नंबर, पास का लैंडमार्क और 6 अंकों का पिनकोड।",
        "hinglish": "Please pura address bhejiye: ghar ya flat number, paas ka landmark aur 6 digit ka "
                    "pincode.",
        "ta": "முழு முகவரியை அனுப்புங்கள்: வீடு அல்லது ஃப்ளாட் எண், அருகிலுள்ள அடையாளம் மற்றும் 6 "
              "இலக்க பின்கோடு.",
    },
    "ask_pincode": {
        "en": "Please send the 6-digit pincode of this address.",
        "hi": "कृपया इस पते का 6 अंकों का पिनकोड भेजें।",
        "hinglish": "Please is address ka 6 digit ka pincode bhejiye.",
        "ta": "இந்த முகவரியின் 6 இலக்க பின்கோடை அனுப்புங்கள்.",
    },
    "pincode_invalid": {
        "en": "{pincode} is not a valid pincode. Please send the correct 6-digit pincode.",
        "hi": "{pincode} सही पिनकोड नहीं है। कृपया सही 6 अंकों का पिनकोड भेजें।",
        "hinglish": "{pincode} sahi pincode nahi hai. Please sahi 6 digit ka pincode bhejiye.",
        "ta": "{pincode} சரியான பின்கோடு அல்ல. சரியான 6 இலக்க பின்கோடை அனுப்புங்கள்.",
    },
    "pincode_unserviceable": {
        "en": "Sorry, we cannot deliver to pincode {pincode}. Please check it and send the correct "
              "pincode, or ask us to return the order to {brand}.",
        "hi": "माफ़ कीजिए, पिनकोड {pincode} पर हम डिलीवर नहीं कर सकते। कृपया पिनकोड जाँचकर सही पिनकोड "
              "भेजें, या ऑर्डर {brand} को वापस भेजने के लिए कहें।",
        "hinglish": "Sorry, pincode {pincode} par hum deliver nahi kar sakte. Please pincode check karke "
                    "sahi pincode bhejiye, ya order {brand} ko wapas bhejne ke liye kahein.",
        "ta": "மன்னிக்கவும், {pincode} பின்கோடுக்கு டெலிவரி செய்ய முடியாது. பின்கோடை சரிபார்த்து "
              "சரியானதை அனுப்புங்கள், அல்லது ஆர்டரை {brand}-க்கு திருப்பி அனுப்பச் சொல்லுங்கள்.",
    },
    # A pincode was given but no house / flat number and street yet.
    "ask_address_line": {
        "en": "Please send the house or flat number and the street of this address, with a landmark.",
        "hi": "कृपया इस पते का मकान या फ्लैट नंबर और गली, पास के लैंडमार्क के साथ भेजें।",
        "hinglish": "Please is address ka ghar ya flat number aur street, paas ke landmark ke saath bhejiye.",
        "ta": "இந்த முகவரியின் வீடு அல்லது ஃப்ளாட் எண், தெரு மற்றும் அருகிலுள்ள அடையாளத்தை அனுப்புங்கள்.",
    },
    # R-04b F9: the new pincode is in another postal circle and its city is not known to us.
    "ask_city": {
        "en": "Which city is this address in?",
        "hi": "यह पता किस शहर में है?",
        "hinglish": "Yeh address kis shehar mein hai?",
        "ta": "இந்த முகவரி எந்த நகரத்தில் உள்ளது?",
    },
    # R-04b F10: the address turn also named a delivery time; it was not booked, ops follow up.
    "address_slot_note": {
        "en": "The delivery time you asked for has not been booked yet. Our delivery team will contact "
              "you to arrange the delivery day.",
        "hi": "आपने जो डिलीवरी का समय बताया, वह अभी बुक नहीं हुआ है। हमारी डिलीवरी टीम डिलीवरी का दिन "
              "तय करने के लिए आपसे संपर्क करेगी।",
        "hinglish": "Aapne jo delivery time bataya, woh abhi book nahi hua hai. Hamari delivery team "
                    "delivery ka din tay karne ke liye aapse sampark karegi.",
        "ta": "நீங்கள் கேட்ட டெலிவரி நேரம் இன்னும் பதிவு செய்யப்படவில்லை. டெலிவரி தேதியை முடிவு செய்ய "
              "எங்கள் டெலிவரி குழு உங்களைத் தொடர்பு கொள்ளும்.",
    },
    # The TMS pincode check failed (a read error): nothing was written, ops follow up.
    "pincode_check_failed": {
        "en": "Sorry, we could not check this pincode right now, so your address has not been changed. "
              "Our delivery team will contact you to confirm it.",
        "hi": "माफ़ कीजिए, अभी हम यह पिनकोड जाँच नहीं पाए, इसलिए आपका पता नहीं बदला गया है। हमारी "
              "डिलीवरी टीम इसकी पुष्टि के लिए आपसे संपर्क करेगी।",
        "hinglish": "Sorry, abhi hum yeh pincode check nahi kar paaye, isliye aapka address nahi badla gaya "
                    "hai. Hamari delivery team confirm karne ke liye aapse sampark karegi.",
        "ta": "மன்னிக்கவும், இப்போது இந்த பின்கோடை சரிபார்க்க முடியவில்லை, அதனால் உங்கள் முகவரி "
              "மாற்றப்படவில்லை. உறுதி செய்ய எங்கள் டெலிவரி குழு உங்களைத் தொடர்பு கொள்ளும்.",
    },
    "confirm_address": {
        "en": "We will deliver to this address: {address}. " + _CONFIRM["en"],
        "hi": "हम इस पते पर डिलीवर करेंगे: {address}। " + _CONFIRM["hi"],
        "hinglish": "Hum is address par deliver karenge: {address}. " + _CONFIRM["hinglish"],
        "ta": "இந்த முகவரிக்கு டெலிவரி செய்வோம்: {address}. " + _CONFIRM["ta"],
    },
    # A "no" to the address confirm-back: nothing written; ask for the address again.
    "declined_address": {
        "en": "Okay, the address has not been changed. Please send the correct address: house or flat "
              "number, a landmark and the 6-digit pincode.",
        "hi": "ठीक है, पता नहीं बदला गया। कृपया सही पता भेजें: मकान या फ्लैट नंबर, पास का लैंडमार्क और "
              "6 अंकों का पिनकोड।",
        "hinglish": "Theek hai, address nahi badla gaya. Please sahi address bhejiye: ghar ya flat number, "
                    "paas ka landmark aur 6 digit ka pincode.",
        "ta": "சரி, முகவரி மாற்றப்படவில்லை. சரியான முகவரியை அனுப்புங்கள்: வீடு அல்லது ஃப்ளாட் எண், "
              "அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடு.",
    },
    # ------------------------------------------------------------ prepaid (the TMS sends the link)
    # The amount is the shipment's COD amount as read from the TMS; never a changed price.
    "confirm_prepaid": {
        "en": "We will switch your {brand} order of ₹{amount} from cash on delivery to online payment, "
              "and our system will send you a payment link. " + _CONFIRM["en"],
        "hi": "हम आपके ₹{amount} के {brand} ऑर्डर को कैश ऑन डिलीवरी से ऑनलाइन भुगतान में बदल देंगे, "
              "और हमारा सिस्टम आपको पेमेंट लिंक भेजेगा। " + _CONFIRM["hi"],
        "hinglish": "Hum aapke ₹{amount} ke {brand} order ko cash on delivery se online payment mein badal "
                    "denge, aur hamara system aapko payment link bhejega. " + _CONFIRM["hinglish"],
        "ta": "உங்கள் ₹{amount} {brand} ஆர்டரை கேஷ் ஆன் டெலிவரியிலிருந்து ஆன்லைன் பேமெண்டாக "
              "மாற்றுவோம், எங்கள் சிஸ்டம் உங்களுக்கு பேமெண்ட் லிங்க் அனுப்பும். " + _CONFIRM["ta"],
    },
    # Same, when the shipment carries no COD amount.
    "confirm_prepaid_no_amount": {
        "en": "We will switch your {brand} order from cash on delivery to online payment, and our system "
              "will send you a payment link. " + _CONFIRM["en"],
        "hi": "हम आपके {brand} ऑर्डर को कैश ऑन डिलीवरी से ऑनलाइन भुगतान में बदल देंगे, और हमारा सिस्टम "
              "आपको पेमेंट लिंक भेजेगा। " + _CONFIRM["hi"],
        "hinglish": "Hum aapke {brand} order ko cash on delivery se online payment mein badal denge, aur "
                    "hamara system aapko payment link bhejega. " + _CONFIRM["hinglish"],
        "ta": "உங்கள் {brand} ஆர்டரை கேஷ் ஆன் டெலிவரியிலிருந்து ஆன்லைன் பேமெண்டாக மாற்றுவோம், எங்கள் "
              "சிஸ்டம் உங்களுக்கு பேமெண்ட் லிங்க் அனுப்பும். " + _CONFIRM["ta"],
    },
    # A "no" to the prepaid confirm-back: it stays cash on delivery; ask for a day instead.
    "declined_prepaid": {
        "en": "Okay, the order stays cash on delivery. When should we deliver? Please tell us a day from "
              "{first_date} to {last_date} (not Sunday) and a time: morning, afternoon or evening.",
        "hi": "ठीक है, ऑर्डर कैश ऑन डिलीवरी ही रहेगा। हम कब डिलीवर करें? {first_date} से {last_date} के "
              "बीच कोई दिन (रविवार नहीं) और समय बताइए: सुबह, दोपहर या शाम।",
        "hinglish": "Theek hai, order cash on delivery hi rahega. Hum kab deliver karein? {first_date} se "
                    "{last_date} ke beech koi din (Sunday nahi) aur time batayein: subah, dopahar ya shaam.",
        "ta": "சரி, ஆர்டர் கேஷ் ஆன் டெலிவரியாகவே இருக்கும். எப்போது டெலிவரி செய்யலாம்? {first_date} "
              "முதல் {last_date} வரை ஒரு நாள் (ஞாயிறு தவிர) மற்றும் நேரம் சொல்லுங்கள்: காலை, மதியம் "
              "அல்லது மாலை.",
    },
    # ------------------------------------------------------------ return (RTO)
    "confirm_rto": {
        "en": "We will return this order to the seller, {brand}, and it will not be delivered. "
              + _CONFIRM["en"],
        "hi": "हम यह ऑर्डर विक्रेता {brand} को वापस भेज देंगे, यह डिलीवर नहीं होगा। " + _CONFIRM["hi"],
        "hinglish": "Hum yeh order seller {brand} ko wapas bhej denge, yeh deliver nahi hoga. "
                    + _CONFIRM["hinglish"],
        "ta": "இந்த ஆர்டரை விற்பனையாளர் {brand}-க்கு திருப்பி அனுப்புவோம், அது டெலிவரி செய்யப்படாது. "
              + _CONFIRM["ta"],
    },
    # A "no" to the return confirm-back: nothing written; ask for a delivery day instead.
    "declined_rto": {
        "en": "Okay, we will not return it. When should we deliver? Please tell us a day from "
              "{first_date} to {last_date} (not Sunday) and a time: morning, afternoon or evening.",
        "hi": "ठीक है, हम इसे वापस नहीं भेजेंगे। हम कब डिलीवर करें? {first_date} से {last_date} के बीच "
              "कोई दिन (रविवार नहीं) और समय बताइए: सुबह, दोपहर या शाम।",
        "hinglish": "Theek hai, hum ise wapas nahi bhejenge. Hum kab deliver karein? {first_date} se "
                    "{last_date} ke beech koi din (Sunday nahi) aur time batayein: subah, dopahar ya shaam.",
        "ta": "சரி, இதைத் திருப்பி அனுப்ப மாட்டோம். எப்போது டெலிவரி செய்யலாம்? {first_date} முதல் "
              "{last_date} வரை ஒரு நாள் (ஞாயிறு தவிர) மற்றும் நேரம் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    # "Not ordered": asked once. A statement first (check with family), then one plain yes/no question
    # about the return (R-04b F1): only an explicit yes ("yes", "haan", "ஆம்", "return it") or the
    # customer insisting books the RTO; "ok" / "theek hai" re-asks; "no" / "don't return it" declines.
    # This is the one confirm-back that does not end in "Correct?" (it asks for "yes or no").
    # C-05a: a not_ordered intent received in this confirm state counts as confirm_yes.
    "confirm_not_ordered": {
        "en": "Sorry about this. Sometimes a family member orders from {brand}, so please check with "
              "them once. Do you want us to return this order to the seller, {brand}? Please reply yes or no.",
        "hi": "माफ़ कीजिए। कभी-कभी घर का कोई सदस्य {brand} से ऑर्डर कर देता है, कृपया एक बार उनसे "
              "पूछ लीजिए। क्या हम यह ऑर्डर विक्रेता {brand} को वापस भेज दें? कृपया हाँ या नहीं में जवाब दें।",
        "hinglish": "Sorry. Kabhi kabhi ghar ka koi member {brand} se order kar deta hai, ek baar unse "
                    "pooch lijiye. Kya hum yeh order seller {brand} ko wapas bhej dein? Please haan ya nahi "
                    "mein jawab dein.",
        "ta": "மன்னிக்கவும். சில நேரம் வீட்டில் வேறு ஒருவர் {brand}-இல் ஆர்டர் செய்திருக்கலாம், "
              "ஒருமுறை அவர்களிடம் கேட்டுப் பாருங்கள். இந்த ஆர்டரை விற்பனையாளர் {brand}-க்கு திருப்பி "
              "அனுப்ப வேண்டுமா? ஆம் அல்லது இல்லை என்று பதில் சொல்லுங்கள்.",
    },
    # ------------------------------------------------------------ results (success only on ok)
    "success_reattempt": {
        "en": "Done. Delivery booked: {when}. Thank you!",
        "hi": "हो गया। डिलीवरी बुक हो गई: {when}। धन्यवाद!",
        "hinglish": "Ho gaya. Delivery book ho gayi: {when}. Dhanyavaad!",
        "ta": "முடிந்தது. டெலிவரி பதிவு செய்யப்பட்டது: {when}. நன்றி!",
    },
    # C-fix6 N4: after a booking whose "yes" also asked "what time will he come?" / "will you call?".
    # Only what we know: the booked day and slot. No exact time, no call promise (the TMS gives neither).
    "visit_time_info": {
        "en": "Your delivery is booked for {when}. We cannot share an exact time within that slot, or "
              "whether the delivery partner will call before coming.",
        "hi": "आपकी डिलीवरी {when} के लिए बुक है। हम यह नहीं बता सकते कि डिलीवरी ठीक कितने बजे "
              "होगी, या डिलीवरी पार्टनर आने से पहले कॉल करेंगे या नहीं।",
        "hinglish": "Aapki delivery {when} ke liye book hai. Hum us slot ke andar exact time nahi bata sakte, "
                    "aur yeh bhi nahi ki delivery partner aane se pehle call karenge ya nahi.",
        "ta": "உங்கள் டெலிவரி பதிவு செய்யப்பட்டுள்ளது: {when}. அந்த நேரத்திற்குள் சரியான நேரத்தையோ, "
              "டெலிவரி பார்ட்னர் வருவதற்கு முன் அழைப்பாரா என்பதையோ எங்களால் சொல்ல முடியாது.",
    },
    "success_address": {
        "en": "Thank you. Your delivery address is updated.",
        "hi": "धन्यवाद। आपका डिलीवरी पता अपडेट हो गया है।",
        "hinglish": "Dhanyavaad. Aapka delivery address update ho gaya hai.",
        "ta": "நன்றி. உங்கள் டெலிவரி முகவரி புதுப்பிக்கப்பட்டது.",
    },
    # Only when the TMS answer shows the payment link (or the PREPAID payment mode) it set.
    "success_prepaid": {
        "en": "Done. Your order is now set to online payment, and the payment link has been sent to you. "
              "Please pay only through that link.",
        "hi": "हो गया। आपका ऑर्डर अब ऑनलाइन भुगतान पर है, और पेमेंट लिंक आपको भेज दिया गया है। कृपया "
              "केवल उसी लिंक से भुगतान करें।",
        "hinglish": "Ho gaya. Aapka order ab online payment par hai, aur payment link aapko bhej diya gaya "
                    "hai. Please sirf usi link se pay karein.",
        "ta": "முடிந்தது. உங்கள் ஆர்டர் இப்போது ஆன்லைன் பேமெண்டுக்கு மாற்றப்பட்டுள்ளது, பேமெண்ட் லிங்க் உங்களுக்கு "
              "அனுப்பப்பட்டது. அந்த லிங்க் மூலம் மட்டுமே செலுத்துங்கள்.",
    },
    # The switch is confirmed (a read-back showed it) but no TMS answer showed the link itself.
    "success_prepaid_mode": {
        "en": "Done. Your order is now set to online payment. Please pay only through the official "
              "Dellivery payment link.",
        "hi": "हो गया। आपका ऑर्डर अब ऑनलाइन भुगतान पर है। कृपया केवल Dellivery के आधिकारिक पेमेंट लिंक "
              "से भुगतान करें।",
        "hinglish": "Ho gaya. Aapka order ab online payment par hai. Please sirf Dellivery ke official "
                    "payment link se pay karein.",
        "ta": "முடிந்தது. உங்கள் ஆர்டர் இப்போது ஆன்லைன் பேமெண்டுக்கு மாற்றப்பட்டுள்ளது. Dellivery-இன் அதிகாரப்பூர்வ "
              "பேமெண்ட் லிங்க் மூலம் மட்டுமே செலுத்துங்கள்.",
    },
    "success_rto": {
        "en": "Done. Your {brand} order will be returned and will not be delivered.",
        "hi": "हो गया। आपका {brand} ऑर्डर वापस भेजा जाएगा, यह डिलीवर नहीं होगा।",
        "hinglish": "Ho gaya. Aapka {brand} order wapas bheja jayega, yeh deliver nahi hoga.",
        "ta": "முடிந்தது. உங்கள் {brand} ஆர்டர் திருப்பி அனுப்பப்படும், டெலிவரி செய்யப்படாது.",
    },
    "write_failed": {
        "en": "Sorry, we could not save this change in our system. Our delivery team will contact "
              "you to sort it out.",
        "hi": "माफ़ कीजिए, यह बदलाव हमारे सिस्टम में सेव नहीं हो पाया। हमारी डिलीवरी टीम आपसे "
              "संपर्क करके इसे ठीक करेगी।",
        "hinglish": "Sorry, yeh change hamare system mein save nahi ho paya. Hamari delivery team aapse "
                    "sampark karke ise theek karegi.",
        "ta": "மன்னிக்கவும், இந்த மாற்றத்தை எங்கள் சிஸ்டத்தில் சேமிக்க முடியவில்லை. எங்கள் டெலிவரி "
              "குழு உங்களைத் தொடர்பு கொண்டு சரி செய்யும்.",
    },
    # D10: the write deadline passed without a confirmed result.
    "write_unconfirmed": {
        "en": "We have sent your request, but it is not confirmed yet. Our delivery team will check "
              "and follow up with you.",
        "hi": "आपका अनुरोध भेज दिया गया है, लेकिन अभी इसकी पुष्टि नहीं हुई है। हमारी डिलीवरी टीम "
              "जाँच करके आपको बताएगी।",
        "hinglish": "Aapki request bhej di gayi hai, lekin abhi confirm nahi hui hai. Hamari delivery "
                    "team check karke aapko batayegi.",
        "ta": "உங்கள் கோரிக்கையை அனுப்பியுள்ளோம், ஆனால் இன்னும் உறுதியாகவில்லை. எங்கள் டெலிவரி "
              "குழு சரிபார்த்து உங்களுக்குத் தெரிவிக்கும்.",
    },
    # The write never reached the TMS (unconfirmed, landed="no"): nothing was sent or booked. The
    # confirm-back is offered again once, with the explicit date; "yes" retries the same request.
    "confirm_retry_reattempt": {
        "en": "Sorry, your booking did not reach our system, so nothing is booked yet. We can try "
              "again now for {when}. " + _CONFIRM["en"],
        "hi": "माफ़ कीजिए, आपकी बुकिंग हमारे सिस्टम तक नहीं पहुँची, इसलिए अभी कुछ बुक नहीं हुआ है। हम "
              "अभी फिर से कोशिश कर सकते हैं: {when}। " + _CONFIRM["hi"],
        "hinglish": "Sorry, aapki booking hamare system tak nahi pahunchi, isliye abhi kuch book nahi hua "
                    "hai. Hum abhi phir se try kar sakte hain: {when}. " + _CONFIRM["hinglish"],
        "ta": "மன்னிக்கவும், உங்கள் பதிவு எங்கள் சிஸ்டத்தை அடையவில்லை, அதனால் இன்னும் எதுவும் பதிவு "
              "ஆகவில்லை. இப்போது மீண்டும் முயற்சிக்கலாம்: {when}. " + _CONFIRM["ta"],
    },
    # The same one-time offer for the other actions, restating what will be written.
    "confirm_retry_address": {
        "en": "Sorry, your request did not reach our system, so nothing has changed yet. We can try again "
              "now to deliver to this address: {address}. " + _CONFIRM["en"],
        "hi": "माफ़ कीजिए, आपका अनुरोध हमारे सिस्टम तक नहीं पहुँचा, इसलिए अभी कुछ नहीं बदला है। हम अभी फिर "
              "से कोशिश कर सकते हैं, इस पते पर डिलीवरी: {address}। " + _CONFIRM["hi"],
        "hinglish": "Sorry, aapki request hamare system tak nahi pahunchi, isliye abhi kuch nahi badla hai. "
                    "Hum abhi phir se try kar sakte hain, is address par delivery: {address}. "
                    + _CONFIRM["hinglish"],
        "ta": "மன்னிக்கவும், உங்கள் கோரிக்கை எங்கள் சிஸ்டத்தை அடையவில்லை, அதனால் இன்னும் எதுவும் "
              "மாறவில்லை. இப்போது மீண்டும் முயற்சிக்கலாம், இந்த முகவரிக்கு டெலிவரி: {address}. "
              + _CONFIRM["ta"],
    },
    "confirm_retry_prepaid": {
        "en": "Sorry, your request did not reach our system, so nothing has changed yet. We can try again "
              "now to switch your {brand} order to online payment. " + _CONFIRM["en"],
        "hi": "माफ़ कीजिए, आपका अनुरोध हमारे सिस्टम तक नहीं पहुँचा, इसलिए अभी कुछ नहीं बदला है। हम अभी फिर "
              "से कोशिश कर सकते हैं, आपके {brand} ऑर्डर को ऑनलाइन भुगतान में बदलने की। " + _CONFIRM["hi"],
        "hinglish": "Sorry, aapki request hamare system tak nahi pahunchi, isliye abhi kuch nahi badla hai. "
                    "Hum abhi phir se try kar sakte hain, aapke {brand} order ko online payment mein badalne "
                    "ki. " + _CONFIRM["hinglish"],
        "ta": "மன்னிக்கவும், உங்கள் கோரிக்கை எங்கள் சிஸ்டத்தை அடையவில்லை, அதனால் இன்னும் எதுவும் "
              "மாறவில்லை. உங்கள் {brand} ஆர்டரை ஆன்லைன் பேமெண்டாக மாற்ற இப்போது மீண்டும் "
              "முயற்சிக்கலாம். " + _CONFIRM["ta"],
    },
    "confirm_retry_rto": {
        "en": "Sorry, your request did not reach our system, so nothing has changed yet. We can try again "
              "now to return this order to the seller, {brand}. " + _CONFIRM["en"],
        "hi": "माफ़ कीजिए, आपका अनुरोध हमारे सिस्टम तक नहीं पहुँचा, इसलिए अभी कुछ नहीं बदला है। हम अभी फिर "
              "से कोशिश कर सकते हैं, यह ऑर्डर विक्रेता {brand} को वापस भेजने की। " + _CONFIRM["hi"],
        "hinglish": "Sorry, aapki request hamare system tak nahi pahunchi, isliye abhi kuch nahi badla hai. "
                    "Hum abhi phir se try kar sakte hain, yeh order seller {brand} ko wapas bhejne ki. "
                    + _CONFIRM["hinglish"],
        "ta": "மன்னிக்கவும், உங்கள் கோரிக்கை எங்கள் சிஸ்டத்தை அடையவில்லை, அதனால் இன்னும் எதுவும் "
              "மாறவில்லை. இந்த ஆர்டரை விற்பனையாளர் {brand}-க்கு திருப்பி அனுப்ப இப்போது மீண்டும் "
              "முயற்சிக்கலாம். " + _CONFIRM["ta"],
    },
    # A write that never reached the TMS, handed to ops: honest, no claim that it was sent.
    "write_not_sent": {
        "en": "Sorry, we could not send your request to our system, so nothing has changed yet. Our "
              "delivery team will follow up with you.",
        "hi": "माफ़ कीजिए, आपका अनुरोध हमारे सिस्टम तक नहीं भेजा जा सका, इसलिए अभी कुछ नहीं बदला है। "
              "हमारी डिलीवरी टीम आपसे संपर्क करेगी।",
        "hinglish": "Sorry, aapki request hamare system tak nahi bheji ja saki, isliye abhi kuch nahi badla "
                    "hai. Hamari delivery team aapse sampark karegi.",
        "ta": "மன்னிக்கவும், உங்கள் கோரிக்கையை எங்கள் சிஸ்டத்திற்கு அனுப்ப முடியவில்லை, அதனால் இன்னும் "
              "எதுவும் மாறவில்லை. எங்கள் டெலிவரி குழு உங்களைத் தொடர்பு கொள்ளும்.",
    },
    # A different slot after a booking (or duplicate_blocked): never re-book, hand to ops.
    "slot_change_handoff": {
        "en": "A delivery is already booked for this order, so we cannot change it here. Our "
              "delivery team will contact you about the change.",
        "hi": "इस ऑर्डर की डिलीवरी पहले से बुक है, इसलिए हम इसे यहाँ नहीं बदल सकते। हमारी डिलीवरी "
              "टीम बदलाव के लिए आपसे संपर्क करेगी।",
        "hinglish": "Is order ki delivery pehle se book hai, isliye hum ise yahan nahi badal sakte. "
                    "Hamari delivery team change ke liye aapse sampark karegi.",
        "ta": "இந்த ஆர்டருக்கு டெலிவரி ஏற்கனவே பதிவு செய்யப்பட்டுள்ளது, அதனால் இங்கே மாற்ற "
              "முடியாது. மாற்றத்திற்காக எங்கள் டெலிவரி குழு உங்களைத் தொடர்பு கொள்ளும்.",
    },
    # ------------------------------------------------------------ steering and safety
    "no_promise": {
        "en": "Sorry, we cannot offer any discount or refund. We can deliver your order again on a "
              "day that suits you, or return it to {brand}. Please tell us which you prefer.",
        "hi": "माफ़ कीजिए, हम कोई छूट या रिफंड नहीं दे सकते। हम आपका ऑर्डर आपके चुने दिन पर दोबारा "
              "डिलीवर कर सकते हैं, या इसे {brand} को वापस भेज सकते हैं। कृपया बताइए आप क्या चाहते हैं।",
        "hinglish": "Sorry, hum koi discount ya refund nahi de sakte. Hum aapka order aapke chune din par "
                    "dobara deliver kar sakte hain, ya ise {brand} ko wapas bhej sakte hain. Please "
                    "batayein aap kya chahte hain.",
        "ta": "மன்னிக்கவும், தள்ளுபடி அல்லது ரீஃபண்ட் தர இயலாது. உங்களுக்கு வசதியான நாளில் "
              "மீண்டும் டெலிவரி செய்யலாம், அல்லது {brand}-க்கு திருப்பி அனுப்பலாம். எதை "
              "விரும்புகிறீர்கள் என்று சொல்லுங்கள்.",
    },
    "redirect": {
        "en": "Sorry, we can only help with your {brand} delivery here. Please tell us when to "
              "deliver it, or send a corrected address.",
        "hi": "माफ़ कीजिए, हम यहाँ केवल आपकी {brand} डिलीवरी में मदद कर सकते हैं। कृपया बताइए कब "
              "डिलीवर करें, या सही पता भेजें।",
        "hinglish": "Sorry, hum yahan sirf aapki {brand} delivery mein madad kar sakte hain. Please "
                    "batayein kab deliver karein, ya sahi address bhejiye.",
        "ta": "மன்னிக்கவும், இங்கே உங்கள் {brand} டெலிவரிக்கு மட்டுமே உதவ முடியும். எப்போது டெலிவரி "
              "செய்யலாம் என்று சொல்லுங்கள், அல்லது சரியான முகவரியை அனுப்புங்கள்.",
    },
    "clarify": {
        "en": "Sorry, we did not understand. Please tell us one of these: a new delivery day and "
              "time, a corrected address, online payment, or a return.",
        "hi": "माफ़ कीजिए, समझ नहीं आया। कृपया इनमें से एक बताइए: नई डिलीवरी का दिन और समय, सही "
              "पता, ऑनलाइन भुगतान, या वापसी।",
        "hinglish": "Sorry, samajh nahi aaya. Please inmein se ek batayein: nayi delivery ka din aur "
                    "time, sahi address, online payment, ya wapas bhejna.",
        "ta": "மன்னிக்கவும், புரியவில்லை. இவற்றில் ஒன்றைச் சொல்லுங்கள்: புதிய டெலிவரி நாள் "
              "மற்றும் நேரம், சரியான முகவரி, ஆன்லைன் பேமெண்ட், அல்லது திருப்பி அனுப்புதல்.",
    },
    # `clarify` for a brand without online payment (C-11, NO_PREPAID).
    "clarify_no_prepaid": {
        "en": "Sorry, we did not understand. Please tell us one of these: a new delivery day and "
              "time, a corrected address, or a return.",
        "hi": "माफ़ कीजिए, समझ नहीं आया। कृपया इनमें से एक बताइए: नई डिलीवरी का दिन और समय, सही "
              "पता, या वापसी।",
        "hinglish": "Sorry, samajh nahi aaya. Please inmein se ek batayein: nayi delivery ka din aur "
                    "time, sahi address, ya wapas bhejna.",
        "ta": "மன்னிக்கவும், புரியவில்லை. இவற்றில் ஒன்றைச் சொல்லுங்கள்: புதிய டெலிவரி நாள் "
              "மற்றும் நேரம், சரியான முகவரி, அல்லது திருப்பி அனுப்புதல்.",
    },
    # The customer said "no" to a confirm-back: nothing was written.
    "declined": {
        "en": "Okay, nothing has been changed. Please tell us the correct details.",
        "hi": "ठीक है, कुछ नहीं बदला गया। कृपया सही जानकारी बताइए।",
        "hinglish": "Theek hai, kuch nahi badla gaya. Please sahi details batayein.",
        "ta": "சரி, எதுவும் மாற்றப்படவில்லை. சரியான விவரங்களைச் சொல்லுங்கள்.",
    },
    # Terminal, no write-back. ops_contact comes from configuration.
    "abuse_close": {
        "en": "Sorry for the trouble. We will end this chat here. For help with your order, please "
              "contact our support team: {ops_contact}.",
        "hi": "असुविधा के लिए माफ़ी। हम यह बातचीत यहीं बंद कर रहे हैं। ऑर्डर में मदद के लिए हमारी "
              "सपोर्ट टीम से संपर्क करें: {ops_contact}।",
        "hinglish": "Pareshani ke liye sorry. Hum yeh chat yahin band kar rahe hain. Order mein madad ke "
                    "liye hamari support team se sampark karein: {ops_contact}.",
        "ta": "சிரமத்திற்கு மன்னிக்கவும். இந்த உரையாடலை இங்கே முடிக்கிறோம். உங்கள் ஆர்டர் பற்றிய "
              "உதவிக்கு எங்கள் உதவிக் குழுவைத் தொடர்பு கொள்ளுங்கள்: {ops_contact}.",
    },
    # Sent once after STOP; nothing is sent afterwards.
    "opt_out_ack": {
        "en": "Okay. You will not get any more messages from us about this order.",
        "hi": "ठीक है। इस ऑर्डर के बारे में अब आपको हमारी ओर से कोई मैसेज नहीं आएगा।",
        "hinglish": "Theek hai. Is order ke baare mein ab aapko humse koi message nahi aayega.",
        "ta": "சரி. இந்த ஆர்டர் பற்றி இனி உங்களுக்கு எங்களிடமிருந்து செய்திகள் வராது.",
    },
    # The single no-reply reminder (C-07): the explicit dates of the re-attempt window, no yes/no question.
    "reminder": {
        "en": "Reminder from Dellivery: your {brand} order is still waiting for delivery. We can deliver "
              "it on a day from {first_date} to {last_date} (not Sunday). Please reply here to arrange "
              "it. Reply STOP to stop messages.",
        "hi": "Dellivery की ओर से रिमाइंडर: आपका {brand} ऑर्डर अभी भी डिलीवरी के इंतज़ार में है। हम इसे "
              "{first_date} से {last_date} के बीच किसी दिन (रविवार नहीं) डिलीवर कर सकते हैं। कृपया "
              "यहाँ जवाब दें। मैसेज बंद करने के लिए STOP लिखें।",
        "hinglish": "Dellivery se reminder: aapka {brand} order abhi bhi delivery ka wait kar raha hai. "
                    "Hum ise {first_date} se {last_date} ke beech kisi din (Sunday nahi) deliver kar "
                    "sakte hain. Please yahan reply karein. Messages band karne ke liye STOP likhein.",
        "ta": "Dellivery நினைவூட்டல்: உங்கள் {brand} ஆர்டர் இன்னும் டெலிவரிக்காக காத்திருக்கிறது. "
              "{first_date} முதல் {last_date} வரை ஒரு நாளில் (ஞாயிறு தவிர) டெலிவரி செய்யலாம். "
              "இங்கே பதில் அனுப்புங்கள். செய்திகளை நிறுத்த STOP என்று அனுப்புங்கள்.",
    },
    "handoff": {
        "en": "We are passing this to our delivery team. They will contact you about your order.",
        "hi": "हम यह बात अपनी डिलीवरी टीम को भेज रहे हैं। वे आपके ऑर्डर के बारे में आपसे संपर्क "
              "करेंगे।",
        "hinglish": "Hum yeh baat hamari delivery team ko bhej rahe hain. Woh aapke order ke baare mein "
                    "aapse sampark karenge.",
        "ta": "இதை எங்கள் டெலிவரி குழுவுக்கு அனுப்புகிறோம். அவர்கள் உங்கள் ஆர்டர் பற்றி உங்களைத் "
              "தொடர்பு கொள்வார்கள்.",
    },
    "thanks": {
        "en": "Thank you! Have a good day.",
        "hi": "धन्यवाद! आपका दिन शुभ हो।",
        "hinglish": "Dhanyavaad! Aapka din accha ho.",
        "ta": "நன்றி! இந்த நாள் இனிய நாளாக அமையட்டும்.",
    },
}

KEYS: tuple[str, ...] = tuple(TEMPLATES)

# The only templates that end in a yes/no question. A bare "yes" may only ever answer one of these.
YES_NO_KEYS: frozenset[str] = frozenset({
    "confirm_reattempt", "confirm_alt_sunday", "confirm_alt_too_far", "confirm_alt_slot_passed",
    "confirm_address", "confirm_prepaid", "confirm_prepaid_no_amount", "confirm_rto", "confirm_not_ordered",
    "confirm_retry_reattempt", "confirm_retry_address", "confirm_retry_prepaid", "confirm_retry_rto",
})

_GREETINGS = {
    "CUSTOMER_NOT_REACHABLE": "greeting_not_reachable",
    "ADDRESS_ISSUE": "greeting_address_issue",
    "FUTURE_DELIVERY_REQUESTED": "greeting_future_delivery",
    "CUSTOMER_REFUSED": "greeting_refused",
    "COD_NOT_READY": "greeting_cod_not_ready",
}
_OPENERS = {
    "CUSTOMER_NOT_REACHABLE": "opener_not_reachable",
    "ADDRESS_ISSUE": "opener_address_issue",
    "FUTURE_DELIVERY_REQUESTED": "opener_future_delivery",
    "CUSTOMER_REFUSED": "opener_refused",
    "COD_NOT_READY": "opener_cod_not_ready",
}
_ALT_CONFIRM = {
    "sunday": "confirm_alt_sunday",
    "too_far": "confirm_alt_too_far",
    "past": "confirm_alt_slot_passed",
    "slot_passed": "confirm_alt_slot_passed",
}
# C-11: what a brand with `prepaid_enabled: false` sends instead of the templates that offer online
# payment (the prepaid confirm-back and its replies are never reached for such a brand).
NO_PREPAID = {
    "greeting_cod_not_ready": "greeting_other",
    "opener_cod_not_ready": "opener_other",
    "clarify": "clarify_no_prepaid",
}
_NEAR = {"en": "near {}", "hi": "{} के पास", "hinglish": "{} ke paas", "ta": "{} அருகில்"}
_PINCODE = {"en": "pincode {}", "hi": "पिनकोड {}", "hinglish": "pincode {}", "ta": "பின்கோடு {}"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f​-‏ -‮]")


def template_fields(text: str) -> set[str]:
    """Field names used by one template string."""
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def greeting_key(reason_code: str | None) -> str:
    """Greeting for an NDR, from its reason_code only (never the courier remark)."""
    code = reason_code.strip().upper() if isinstance(reason_code, str) else ""
    return _GREETINGS.get(code, "greeting_other")


def opener_key(reason_code: str | None) -> str:
    """Reply to a greeting / "who is this" opener: who we are, the NDR reason and its ask."""
    code = reason_code.strip().upper() if isinstance(reason_code, str) else ""
    return _OPENERS.get(code, "opener_other")


def alt_confirm_key(check_reason: str) -> str:
    """Confirm-back offering the nearest valid slot for a ``slots.check`` failure reason."""
    return _ALT_CONFIRM[check_reason]


def _clean(value) -> str:
    text = unicodedata.normalize("NFC", str(value))
    text = " ".join(_CONTROL.sub(" ", text).split())
    return text[:MAX_FIELD_LEN].rstrip()


def _address(lang: str, line1: str, landmark: str, city: str, pincode: str) -> str:
    parts = [line1]
    if landmark:
        parts.append(_NEAR[lang].format(landmark))
    if city:
        parts.append(city)
    parts.append(_PINCODE[lang].format(pincode))
    return ", ".join(parts)


def _options(value, lang: str) -> str:
    """``options``: (date, slot) pairs, each written with ``format_date_slot`` (explicit dates)."""
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise TypeError("options: pass a list of (date, slot) pairs")
    parts = []
    for item in value:
        if not (isinstance(item, (list, tuple)) and len(item) == 2 and isinstance(item[0], date)
                and not isinstance(item[0], datetime) and item[1] in SLOTS):
            raise ValueError("options: each item must be (date, slot)")
        parts.append(format_date_slot(item[0], item[1], lang))
    return "; ".join(parts)


def _values(lang: str, fields: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in fields.items():
        if isinstance(value, datetime):
            raise TypeError(f"{name}: pass a date in IST, not a datetime")
        if value is None:
            continue
        if name == "options":
            out[name] = _options(value, lang)
            continue
        out[name] = format_date(value, lang) if isinstance(value, date) else _clean(value)
    slot = fields.get("slot")
    if slot is not None:
        if slot not in SLOTS:
            raise ValueError(f"unknown slot {slot!r}")
        out["slot_label"] = SLOT_LABELS[lang][slot]
        if isinstance(fields.get("date"), date):
            out["when"] = format_date_slot(fields["date"], slot, lang)
    if out.get("line1") and out.get("pincode"):
        out["address"] = _address(lang, out["line1"], out.get("landmark", ""), out.get("city", ""),
                                  out["pincode"])
    return out


def _render_one(key: str, lang: str, fields: dict) -> str:
    template = TEMPLATES[key][lang]
    values = _values(lang, fields)
    missing = sorted(name for name in template_fields(template) if not values.get(name))
    if missing:
        raise ValueError(f"template {key!r} needs non-empty field(s): {', '.join(missing)}")
    return template.format_map(values)


def render(key: str, lang: str | None, **fields) -> str:
    """Fill template `key` in `lang` (en + hi when the language is unknown); see the module doc."""
    if key not in TEMPLATES:
        raise KeyError(key)
    code = normalize_language(lang)
    langs = (code,) if code else BILINGUAL
    text = "\n".join(_render_one(key, one, fields) for one in langs)
    verdict = check_promise(text)
    if verdict.blocked:
        raise PromiseBlockedError(key, verdict.reasons)
    return text
