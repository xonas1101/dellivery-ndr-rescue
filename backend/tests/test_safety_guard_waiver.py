"""R-05 L3: "maaf / maafi" waivers next to a charge, fee or COD word are blocked; "maaf kijiye"
(sorry) is not."""
import pytest

from app.agent import templates
from app.safety.guard import check_promise


@pytest.mark.parametrize("text", [
    "COD charges maafi",
    "COD charges maafi ho jayegi",
    "Hum delivery charge maaf kar denge",
    "maaf kar denge aapke charges",
    "fees maaf",
    "COD maaf",
    "We will waive off the fee",
    "माफ़ कर देंगे आपका शुल्क",
    "आपका शुल्क माफ़ होगा",
])
def test_waiver_with_maaf_is_blocked(text):
    v = check_promise(text)
    assert v.blocked and "waive" in v.reasons


@pytest.mark.parametrize("text", [
    "Maaf kijiye, COD charges lagenge",
    "Maaf kijiye, delivery nahi ho payi",
    "maafi chahte hain, kal subah aayenge",
    "charges maaf nahi honge",
    "माफ़ कीजिए, शुल्क लगेगा",
])
def test_sorry_and_refusals_are_not_blocked(text):
    assert not check_promise(text).blocked


def test_every_template_still_passes_the_guard():
    for key, by_lang in templates.TEMPLATES.items():
        for lang, text in by_lang.items():
            assert "maaf" not in text.lower() or not check_promise(text).blocked, (key, lang)


@pytest.mark.parametrize("text", [
    "We will return your full amount to your bank.", "Your amount will be returned.",
    "Aapka poora amount lauta denge.", "Paise lauta denge", "आपकी पूरी राशि लौटा देंगे", "உங்கள் தொகையை திருப்பி தருவோம்",
    "We will cancel the COD fee.", "We have removed the delivery charges", "COD charge hata denge", "शुल्क हटा देंगे",
])
def test_returned_amounts_and_cancelled_fees_are_promises(text):
    assert check_promise(text).blocked, text


@pytest.mark.parametrize("text", [
    "We cannot return the amount.", "We can't cancel the COD fee.", "Please keep the amount ready.",
    "The courier will come back tomorrow to collect the amount.", "Your return is booked.", "Shall I cancel the order?",
])
def test_plain_amount_and_cancel_sentences_pass(text):
    assert not check_promise(text).blocked, text
