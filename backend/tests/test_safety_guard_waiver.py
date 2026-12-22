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
