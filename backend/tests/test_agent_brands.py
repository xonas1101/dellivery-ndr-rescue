"""C-11: per-brand config (agent/brands.yaml). A brand with prepaid disabled never offers online payment
and hands a request for it to ops; the committed config keeps every brand as it was."""
import json
import re
from datetime import timedelta

import pytest

from app.agent import brands, orchestrator as orch, templates
from app.agent.lang import LANGUAGES
from app.db import session_scope
from app.models import Conversation
from app.safety.guard import check_promise
from tests.test_agent_orchestrator import (  # noqa: F401  (fake is a fixture)
    NOW, conv_of, events, fake, new_conv, say, start,
)

# Any wording that offers paying online, in the four languages.
OFFERS_PREPAID = re.compile(r"online|prepaid|payment link|pay now|ऑनलाइन|पेमेंट|भुगतान|ஆன்லைன்|பேமெண்ட்|பேமென்ட்|கட்டண", re.I)
ASK_ONLINE = {"en": "I want to pay online", "hi": "मैं ऑनलाइन भुगतान करना चाहता हूँ",
              "hinglish": "Main online payment karna chahta hoon", "ta": "நான் ஆன்லைனில் பணம் செலுத்துகிறேன்"}


def config(text, tmp_path):
    path = tmp_path / "brands.yaml"
    path.write_text(text, encoding="utf-8")
    return brands.load(path)


@pytest.fixture
def no_prepaid(monkeypatch, tmp_path):
    """The test shipments' brand (Plum) without prepaid."""
    monkeypatch.setattr(brands, "CONFIG", config("brands:\n  plum:\n    prepaid_enabled: false\n", tmp_path))


# ---------------------------------------------------------------- the config file

def test_the_committed_config_leaves_every_brand_on_todays_behaviour():
    with open(templates.__file__.replace("templates.py", "brands.yaml"), encoding="utf-8") as f:
        assert "prepaid_enabled" in f.read()
    seen = {json.loads(line)["brand"] for line in
            open(orch.__file__.split("backend")[0] + "data/ndr_events.jsonl", encoding="utf-8")}
    assert len(seen) == 10
    for name in [*seen, None, "", "A Brand Nobody Configured"]:
        assert brands.for_brand(name) == brands.BrandConfig(prepaid_enabled=True), name


def test_brand_names_match_ignoring_case_and_spacing(monkeypatch, tmp_path):
    monkeypatch.setattr(brands, "CONFIG", config("brands:\n  Bombay Shaving Co:\n    prepaid_enabled: false\n", tmp_path))
    assert not brands.for_brand("  bombay  SHAVING co ").prepaid_enabled
    assert brands.for_brand("Bombay").prepaid_enabled


def test_default_applies_to_brands_that_do_not_set_the_key(tmp_path):
    cfg = config("default:\n  prepaid_enabled: false\nbrands:\n  Plum:\n    prepaid_enabled: true\n  Snitch: {}\n", tmp_path)
    assert cfg.get("Plum").prepaid_enabled
    assert not cfg.get("Snitch").prepaid_enabled and not cfg.get("boAt").prepaid_enabled


@pytest.mark.parametrize("text", [
    "brands:\n  Plum:\n    prepaid_enable: false\n",       # a typo must not silently keep prepaid on
    "brands:\n  Plum:\n    prepaid_enabled: 'false'\n",    # a string is truthy
    "brands:\n  Plum: false\n",
    "brands:\n  - Plum\n",
    "defaults:\n  prepaid_enabled: false\n",
    "default:\n  prepaid_enabled:\n",
    "- 1\n",
    "brands:\n  Plum: {}\n  PLUM: {}\n",                   # which one would win?
    "brands: [\n",
])
def test_a_malformed_config_is_an_error_not_a_silent_default(text, tmp_path):
    with pytest.raises(ValueError):
        config(text, tmp_path)


def test_an_empty_file_is_the_default(tmp_path):
    assert config("", tmp_path).get("Plum") == brands.BrandConfig()


# ---------------------------------------------------------------- never offers prepaid

PREPAID_FLOW = {"confirm_prepaid", "confirm_prepaid_no_amount", "declined_prepaid", "success_prepaid",
                "success_prepaid_mode", "confirm_retry_prepaid"}


def test_every_template_that_offers_prepaid_has_a_replacement_that_does_not():
    offering = {k for k, by_lang in templates.TEMPLATES.items()
                if any(OFFERS_PREPAID.search(t) for t in by_lang.values())}
    assert offering - PREPAID_FLOW == set(templates.NO_PREPAID)
    for key, other in templates.NO_PREPAID.items():
        for lang in LANGUAGES:
            text = templates.TEMPLATES[other][lang]
            assert not OFFERS_PREPAID.search(text) and not check_promise(text).blocked, (other, lang)
        assert templates.template_fields(templates.TEMPLATES[other]["en"]) <= (
            templates.template_fields(templates.TEMPLATES[key]["en"])), (key, other)


@pytest.mark.parametrize("lang", LANGUAGES)
def test_greeting_opener_and_clarify_do_not_mention_online_payment(fake, no_prepaid, lang):
    _, cid, greeting = new_conv(lang, "COD_NOT_READY")
    assert greeting == [templates.render("greeting_other", lang, brand="Plum")]
    who = say(cid, {"en": "Hi, who is this?", "hi": "नमस्ते, कौन बोल रहा है?", "hinglish": "Kaun bol raha hai?",
                    "ta": "வணக்கம், யார் இது?"}[lang])
    unclear = say(cid, "asdf qwerty zxcv")
    said = greeting + who + unclear
    assert len(said) == 3 and not any(OFFERS_PREPAID.search(t) for t in said), said
    assert fake.calls == []


def test_reminder_does_not_mention_online_payment(fake, no_prepaid):
    _, cid, _ = new_conv("en", "COD_NOT_READY")
    with session_scope() as s:
        assert orch.remind_now(s, s.get(Conversation, cid), NOW + timedelta(hours=1), ignore_quiet_hours=True)
    with session_scope() as s:
        from app.models import Message
        from sqlmodel import select
        texts = [m.text for m in s.exec(select(Message).where(Message.conversation_id == cid)).all()]
    assert len(texts) == 2 and not any(OFFERS_PREPAID.search(t) for t in texts)


# ---------------------------------------------------------------- hands off instead

@pytest.mark.parametrize("lang", LANGUAGES)
def test_a_prepaid_request_goes_to_ops_and_a_yes_writes_nothing(fake, no_prepaid, lang):
    _, cid, _ = new_conv(lang, "COD_NOT_READY")
    assert say(cid, ASK_ONLINE[lang]) == [templates.render("handoff", lang)]
    c = conv_of(cid)
    assert c.state == "HANDOFF" and c.outcome == "handoff"
    assert [d["reason"] for _, d in events(cid, "handoff")] == ["prepaid_disabled"]
    assert events(cid, "confirm_back") == []
    say(cid, "Yes, correct")
    assert fake.calls == [] and conv_of(cid).state == "HANDOFF"


CASH_THEN = {"en": "Ok then cash is fine, deliver tomorrow morning", "hi": "ठीक है, नकद दे दूँगा, कल सुबह डिलीवर कर दीजिए",
             "hinglish": "Theek hai cash de dunga, kal subah bhej do", "ta": "சரி, பணமாக தருகிறேன், நாளை காலை டெலிவரி செய்யுங்கள்"}


@pytest.mark.parametrize("lang", LANGUAGES)
def test_the_handoff_is_soft_a_delivery_day_goes_on_behind_a_confirm_back(fake, no_prepaid, lang):
    _, cid, _ = new_conv(lang, "COD_NOT_READY")
    say(cid, ASK_ONLINE[lang])
    assert events(cid, "handoff")[0][1]["soft"] is True
    say(cid, CASH_THEN[lang])
    assert conv_of(cid).state == "AWAITING_CONFIRMATION" and fake.calls == []
    assert [d for _, d in events(cid, "handoff_resumed")] == [{"reason": "prepaid_disabled"}]
    say(cid, "Yes, correct")
    assert [(c["action"], c["payload"]) for c in fake.calls] == [("reattempt", {"date": "2026-12-23", "slot": "morning"})]
    assert conv_of(cid).outcome == "reattempt"


@pytest.mark.parametrize("lang", LANGUAGES)
def test_asking_for_online_payment_again_stays_with_ops_and_writes_nothing(fake, no_prepaid, lang):
    _, cid, _ = new_conv(lang, "COD_NOT_READY")
    for _ in range(3):
        assert say(cid, ASK_ONLINE[lang]) == [templates.render("handoff", lang)]
        say(cid, "Yes, correct")
        assert conv_of(cid).state == "HANDOFF"
    assert len(events(cid, "handoff")) == 1 and events(cid, "handoff_resumed") == [] and fake.calls == []
    say(cid, CASH_THEN[lang])  # still resumable afterwards
    assert conv_of(cid).state == "AWAITING_CONFIRMATION"


def test_the_handoff_is_hard_when_an_op_exists(fake, no_prepaid):
    _, cid, _ = new_conv("en", "COD_NOT_READY")
    say(cid, "Tomorrow morning")
    fake.status, fake.landed = "unconfirmed", "no"
    say(cid, "Yes, correct")  # nothing reached the TMS: the retry offer is open and an op row exists
    say(cid, "I want to pay online")
    assert events(cid, "handoff")[-1][1] == {"reason": "prepaid_disabled", "soft": False}
    assert say(cid, CASH_THEN["en"]) == [templates.render("handoff", "en")]
    assert conv_of(cid).state == "HANDOFF" and len(fake.calls) == 1


def test_it_does_not_resume_once_an_ops_user_has_taken_over(fake, no_prepaid):
    _, cid, _ = new_conv("en", "COD_NOT_READY")
    say(cid, ASK_ONLINE["en"])
    with session_scope() as s:
        c = s.get(Conversation, cid)
        c.taken_over_by = "ops"
        s.add(c)
    say(cid, CASH_THEN["en"])
    assert conv_of(cid).state == "HANDOFF" and fake.calls == []


def test_a_prepaid_request_drops_an_open_reattempt_confirm_back(fake, no_prepaid):
    _, cid, _ = new_conv("en", "COD_NOT_READY")
    say(cid, "Tomorrow morning")
    assert conv_of(cid).state == "AWAITING_CONFIRMATION"
    assert say(cid, "Actually I want to pay online") == [templates.render("handoff", "en")]
    assert "pending" not in json.loads(conv_of(cid).context_json)
    say(cid, "yes")
    assert fake.calls == []


@pytest.mark.parametrize("answer", ["Yes, correct", "Is that the full amount?"])
def test_a_confirm_back_left_open_when_the_brand_is_switched_off(fake, monkeypatch, tmp_path, answer):
    """Prepaid is disabled by a deploy while "Correct?" is open: the yes writes nothing, a question is not re-offered."""
    _, cid, _ = new_conv("en", "COD_NOT_READY")
    say(cid, "I want to pay online")
    assert conv_of(cid).state == "AWAITING_CONFIRMATION"
    monkeypatch.setattr(brands, "CONFIG", config("default:\n  prepaid_enabled: false\n", tmp_path))
    assert say(cid, answer) == [templates.render("handoff", "en")]
    assert fake.calls == [] and conv_of(cid).state == "HANDOFF"


def test_other_outcomes_still_work_for_that_brand(fake, no_prepaid):
    _, cid, _ = new_conv("en", "COD_NOT_READY")
    say(cid, "Tomorrow morning")
    say(cid, "Yes, correct")
    assert [c["action"] for c in fake.calls] == ["reattempt"]


def test_other_brands_keep_prepaid(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(brands, "CONFIG", config("brands:\n  Snitch:\n    prepaid_enabled: false\n", tmp_path))
    _, cid, greeting = new_conv("en", "COD_NOT_READY")  # Plum
    assert greeting == [templates.render("greeting_cod_not_ready", "en", brand="Plum")]
    say(cid, "I want to pay online")
    say(cid, "Yes, correct")
    assert [c["action"] for c in fake.calls] == ["prepaid"]


def test_gold_prepaid_conversations_write_nothing_when_every_brand_has_it_off(monkeypatch, tmp_path):
    """All 31 gold prepaid conversations through the real outbox and the mock TMS with chaos."""
    from eval import replay

    monkeypatch.setattr(brands, "CONFIG", config("default:\n  prepaid_enabled: false\n", tmp_path))
    rep = replay.run(replay.load_cases(actions=["prepaid"]), chaos=True, seed=1)
    assert len(rep.results) == 31 and not any(r.wrote or r.error for r in rep.results)
    for r in rep.results:
        said = r.transcript[0] + [t for _, replies in r.transcript[1:] for t in replies]
        assert not any(OFFERS_PREPAID.search(t) for t in said), (r.case_id, said)
        with session_scope() as s:
            assert s.get(Conversation, r.conversation_id).state == "HANDOFF", r.case_id
