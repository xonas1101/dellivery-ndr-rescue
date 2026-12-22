"""C-09 (R-00c F7): phones, pincodes and numbers typed in Devanagari / Tamil digits are masked in
LLM prompts and logs exactly like ASCII ones (`[6-9]`-style patterns used to miss them; a phone
spaced in pairs escaped masking entirely)."""
import logging

import pytest

from app.safety.pii import PiiLogFilter, is_llm_safe, mask_log_text, mask_pii


@pytest.mark.parametrize("text", [
    "मेरा नंबर ९८७६५४३२१० है",
    "call ९८७६५ ४३२१०",
    "९८ ७६ ५४ ३२ १०",
    "+९१ ९८७६५४३२१०",
    "என் எண் ௯௮௭௬௫௪௩௨௧௦",
])
def test_unicode_digits_phone_is_masked_as_a_phone(text):
    res = mask_pii(text)
    assert "[PHONE_1]" in res.text
    assert not any(ch.isdigit() for ch in res.text.replace("[PHONE_1]", "")), res.text
    assert res.restore("[PHONE_1]").replace(" ", "").endswith("9876543210")


def test_unicode_digits_known_phone_and_pincode_are_masked():
    known = {"phone": "9876543210", "pincode": "411001", "name": "Asha Test"}
    res = mask_pii("Asha here, ९८७६५४३२१० and pin ४११००१", known)
    assert "९" not in res.text and "४" not in res.text
    assert "[PHONE_1]" in res.text and "[PIN_1]" in res.text and "[NAME_1]" in res.text


@pytest.mark.parametrize("text", ["pincode ५६००३४", "pin ५६० ०३४", "பின்கோடு ௬௦௦௦௪௦"])
def test_unicode_digits_pincode_is_masked_and_never_llm_safe(text):
    res = mask_pii(text)
    assert "[PIN_1]" in res.text and not any(ch.isdigit() for ch in res.text.replace("[PIN_1]", ""))
    assert not is_llm_safe(text)


def test_unicode_digits_masked_in_log_text():
    assert mask_log_text("customer ९८७६५४३२१० wrote") == "customer [PHONE] wrote"
    assert mask_log_text("९८ ७६ ५४ ३२ १०") == "[PHONE]"
    assert mask_log_text("pin ५६००३४") == "pin [NUM]"


def test_unicode_digits_masked_by_the_log_filter():
    record = logging.LogRecord("agent", logging.INFO, __file__, 1, "msg %s", ("फ़ोन ९८७६५४३२१०",), None)
    PiiLogFilter().filter(record)
    assert "९" not in record.getMessage() and "[PHONE]" in record.getMessage()


def test_ascii_text_is_unchanged_by_the_digit_rule():
    assert mask_pii("call 98765 43210").text == "call [PHONE_1]"
    assert mask_log_text("AWB DLVSAMPLE100000 ok") == "AWB DLVSAMPLE100000 ok"
