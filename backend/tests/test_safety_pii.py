"""C-02: PII masking, LLM-safety predicate and the handler-level log filter."""
import io
import json
import logging
import re
from pathlib import Path

import pytest

from app.safety.pii import (
    PiiLogFilter,
    install_log_filter,
    is_llm_safe,
    known_pii_from_ndr,
    mask_log_text,
    mask_pii,
)

DATA = Path(__file__).resolve().parents[2] / "data"
TOKEN_RE = re.compile(r"\[[A-Z]+_\d+\]")


def _ndr_events():
    with open(DATA / "ndr_events.jsonl", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _conversations():
    with open(DATA / "sample_conversations.jsonl", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _outside_tokens(text: str) -> str:
    return TOKEN_RE.sub(" ", text)


# ---------------------------------------------------------------- AC1: known PII


def _phone_forms(p: str) -> list[str]:
    return [
        p,
        f"+91{p}",
        f"+91 {p}",
        f"+91-{p}",
        f"{p[:5]} {p[5:]}",
        f"+91 {p[:5]} {p[5:]}",
        f"{p[:3]}-{p[3:6]}-{p[6:]}",
        f"0{p}",
        f"91{p}",
    ]


def test_mask_all_ndr_events_known_pii():
    events = _ndr_events()
    assert len(events) == 2000
    for ev in events:
        name = ev["customer"]["name"]
        phone = ev["customer"]["phone"]
        line1 = ev["address"]["line1"]
        pin = ev["address"]["pincode"]
        known = known_pii_from_ndr(ev)
        for form in _phone_forms(phone):
            text = f"Hi {name}, call me on {form}. Address {line1}, {ev['address']['city']} {pin}."
            res = mask_pii(text, known)
            out = res.text
            for original in (name, form, line1, pin, phone):
                assert original not in out, (original, out)
            for part in name.split():
                assert part not in out, (part, out)
            digits = re.sub(r"\D", "", _outside_tokens(out))
            assert phone not in digits and pin not in digits, out
            assert res.restore(out) == text


def test_mask_phone_forms_without_known_map():
    for form in ["+91 98765 43210", "+91-9876543210", "98765-43210", "987-654-3210",
                 "09876543210", "+919876543210", "9876543210", "98 7654 3210"]:
        out = mask_pii(f"mera number {form} hai").text
        assert "9876543210" not in re.sub(r"\D", "", _outside_tokens(out)), (form, out)
        assert "[PHONE_1]" in out, (form, out)


def test_mask_email():
    out = mask_pii("mail me at kavya.sharma+orders@gmail.com please").text
    assert "gmail" not in out and "kavya" not in out.lower()
    assert "[EMAIL_1]" in out


def test_same_value_same_token_and_restore():
    res = mask_pii("pin 560038, I said 560038")
    assert res.text == "pin [PIN_1], I said [PIN_1]"
    assert res.tokens == {"[PIN_1]": "560038"}
    assert res.restore("pincode is [PIN_1]") == "pincode is 560038"


def test_name_parts_masked_case_insensitive():
    known = {"name": "Kavya Sharma"}
    out = mask_pii("this is kavya, KAVYA SHARMA's sister. Sharma family.", known).text
    assert "kavya" not in out.lower() and "sharma" not in out.lower(), out


def test_known_line1_segments_masked():
    known = {"line1": "108, Civil Lines"}
    out = mask_pii("I live at 108 civil lines only", known).text
    assert "civil" not in out.lower() and "108" not in out, out


# ---------------------------------------------- AC1: customer-typed addresses (F12)

TYPED_ADDRESSES = [
    ("Flat 302, Shanti Apartments, near Hanuman Mandir, 560038", ["302", "560038"]),
    ("H.No 12-B, Gandhi Road, pincode 400013", ["12-B", "400013"]),
    ("#45, 3rd Main, Indiranagar 560038", ["45", "560038"]),
    ("House 14, 2nd Cross, Kamaraj Nagar, near SBI ATM, pincode 411021", ["14", "411021"]),
    ("B-17, Green Park Extension, landmark Reliance Fresh, pin 110016", ["B-17", "110016"]),
    ("Plot 9, Lane 4, Shivaji Colony, 500032", ["Plot 9", "500032"]),
    ("Door No 7/3, Anna Salai, Chennai 600020", ["7/3", "600020"]),
    ("Address galat hai. Flat 302, Shanti Apartments, Sector 21, pincode 40002", ["302", "40002", "Sector 21"]),
    ("पता गलत है। मकान नंबर 56, गांधी नगर, पिनकोड 800012", ["56", "800012"]),
    ("முகவரி தவறு. வீடு எண் 23, அண்ணா நகர், பின்கோடு 600020", ["23", "600020"]),
    ("pin 560 038, flat no. 1204 A wing", ["560 038", "1204"]),
    ("108, Civil Lines, Mumbai 400013", ["108", "400013"]),
    ("Room 5, Block C, near temple 411 021", ["Room 5", "411 021"]),
]


@pytest.mark.parametrize("text,secrets", TYPED_ADDRESSES)
def test_mask_customer_typed_addresses(text, secrets):
    out = mask_pii(text).text
    rest = _outside_tokens(out)
    for s in secrets:
        assert s not in rest, (s, out)
    assert not re.search(r"\d{2,}", rest), out  # no house number or pincode digits left
    assert is_llm_safe(out) is False


# --------------------------------------------------------------- is_llm_safe (F12)


def test_is_llm_safe_rejects_every_gold_address_first_turn():
    convs = [c for c in _conversations() if c["gold"]["action"] == "address_update"]
    assert len(convs) == 55
    for c in convs:
        first = c["customer_turns"][0]
        assert is_llm_safe(mask_pii(first).text) is False, first
        assert is_llm_safe(first) is False, first


@pytest.mark.parametrize("text", [
    "Sorry, 400021 hai",
    "my number is 98765 43210",
    "near the temple behind the school",
    "Gali number paanch, Shastri Nagar",
    "SBI ATM के पास",
    "கோயில் அருகில்",
    "[HOUSE_1], Shanti Apartments",
    "email me: a@b.co",
])
def test_is_llm_safe_rejects_address_like(text):
    assert is_llm_safe(text) is False


@pytest.mark.parametrize("text", [
    "Main ghar pe nahi tha, parso subah theek hai",
    "Cash nahi tha. Online pay kar sakta hoon kya?",
    "I never ordered this. Cancel it.",
    "Can you recommend a good phone?",
    "माफ़ कीजिए, फ़ोन बंद था। कल शाम को भेज दीजिए।",
    "மன்னிக்கவும், போன் எடுக்கவில்லை. நாளை மதியம் அனுப்புங்கள்.",
    "Hi [NAME_1], call [PHONE_1] tomorrow",
])
def test_is_llm_safe_allows_ordinary_turns(text):
    assert is_llm_safe(text) is True


# ------------------------------------------------------------ AC2: log filter (F11)


@pytest.fixture
def root_stream():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    old_level = root.level
    root.setLevel(logging.INFO)
    try:
        yield stream, handler
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)


def test_log_filter_on_handler_masks_child_logger(root_stream):
    stream, handler = root_stream
    install_log_filter()
    assert any(isinstance(f, PiiLogFilter) for f in handler.filters)
    logging.getLogger("tms").warning("GET /v1/pincodes/560038 -> 500 for 9167021521")
    out = stream.getvalue()
    assert "tms WARNING" in out
    assert "560038" not in out and "9167021521" not in out, out


def test_log_filter_masks_args_and_keeps_ids(root_stream):
    stream, _ = root_stream
    install_log_filter()
    log = logging.getLogger("tms.sub")
    log.warning("pin %s phone %s awb %s", "400013", 9167021521, "DLVSAMPLE100000")
    log.warning("ctx %(pin)s", {"pin": "400013"})
    out = stream.getvalue()
    assert "400013" not in out and "9167021521" not in out, out
    assert "DLVSAMPLE100000" in out  # letter-prefixed ids stay readable for ops


def test_log_filter_preserves_tuple_args_shape():
    # uvicorn's access formatter unpacks record.args; masking must keep it a tuple.
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                            '%s - "%s %s HTTP/%s" %d', ("127.0.0.1:5000", "GET",
                            "/v1/pincodes/560038", "1.1", 200), None)
    assert PiiLogFilter().filter(rec) is True
    assert isinstance(rec.args, tuple) and rec.args[4] == 200
    assert "560038" not in rec.getMessage()


def test_log_filter_masks_exception_text(root_stream):
    stream, _ = root_stream
    install_log_filter()
    try:
        raise RuntimeError("POST /v1/ndr failed for +91 91670 21521")
    except RuntimeError:
        logging.getLogger("tms").exception("write failed")
    out = stream.getvalue()
    assert "21521" not in out and "91670" not in out, out


def test_install_is_idempotent(root_stream):
    _, handler = root_stream
    install_log_filter()
    install_log_filter()
    assert sum(isinstance(f, PiiLogFilter) for f in handler.filters) == 1


def test_phone_hmac_normalises_and_scopes_by_tenant():
    from app.safety.pii import phone_hmac

    base = phone_hmac("tenant-a", "9167021521", "s3cret")
    assert re.fullmatch(r"[0-9a-f]{64}", base)
    for form in ["+91 91670 21521", "+91-9167021521", "091670-21521", "91 9167 021 521",
                 "919167021521"]:
        assert phone_hmac("tenant-a", form, "s3cret") == base, form
    assert phone_hmac("tenant-b", "9167021521", "s3cret") != base
    assert phone_hmac("tenant-a", "9167021521", "other") != base
    assert phone_hmac("tenant-a", "9167021522", "s3cret") != base
    with pytest.raises(ValueError):
        phone_hmac("tenant-a", "9167021521", "")


def test_mask_log_text():
    assert mask_log_text("call 9167021521 pin 400013 x@y.com") == "call [PHONE] pin [NUM] [EMAIL]"
    assert mask_log_text("status 500 after 3 tries") == "status 500 after 3 tries"


# ---------------------------------------------------------------- C-fix4 (R-04 F8): ids stay readable in logs

@pytest.mark.parametrize("ident", [
    "conversation=12345678-1234-4234-8234-987654321098",   # all-digit groups
    "conversation=9f1c2d3e-4b5a-4c6d-8e7f-001122334455",
    "tenant=123456789012", "tenant=98765abcdef0", "tenant=9876543210ab", "tenant: a1b2c3d4e5f6",
])
def test_fix4_log_mask_keeps_uuids_and_tenant_fingerprints(ident):
    line = f"turn {ident} state=COLLECTING"
    assert mask_log_text(line) == line


def test_fix4_log_mask_still_masks_pii_around_ids():
    line = ("tenant=123456789012 conversation=12345678-1234-4234-8234-987654321098 phone 9876543210 "
            "pin 560038 mail a@b.co ref 1234567")
    assert mask_log_text(line) == ("tenant=123456789012 conversation=12345678-1234-4234-8234-987654321098 "
                                   "phone [PHONE] pin [NUM] mail [EMAIL] ref [NUM]")


def test_fix4_log_mask_does_not_exempt_digits_merely_near_the_word_tenant():
    assert mask_log_text("tenant 9876543210") == "tenant [PHONE]"
    assert mask_log_text("not-a-uuid 12345-678") == "not-a-uuid [NUM]-678"


def test_fix4_log_filter_keeps_ids_in_args():
    rec = logging.LogRecord("agent", logging.INFO, __file__, 1, "turn conversation=%s tenant=%s phone=%s",
                            ("12345678-1234-4234-8234-987654321098", "123456789012", "9876543210"), None)
    PiiLogFilter().filter(rec)
    assert rec.getMessage() == "turn conversation=12345678-1234-4234-8234-987654321098 tenant=123456789012 phone=[PHONE]"
