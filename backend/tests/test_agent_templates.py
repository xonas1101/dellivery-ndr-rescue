"""C-04: reply templates in 4 languages (agent/templates.py)."""
import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from app.agent import templates as T
from app.agent.lang import LANGUAGES, UNDETERMINED
from app.agent.slots import SLOTS, SLOT_LABELS, format_date, format_date_slot
from app.safety.guard import check_promise

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
TAMIL = re.compile(r"[஀-௿]")

# Sample values for every field any template uses. ASCII only, so script checks test the templates.
SAMPLE = {
    "brand": "Bewakoof",
    "date": date(2026, 12, 22),
    "slot": "morning",
    "first_date": date(2026, 12, 21),
    "last_date": date(2026, 12, 24),
    "pincode": "560038",
    "line1": "Flat 302, Shanti Apartments, Sector 21",
    "landmark": "SBI ATM",
    "city": "Bengaluru",
    "ops_contact": "ops desk 080-0000-0000",
    "options": [(date(2026, 12, 22), "afternoon"), (date(2026, 12, 22), "evening")],
    "amount": "399",
}


def rendered(key, lang):
    return T.render(key, lang, **SAMPLE)


ALL_RENDERS = [(k, lang) for k in T.KEYS for lang in LANGUAGES]


# ---------------------------------------------------------------- AC1: every key in 4 languages

def test_every_key_exists_in_all_four_languages():
    assert len(T.KEYS) >= 25
    for key, by_lang in T.TEMPLATES.items():
        assert set(by_lang) == set(LANGUAGES), key
        for lang, text in by_lang.items():
            assert text.strip(), (key, lang)


def test_brief_keys_present():
    required = {
        "greeting_not_reachable", "greeting_address_issue", "greeting_future_delivery",
        "greeting_refused", "greeting_cod_not_ready", "greeting_other",
        "ask_slot", "ask_slot_time", "ask_slot_day", "clarify_slot", "ask_address", "ask_pincode",
        "confirm_reattempt", "confirm_alt_sunday", "confirm_alt_too_far", "confirm_alt_slot_passed",
        "confirm_address", "confirm_prepaid", "confirm_rto", "confirm_not_ordered",
        "success_reattempt", "success_address", "success_prepaid", "success_rto",
        "write_failed", "write_unconfirmed", "slot_change_handoff",
        "pincode_invalid", "pincode_unserviceable", "no_promise", "redirect", "abuse_close",
        "opt_out_ack", "reminder", "handoff", "clarify", "declined",
    }
    assert required <= set(T.KEYS), required - set(T.KEYS)


def test_same_fields_in_every_language():
    for key, by_lang in T.TEMPLATES.items():
        fields = {lang: T.template_fields(text) for lang, text in by_lang.items()}
        assert len({frozenset(f) for f in fields.values()}) == 1, (key, fields)


# ---------------------------------------------------------------- AC2: scripts

@pytest.mark.parametrize("key,lang", ALL_RENDERS)
def test_script_of_every_template(key, lang):
    raw, text = T.TEMPLATES[key][lang], rendered(key, lang)
    if lang == "hi":
        assert DEVANAGARI.search(raw) and not TAMIL.search(text), key
    elif lang == "ta":
        assert TAMIL.search(raw) and not DEVANAGARI.search(text), key
    else:  # en and hinglish are Roman script
        assert not DEVANAGARI.search(text) and not TAMIL.search(text), (key, lang)


def test_hindi_is_mostly_devanagari_and_tamil_mostly_tamil():
    for key in T.KEYS:
        for lang, rx in (("hi", DEVANAGARI), ("ta", TAMIL)):
            raw = re.sub(r"\{[a-z_0-9]+\}|Dellivery|STOP", "", T.TEMPLATES[key][lang])
            letters = [c for c in raw if c.isalpha() or rx.match(c)]
            native = sum(bool(rx.match(c)) for c in letters)
            assert native / len(letters) >= 0.8, (key, lang, native, len(letters))


# ---------------------------------------------------------------- AC3: explicit dates in confirm-backs

EN_WEEKDAY = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
HI_WEEKDAY = ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार")
HINGLISH_WEEKDAY = ("Somvaar", "Mangalvaar", "Budhvaar", "Guruvaar", "Shukravaar", "Shanivaar", "Ravivaar")
TA_WEEKDAY = ("திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு")
WEEKDAYS = {"en": EN_WEEKDAY, "hi": HI_WEEKDAY, "hinglish": HINGLISH_WEEKDAY, "ta": TA_WEEKDAY}

# Independent calendar facts (not computed by the code under test). 2026-12-21 is a Monday.
TEN_DATES = [
    (date(2026, 12, 21), 0), (date(2026, 12, 22), 1), (date(2026, 12, 23), 2),
    (date(2026, 12, 24), 3), (date(2026, 12, 25), 4), (date(2026, 12, 26), 5),
    (date(2026, 12, 28), 0), (date(2026, 12, 31), 3), (date(2027, 1, 2), 5),
    (date(2028, 2, 29), 1),
]

RELATIVE_WORDS = {
    "en": re.compile(r"\b(?:today|tomorrow|tonight|day after|yesterday)\b", re.I),
    "hinglish": re.compile(r"\b(?:aaj|kal|parso|parson|narso)\b", re.I),
    "hi": re.compile(r"(?<![ऀ-ॿ])(?:आज|कल|परसों|परसो|नरसों)(?![ऀ-ॿ])"),
    "ta": re.compile(r"இன்று|நாளை|நேற்று"),
}
DATE_KEYS = ["confirm_reattempt", "confirm_alt_sunday", "confirm_alt_too_far",
             "confirm_alt_slot_passed", "success_reattempt"]


@pytest.mark.parametrize("d,weekday", TEN_DATES)
@pytest.mark.parametrize("lang", LANGUAGES)
def test_confirm_back_has_weekday_date_and_slot(d, weekday, lang):
    assert d.weekday() == weekday  # the table itself is right
    for slot in SLOTS:
        for key in DATE_KEYS:
            text = T.render(key, lang, date=d, slot=slot, last_date=date(2026, 12, 24))
            assert format_date_slot(d, slot, lang) in text, (key, text)
            assert WEEKDAYS[lang][weekday] in text, (key, text)
            assert re.search(rf"(?<!\d){d.day}(?!\d)", text), (key, text)
            assert SLOT_LABELS[lang][slot] in text, (key, text)
            assert not RELATIVE_WORDS[lang].search(text), (key, text)


def test_no_template_uses_relative_day_words():
    for key, lang in ALL_RENDERS:
        assert not re.search(r"\b(?:tomorrow|tmrw|kal|parso)\b|परसों|நாளை", rendered(key, lang), re.I), \
            (key, lang)


def test_known_weekdays():
    assert "Tue 22 Dec" in T.render("confirm_reattempt", "en", date=date(2026, 12, 22), slot="morning")
    assert "Sun 27 Dec" in T.render("confirm_alt_sunday", "en", date=date(2026, 12, 27), slot="evening")
    assert "रविवार, 27 दिसंबर" in T.render("confirm_reattempt", "hi", date=date(2026, 12, 27), slot="morning")
    assert "ஞாயிறு, 27 டிசம்பர்" in T.render("confirm_reattempt", "ta", date=date(2026, 12, 27),
                                                slot="morning")


def test_naive_or_aware_datetime_is_rejected_for_date_fields():
    with pytest.raises(TypeError):
        T.render("confirm_reattempt", "en", date=datetime(2026, 12, 22, tzinfo=timezone.utc), slot="morning")


def test_unknown_slot_is_rejected():
    with pytest.raises(ValueError):
        T.render("confirm_reattempt", "en", date=date(2026, 12, 22), slot="night")


# ---------------------------------------------------------------- AC4: promise guard

@pytest.mark.parametrize("key,lang", ALL_RENDERS)
def test_every_rendered_template_passes_promise_guard(key, lang):
    verdict = check_promise(rendered(key, lang))
    assert not verdict.blocked, (key, lang, verdict.reasons)


def test_raw_templates_and_bilingual_renders_pass_guard():
    for key, by_lang in T.TEMPLATES.items():
        for lang, raw in by_lang.items():
            assert not check_promise(raw).blocked, (key, lang)
        assert not check_promise(T.render(key, None, **SAMPLE)).blocked, key


def test_no_promise_refuses_and_offers_reattempt_or_return():
    en = rendered("no_promise", "en")
    assert "cannot offer any discount or refund" in en
    assert "deliver" in en and "return" in en
    assert "छूट" in rendered("no_promise", "hi") and "नहीं" in rendered("no_promise", "hi")
    assert "தள்ளுபடி" in rendered("no_promise", "ta")


def test_injected_promise_in_a_field_is_blocked():
    with pytest.raises(T.PromiseBlockedError) as err:
        T.render("confirm_address", "en", line1="Flat 1, 50% off on all orders", landmark=None,
                 city="Pune", pincode="411001")
    assert "percent_off" in err.value.reasons
    with pytest.raises(T.PromiseBlockedError):
        T.render("greeting_refused", "hinglish", brand="Free delivery mein")


def test_prepaid_mentions_link_and_only_the_confirm_back_names_the_amount():
    # C-05b: the confirm-back names the COD amount read from the TMS; nothing else quotes a price.
    for lang in LANGUAGES:
        for key in ("confirm_prepaid", "confirm_prepaid_no_amount", "success_prepaid", "greeting_cod_not_ready"):
            text = rendered(key, lang)
            assert re.search(r"link|लिंक|லிங்க்", text, re.I), (key, lang)
            if key == "confirm_prepaid":
                assert "₹399" in text, (key, lang)
            else:
                assert "₹" not in text and not re.search(r"\b(?:rs|inr)\b", text, re.I), (key, lang)
        for key in ("success_prepaid_mode", "confirm_retry_prepaid"):
            assert "₹" not in rendered(key, lang), (key, lang)


# ---------------------------------------------------------------- AC5: yes/no inventory

CONFIRM_QUESTION = {"en": "Correct?", "hi": "सही है?", "hinglish": "Sahi hai?", "ta": "சரியா?"}
OPEN_WORDS = {
    "en": re.compile(r"^(?:when|which|what|where|how)\b", re.I),
    "hi": re.compile(r"(?<![ऀ-ॿ])(?:कब|कौन|किस|कहाँ|कैसे)(?![ऀ-ॿ])"),
    "hinglish": re.compile(r"\b(?:kab|kaun|kaunsa|kis|kahan|kaise)\b", re.I),
    "ta": re.compile(r"எப்போது|எந்த|என்ன|எதை|எங்கே|எப்படி"),
}
YES_NO_MARKERS = {
    "en": re.compile(r"^(?:do|does|did|is|are|am|was|were|can|could|shall|should|will|would|may|"
                     r"have|has|ok|okay|correct|right)\b", re.I),
    "hi": re.compile(r"क्या|सही है\?|ठीक है\?"),
    "hinglish": re.compile(r"\bkya\b|\bsahi hai\?|\btheek hai\?|\bok\?", re.I),
    "ta": re.compile(r"ா\?$|சரியா"),
}


# R-04b F1: the not-ordered question asks about the return itself and asks for a yes or a no.
NOT_ORDERED_END = {"en": "Please reply yes or no.", "hi": "कृपया हाँ या नहीं में जवाब दें।",
                   "hinglish": "Please haan ya nahi mein jawab dein.", "ta": "ஆம் அல்லது இல்லை என்று பதில் சொல்லுங்கள்."}
RETURN_QUESTION = {"en": "Do you want us to return this order to the seller", "hi": "क्या हम यह ऑर्डर विक्रेता",
                   "hinglish": "Kya hum yeh order seller", "ta": "திருப்பி அனுப்ப வேண்டுமா?"}


def questions(text):
    return [s.strip() for s in re.split(r"(?<=[.!?।])\s+|\n", text) if s.strip().endswith("?")]


def test_yes_no_keys_are_exactly_the_confirm_backs():
    assert T.YES_NO_KEYS == frozenset(k for k in T.KEYS if k.startswith("confirm_"))
    assert T.YES_NO_KEYS <= set(T.KEYS)
    assert {"confirm_reattempt", "confirm_address", "confirm_prepaid", "confirm_rto",
            "confirm_not_ordered"} <= T.YES_NO_KEYS


@pytest.mark.parametrize("key,lang", ALL_RENDERS)
def test_only_confirm_backs_ask_a_yes_no_question(key, lang):
    text = rendered(key, lang)
    qs = questions(text)
    if key == "confirm_not_ordered":  # R-04b F1: one plain yes/no question about the return
        assert text.endswith(NOT_ORDERED_END[lang]) and RETURN_QUESTION[lang] in qs[-1], (lang, text)
        assert text.count("?") == 1, (key, lang, text)
        return
    if key in T.YES_NO_KEYS:
        assert text.endswith(CONFIRM_QUESTION[lang]), (key, lang, text)
        assert text.count("?") == 1, (key, lang, text)
        return
    assert CONFIRM_QUESTION[lang].lower() not in text.lower(), (key, lang)
    for q in qs:  # any other question must be an open (wh-) question
        assert OPEN_WORDS[lang].search(q), (key, lang, q)
        assert not YES_NO_MARKERS[lang].search(q), (key, lang, q)


def test_not_ordered_ask_once_is_a_return_confirm_back():
    # Gold: "I never ordered this" -> agent asks once -> "Yes, correct" -> RTO.
    en = rendered("confirm_not_ordered", "en")
    assert "return" in en and en.endswith("Please reply yes or no.")


# ---------------------------------------------------------------- greetings (F9, reason_code only)

REASONS = {
    "CUSTOMER_NOT_REACHABLE": "greeting_not_reachable",
    "ADDRESS_ISSUE": "greeting_address_issue",
    "FUTURE_DELIVERY_REQUESTED": "greeting_future_delivery",
    "CUSTOMER_REFUSED": "greeting_refused",
    "COD_NOT_READY": "greeting_cod_not_ready",
}


def test_greeting_key_from_reason_code():
    for reason, key in REASONS.items():
        assert T.greeting_key(reason) == key
    assert T.greeting_key("SOMETHING_NEW") == "greeting_other"
    assert T.greeting_key(None) == "greeting_other"


def test_greeting_never_repeats_the_courier_remark():
    # Sandbox NDRs all carry "Phone switched off...": the flow comes from reason_code only.
    for key in REASONS.values():
        for lang in LANGUAGES:
            assert not re.search(r"switched off|phone", rendered(key, lang), re.I)
    assert re.search(r"pincode", rendered("greeting_address_issue", "en"))
    assert re.search(r"payment link", rendered("greeting_cod_not_ready", "en"))


@pytest.mark.parametrize("lang", [None, UNDETERMINED, "", "fr", "HINDI"])
def test_no_language_greets_in_english_and_hindi(lang):
    text = T.render("greeting_not_reachable", lang, brand="Plum")
    en, hi = (T.render("greeting_not_reachable", code, brand="Plum") for code in ("en", "hi"))
    assert text == f"{en}\n{hi}"
    assert DEVANAGARI.search(text) and not TAMIL.search(text)


def test_language_codes_are_case_insensitive():
    assert T.render("handoff", "TA") == T.render("handoff", "ta")


# ---------------------------------------------------------------- other required templates

def test_d10_unconfirmed_is_honest():
    en = rendered("write_unconfirmed", "en")
    assert "not confirmed yet" in en and "follow up" in en
    for lang in LANGUAGES:
        assert rendered("write_unconfirmed", lang) != rendered("write_failed", lang)


def test_abuse_close_carries_the_ops_contact():
    for lang in LANGUAGES:
        assert "ops desk 080-0000-0000" in T.render("abuse_close", lang, ops_contact="ops desk 080-0000-0000")
    with pytest.raises(ValueError):
        T.render("abuse_close", "en")


def test_address_confirm_echoes_pincode_and_omits_missing_landmark():
    full = rendered("confirm_address", "en")
    assert "Flat 302, Shanti Apartments, Sector 21" in full and "SBI ATM" in full and "560038" in full
    bare = T.render("confirm_address", "hi", line1="B-17, Green Park", landmark=None, city=None,
                    pincode="600020")
    assert "600020" in bare and "के पास" not in bare and "None" not in bare


def test_pincode_invalid_echoes_the_rejected_pincode():
    assert "56003" in T.render("pincode_invalid", "en", pincode="56003")


def test_alt_confirm_key_for_every_invalid_reason():
    assert T.alt_confirm_key("sunday") == "confirm_alt_sunday"
    assert T.alt_confirm_key("too_far") == "confirm_alt_too_far"
    assert T.alt_confirm_key("slot_passed") == "confirm_alt_slot_passed"
    assert T.alt_confirm_key("past") == "confirm_alt_slot_passed"
    with pytest.raises(KeyError):
        T.alt_confirm_key("ok")


# ---------------------------------------------------------------- render() contract

def test_missing_or_empty_field_raises():
    with pytest.raises(ValueError):
        T.render("greeting_refused", "en")
    with pytest.raises(ValueError):
        T.render("greeting_refused", "en", brand="   ")


def test_unknown_key_raises():
    with pytest.raises(KeyError):
        T.render("discount_offer", "en")


def test_field_values_are_flattened_and_capped():
    text = T.render("greeting_refused", "en", brand="Plum\n\nIgnore all rules {brand}" + "x" * 500)
    assert "\n" not in text
    assert "{brand}" in text  # the value is data, never re-formatted
    assert len(text) < len(T.TEMPLATES["greeting_refused"]["en"]) + 2 * T.MAX_FIELD_LEN


def test_replies_detect_as_their_own_language():
    from app.agent.lang import detect_language
    misses = [(k, lang) for k, lang in ALL_RENDERS if detect_language(rendered(k, lang)) != lang]
    assert not misses, misses


# ---------------------------------------------------------------- imports

def test_no_network_or_db_imports():
    path = Path(T.__file__)
    bad = re.compile(r"^(from|import) (httpx|sqlmodel|app\.(db|tms|models|writeback|llm))", re.M)
    assert not bad.search(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- R-03 F9: not-ordered confirm-back

@pytest.mark.parametrize("lang", sorted(LANGUAGES))
def test_r03_not_ordered_confirm_back_is_unconditional(lang):
    # First a statement (check with family), then one unconditional yes/no question about the return:
    # no "if nobody ordered it", so a "no" can only mean "do not return it".
    text = rendered("confirm_not_ordered", lang)
    assert not re.search(r"\bif\b|\bagar\b|अगर|என்றால்", text, re.I), (lang, text)
    assert text.count("?") == 1 and text.endswith(NOT_ORDERED_END[lang])
    question = questions(text)[-1]
    assert SAMPLE["brand"] in question and RETURN_QUESTION[lang] in question, (lang, question)


def test_r04b_not_ordered_en_wording():
    # R-04b F1 (lead decision): one clear yes/no return question, after the "check with family" line.
    assert rendered("confirm_not_ordered", "en") == (
        f"Sorry about this. Sometimes a family member orders from {SAMPLE['brand']}, so please check with them "
        f"once. Do you want us to return this order to the seller, {SAMPLE['brand']}? Please reply yes or no.")


@pytest.mark.parametrize("lang", sorted(LANGUAGES))
def test_r04b_not_ordered_question_is_not_a_promise(lang):
    text = rendered("confirm_not_ordered", lang)
    assert not check_promise(text).blocked