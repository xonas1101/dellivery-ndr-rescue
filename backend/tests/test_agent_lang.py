"""C-01: language detection (en, hi, hinglish, ta) against the gold data and with context."""
import json
from pathlib import Path

import pytest

from app.agent.lang import (
    LANGUAGES,
    UNDETERMINED,
    detect_language,
    is_script_neutral,
    normalize_language,
)

GOLD = Path(__file__).resolve().parents[2] / "data" / "sample_conversations.jsonl"


def _gold():
    with GOLD.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def test_gold_first_turn_language_accuracy():
    scored, excluded, misses = 0, 0, []
    for conv in _gold():
        if not conv["customer_turns"]:
            continue
        first = conv["customer_turns"][0]
        if is_script_neutral(first):
            excluded += 1
            continue
        scored += 1
        got = detect_language(first)
        if got != conv["language"]:
            misses.append((conv["conversation_id"], conv["language"], got, ascii(first)))
    accuracy = 1 - len(misses) / scored
    # ASCII-only output: stdout is cp1252 on the dev machine.
    print(f"\nlanguage: scored={scored} excluded_script_neutral={excluded} "
          f"misses={len(misses)} accuracy={accuracy:.1%}")
    for miss in misses:
        print("  MISS", *miss)
    assert accuracy >= 0.97, misses


@pytest.mark.parametrize("text", ["STOP", "stop", "Stop.", "ok", "OK!", "yes", "Yes", "400021",
                                  "560038 ", "  ", "👍", "no"])
def test_script_neutral_turns(text):
    assert is_script_neutral(text)


@pytest.mark.parametrize("text", ["Yes, correct", "Haan sahi hai", "हाँ", "ஆம்", "stop bhejna band karo",
                                  "Flat 302, Shanti Apartments"])
def test_not_script_neutral(text):
    assert not is_script_neutral(text)


@pytest.mark.parametrize("context", ["en", "hi", "hinglish", "ta"])
@pytest.mark.parametrize("text", ["STOP", "stop", "ok", "yes", "400021",
                                  "Sorry, 400021"])  # "sorry" is code-mixed everywhere: no signal
def test_script_neutral_keeps_context_language(text, context):
    assert detect_language(text, context=context) == context


@pytest.mark.parametrize("text", ["STOP", "stop", "ok", "yes", "400021", "", "👍"])
@pytest.mark.parametrize("context", [None, "", "fr"])  # absent or unknown context
def test_script_neutral_without_context_is_undetermined(text, context):
    assert detect_language(text, context=context) == UNDETERMINED
    assert UNDETERMINED not in LANGUAGES


def test_gold_script_neutral_first_turns_keep_gold_language_as_context():
    # The 14 excluded gold first turns: undetermined alone, the gold language when given as context.
    neutral = [c for c in _gold() if c["customer_turns"] and is_script_neutral(c["customer_turns"][0])]
    assert neutral
    for conv in neutral:
        assert detect_language(conv["customer_turns"][0]) == UNDETERMINED
        assert detect_language(conv["customer_turns"][0], context=conv["language"]) == conv["language"]


@pytest.mark.parametrize("text,expected", [
    ("परसों सुबह भेज दीजिए", "hi"),
    ("पता गलत है। Plot 9, Lane 4, Shivaji Colony, SBI ATM के पास, पिनकोड 400021", "hi"),
    ("நாளை மாலை வாருங்கள்", "ta"),
    ("முகவரி தவறு. B-17, Green Park Extension, Hanuman temple அருகில், பின்கோடு 600020", "ta"),
    ("kal shaam ko aa jao", "hinglish"),
    ("Mujhe tomorrow evening delivery chahiye please", "hinglish"),
    ("Please deliver it to the main gate tomorrow", "en"),
    ("Can you come on Friday?", "en"),
])
def test_detect_examples(text, expected):
    assert detect_language(text) == expected


def test_script_beats_context():
    # A Devanagari or Tamil message always sets the language, whatever the context.
    assert detect_language("हाँ, सही है", context="ta") == "hi"
    assert detect_language("ஆம், சரி", context="hi") == "ta"


def test_roman_text_without_signal_keeps_context():
    assert detect_language("Flat 302, Shanti Apartments, 560038", context="hi") == "hi"
    assert detect_language("Flat 302, Shanti Apartments, 560038") == UNDETERMINED


@pytest.mark.parametrize("value,expected", [
    (None, None), ("", None), ("hi", "hi"), ("HI", "hi"), (" ta ", "ta"),
    ("hinglish", "hinglish"), ("en", "en"), ("fr", None), (3, None),
])
def test_normalize_language(value, expected):
    assert normalize_language(value) == expected


def test_language_codes():
    assert set(LANGUAGES) == {"en", "hi", "hinglish", "ta"}
