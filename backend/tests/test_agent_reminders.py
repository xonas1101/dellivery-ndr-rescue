"""C-07: no reply -> one reminder, then a no_reply handoff (`orchestrator.tick`).

Fake clock: every call gets an explicit aware `now`; timestamps are reloaded from the DB (aware,
CONTRACTS C3.1) and compared directly. The test DB is shared by the whole suite, so `tick` also
sees other tests' conversations: every assertion is about this test's own conversation, never the
global count alone. The outbox is the recording double: a reminder must never call it.
"""
import json
import threading
from datetime import date, timedelta

import pytest
from sqlmodel import select

from app.agent import orchestrator as orch
from app.agent import slots, templates
from app.agent.orchestrator import tick
from app.db import session_scope
from app.locks import conversation_lock
from app.models import Conversation, Message, OptOut
from app.safety.guard import check_promise
from tests.test_agent_orchestrator import (  # noqa: F401  (fake is a fixture)
    NOW, conv_of, events, fake, ist, make_shipment, say, set_paused, start,
)

AFTER = timedelta(minutes=30)  # Settings.reminder_after_min default
T1 = NOW + AFTER + timedelta(minutes=1)          # Tue 22 Dec 10:31 IST
T2 = T1 + AFTER + timedelta(minutes=1)           # 11:02 IST
WINDOW = (date(2026, 12, 22), date(2026, 12, 25))  # Tue 22 .. Fri 25 Dec at 10:31 IST
YES = {"en": "Yes, correct", "hi": "हाँ, सही है", "hinglish": "Haan sahi hai", "ta": "ஆம், சரி"}
SLOT_TEXT = {"en": "Tomorrow morning", "hi": "कल सुबह", "hinglish": "kal subah", "ta": "நாளை காலை"}


def run_tick(now):
    with session_scope() as s:
        return tick(s, now=now)


def agent_texts(cid):
    with session_scope() as s:
        rows = s.exec(select(Message).where(Message.conversation_id == cid, Message.role == "agent")
                      .order_by(Message.id)).all()
    return [m.text for m in rows]


def reminder(lang, now=T1, brand="Plum"):
    first, last = orch._first_last_dates(now)
    return templates.render("reminder", lang, brand=brand, first_date=first, last_date=last)


def conv(lang="en", channel="web", reason="CUSTOMER_NOT_REACHABLE", now=NOW):
    sid = make_shipment(lang=lang, reason=reason)
    cid, greeting = start(sid, now=now, channel=channel)
    assert greeting
    return sid, cid


def ctx_of(cid):
    return json.loads(conv_of(cid).context_json)


# ================================================================ AC1: one reminder, then handoff

@pytest.mark.parametrize("lang", ["en", "hi", "hinglish", "ta"])
@pytest.mark.parametrize("channel", ["web", "eval"])
def test_ac1_one_reminder_then_no_reply_handoff_then_silence(fake, lang, channel):
    _, cid = conv(lang, channel)
    greeting = agent_texts(cid)
    run_tick(NOW + AFTER - timedelta(minutes=1))
    assert agent_texts(cid) == greeting  # not yet due

    assert run_tick(T1) >= 1
    texts = agent_texts(cid)
    assert texts == greeting + [reminder(lang)]
    c = conv_of(cid)
    assert c.reminder_sent_at == T1 and c.reminder_sent_at.tzinfo is not None  # reloaded aware
    assert c.last_agent_at == T1
    assert c.state == "OPENED" and c.outcome is None
    (_, detail), = events(cid, "reminder")
    assert set(detail) == {"message_id"}

    run_tick(T1 + AFTER - timedelta(minutes=1))
    assert agent_texts(cid) == texts  # the second interval has not passed

    assert run_tick(T2) >= 1
    c = conv_of(cid)
    assert c.state == "HANDOFF" and c.outcome == "no_reply"
    (_, hand), = events(cid, "handoff")
    assert {k: v for k, v in hand.items() if k != "message_id"} == {"reason": "no_reply", "soft": True}
    assert agent_texts(cid) == texts + [templates.render("handoff", lang)]
    # C-07 follow-up: the event names the handoff note it sent (the console marks it delivered: false on eval).
    with session_scope() as s:
        note = s.get(Message, hand["message_id"])
        assert note is not None and note.conversation_id == cid and note.role == "agent"
        assert note.text == templates.render("handoff", lang)

    for later in (T2 + AFTER * 2, T2 + timedelta(days=1)):
        run_tick(later)
    assert len(agent_texts(cid)) == len(texts) + 1  # no further messages
    assert len(events(cid, "reminder")) == 1
    assert fake.calls == []  # a reminder or a no_reply handoff never writes


@pytest.mark.parametrize("lang", ["en", "hi", "hinglish", "ta"])
def test_reminder_names_explicit_dates_and_passes_the_guard(lang):
    text = reminder(lang)
    for d in WINDOW:
        assert slots.format_date(d, lang) in text
    assert not check_promise(text).blocked
    assert "?" not in text  # no question a bare "yes" could answer
    assert "reminder" not in templates.YES_NO_KEYS


def test_unknown_language_gets_the_en_hi_reminder(fake):
    sid = make_shipment(lang=None)
    cid, _ = start(sid, channel="web")
    run_tick(T1)
    assert agent_texts(cid)[-1] == reminder(None)


# ================================================================ AC2: idempotent

def test_ac2_tick_twice_in_one_window_sends_one_reminder(fake):
    _, cid = conv()
    run_tick(T1)
    run_tick(T1)
    run_tick(T1 + timedelta(minutes=5))
    assert agent_texts(cid).count(reminder("en")) == 1
    assert len(events(cid, "reminder")) == 1
    assert conv_of(cid).reminder_sent_at == T1


def test_tick_skips_a_busy_conversation_and_reminds_it_next_pass(fake):
    _, cid = conv()
    before = agent_texts(cid)
    with conversation_lock(cid):  # a running turn holds it; tick must not wait (timeout 0)
        done = threading.Event()
        t = threading.Thread(target=lambda: (run_tick(T1), done.set()))
        t.start()
        t.join(10)
        assert done.is_set(), "tick waited for a busy conversation"
    assert agent_texts(cid) == before and conv_of(cid).reminder_sent_at is None
    run_tick(T1)
    assert agent_texts(cid) == before + [reminder("en")]


def test_one_failing_conversation_does_not_stop_the_pass(fake, monkeypatch):
    _, bad = conv()
    _, good = conv()
    real = orch._waiting_for_customer

    def boom(session, c):
        if c.id == bad:
            raise RuntimeError("broken row")
        return real(session, c)

    monkeypatch.setattr(orch, "_waiting_for_customer", boom)
    run_tick(T1)
    assert agent_texts(good)[-1] == reminder("en")
    assert conv_of(bad).reminder_sent_at is None and agent_texts(bad)[-1] != reminder("en")


# ================================================================ AC3: a reply resumes normally

@pytest.mark.parametrize("lang", ["en", "hi", "hinglish", "ta"])
def test_ac3_reply_after_reminder_resumes_and_next_silence_hands_off_without_second_reminder(fake, lang):
    _, cid = conv(lang)
    run_tick(T1)
    r = say(cid, SLOT_TEXT[lang], now=T1 + timedelta(minutes=5))
    wed = date(2026, 12, 23)
    assert r == [templates.render("confirm_reattempt", lang, date=wed, slot="morning")]
    assert conv_of(cid).state == "AWAITING_CONFIRMATION"
    assert say(cid, YES[lang], now=T1 + timedelta(minutes=6))
    assert conv_of(cid).state == "RESOLVED" and [c["action"] for c in fake.calls] == ["reattempt"]
    run_tick(T1 + timedelta(hours=3))
    assert conv_of(cid).state == "RESOLVED"  # resolved: never reminded


def test_answered_reminder_then_silence_goes_to_ops_without_a_second_reminder(fake):
    _, cid = conv()
    run_tick(T1)
    say(cid, "Hello", now=T1 + timedelta(minutes=2))
    n = len(agent_texts(cid))
    run_tick(T1 + timedelta(minutes=20))
    assert len(agent_texts(cid)) == n  # silence not long enough yet
    run_tick(T1 + timedelta(minutes=2) + AFTER + timedelta(minutes=1))
    c = conv_of(cid)
    assert c.state == "HANDOFF" and c.outcome == "no_reply"
    assert agent_texts(cid)[n:] == [templates.render("handoff", "en")]
    assert agent_texts(cid).count(reminder("en")) == 1


# ================================================================ AC4: never reminded

def _opted_out():
    sid, cid = conv()
    with session_scope() as s:
        s.add(OptOut(tenant=_tenant(sid), awb=s.get(Conversation, cid).awb))
    return cid


def _tenant(sid):
    from app.models import Shipment
    with session_scope() as s:
        return s.get(Shipment, sid).tenant


def _paused():
    _, cid = conv()
    set_paused(cid)
    return cid


def _taken_over():
    _, cid = conv()
    with session_scope() as s:
        c = s.get(Conversation, cid)
        c.taken_over_by = "ops-1"
        s.add(c)
    return cid


def _stopped():
    _, cid = conv()
    say(cid, "STOP")
    return cid


def _abuse_closed():
    _, cid = conv()
    say(cid, "you idiot, stupid company")
    return cid


def _resolved():
    _, cid = conv()
    say(cid, "Tomorrow morning")
    say(cid, "Yes, correct")
    return cid


def _handoff():
    _, cid = conv()
    for _ in range(3):
        say(cid, "qwrtpz")
    return cid


@pytest.mark.parametrize("make", [_opted_out, _paused, _taken_over, _stopped, _abuse_closed, _resolved, _handoff])
def test_ac4_never_reminded(fake, make):
    cid = make()
    c = conv_of(cid)
    before = agent_texts(cid)
    run_tick(T1)
    run_tick(T2)
    run_tick(T2 + timedelta(days=1))
    after = conv_of(cid)
    assert agent_texts(cid) == before
    assert after.reminder_sent_at is None and after.state == c.state and after.outcome == c.outcome
    assert events(cid, "reminder") == []


def test_customer_message_left_unanswered_is_not_reminded(fake):
    """Paused, the customer wrote, then the agent was un-paused: the last message is theirs."""
    _, cid = conv()
    set_paused(cid)
    say(cid, "hello?", now=NOW + timedelta(minutes=1))
    set_paused(cid, False)
    before = agent_texts(cid)
    run_tick(T2)
    assert agent_texts(cid) == before and conv_of(cid).reminder_sent_at is None


def test_only_the_newest_open_conversation_of_a_shipment_is_reminded(fake):
    sid = make_shipment(lang="en")
    old, _ = start(sid, channel="web")
    new, _ = start(sid, channel="web")
    run_tick(T1)
    assert reminder("en") not in agent_texts(old)
    assert agent_texts(new)[-1] == reminder("en")


def test_opt_out_after_reminder_blocks_the_handoff_note(fake):
    sid, cid = conv()
    run_tick(T1)
    n = len(agent_texts(cid))
    with session_scope() as s:
        s.add(OptOut(tenant=_tenant(sid), awb=conv_of(cid).awb))
    run_tick(T2)
    assert len(agent_texts(cid)) == n


# ================================================================ quiet hours

def test_no_reminder_between_21_and_09_ist_it_waits_for_the_morning(fake):
    evening = ist(2026, 12, 22, 20, 45)
    _, cid = conv(now=evening)
    before = agent_texts(cid)
    for t in (ist(2026, 12, 22, 21, 16), ist(2026, 12, 22, 23, 30), ist(2026, 12, 23, 8, 59)):
        run_tick(t)
        assert agent_texts(cid) == before, t
    morning = ist(2026, 12, 23, 9, 0)
    run_tick(morning)
    assert agent_texts(cid) == before + [reminder("en", now=morning)]
    assert conv_of(cid).reminder_sent_at == morning


def test_due_handoff_in_quiet_hours_happens_without_a_message(fake):
    _, cid = conv(now=ist(2026, 12, 22, 20, 0))
    run_tick(ist(2026, 12, 22, 20, 31))
    n = len(agent_texts(cid))
    run_tick(ist(2026, 12, 22, 21, 5))
    c = conv_of(cid)
    assert c.state == "HANDOFF" and c.outcome == "no_reply"
    assert len(agent_texts(cid)) == n  # ops know; the customer gets nothing at night
    (_, hand), = events(cid, "handoff")
    assert hand["message_id"] is None  # no note was sent, so none can be marked delivered


# ================================================================ confirm-back and the reminder

def test_web_reminder_drops_the_open_confirm_back_a_later_yes_never_writes(fake):
    _, cid = conv()
    say(cid, "Tomorrow morning")
    assert conv_of(cid).state == "AWAITING_CONFIRMATION"
    run_tick(T1)
    c = conv_of(cid)
    assert c.state == "COLLECTING" and "pending" not in ctx_of(cid)
    assert ctx_of(cid)["partial"] == {"date": "2026-12-23", "slot": "morning"}
    assert events(cid, "reminder")[0][1]["pending_dropped"] is True
    r = say(cid, "Yes, correct", now=T1 + timedelta(minutes=3))
    assert fake.calls == []
    assert r and conv_of(cid).state != "RESOLVED"
    # The kept values fill in: "morning" alone proposes Wed 23 Dec again, behind a new confirm-back.
    r = say(cid, "Wednesday morning", now=T1 + timedelta(minutes=4))
    assert r == [templates.render("confirm_reattempt", "en", date=date(2026, 12, 23), slot="morning")]
    say(cid, "Yes, correct", now=T1 + timedelta(minutes=5))
    assert [c["action"] for c in fake.calls] == ["reattempt"]


def test_eval_reminder_keeps_the_confirm_back_the_hook_yes_still_confirms(fake):
    """C4.7: a tick message never reaches the organisers, so their next "yes" answers the
    confirm-back they saw; the slot is re-checked at confirm time as always."""
    _, cid = conv(channel="eval")
    say(cid, "Tomorrow morning")
    run_tick(T1)
    assert conv_of(cid).state == "AWAITING_CONFIRMATION" and ctx_of(cid)["pending"]["action"] == "reattempt"
    r = say(cid, "Yes, correct", now=T1 + timedelta(minutes=2))
    assert [c["payload"] for c in fake.calls] == [{"date": "2026-12-23", "slot": "morning"}]
    assert r == [templates.render("success_reattempt", "en", date=date(2026, 12, 23), slot="morning")]


# ================================================================ soft no_reply handoff

def test_eval_message_after_no_reply_handoff_resumes_where_it_stopped(fake):
    _, cid = conv(channel="eval")
    say(cid, "Tomorrow morning")
    run_tick(T1)
    run_tick(T2)
    assert conv_of(cid).state == "HANDOFF"
    r = say(cid, "Yes, correct", now=T2 + timedelta(minutes=10))
    assert [c["action"] for c in fake.calls] == ["reattempt"]
    assert r == [templates.render("success_reattempt", "en", date=date(2026, 12, 23), slot="morning")]
    assert conv_of(cid).outcome == "reattempt"
    assert ("handoff_resumed", {"reason": "no_reply"}) in events(cid)


def test_web_message_after_no_reply_handoff_is_handled_normally(fake):
    _, cid = conv()
    run_tick(T1)
    run_tick(T2)
    r = say(cid, "Thursday evening", now=T2 + timedelta(minutes=10))
    assert r == [templates.render("confirm_reattempt", "en", date=date(2026, 12, 24), slot="evening")]
    c = conv_of(cid)
    assert c.state == "AWAITING_CONFIRMATION" and c.outcome is None
    assert fake.calls == []


def test_taken_over_no_reply_handoff_does_not_resume(fake):
    _, cid = conv()
    run_tick(T1)
    run_tick(T2)
    with session_scope() as s:
        c = s.get(Conversation, cid)
        c.taken_over_by = "ops-1"
        s.add(c)
    assert say(cid, "Thursday evening", now=T2 + timedelta(minutes=10)) == [templates.render("handoff", "en")]
    assert conv_of(cid).state == "HANDOFF" and fake.calls == []


def test_hand_back_clears_the_no_reply_resume(fake):
    _, cid = conv(channel="eval")
    say(cid, "Tomorrow morning")
    run_tick(T1)
    run_tick(T2)
    with session_scope() as s:
        orch.on_hand_back(s, s.get(Conversation, cid), now=T2)
    assert "no_reply_handoff" not in ctx_of(cid)
    say(cid, "Yes, correct", now=T2 + timedelta(minutes=10))
    assert fake.calls == []  # a "yes" never confirms a question asked before the takeover


# ================================================================ promise guard

def test_promise_guard_applies_to_the_reminder(fake, monkeypatch):
    bad = dict(templates.TEMPLATES["reminder"])
    bad["en"] = "Reminder: reply now and get free delivery and a 50% refund between {first_date} and {last_date}."
    monkeypatch.setitem(templates.TEMPLATES, "reminder", bad)
    _, cid = conv()
    run_tick(T1)
    texts = agent_texts(cid)
    assert texts[-1] == templates.render("handoff", "en")
    assert not any("free delivery" in t for t in texts)
    assert events(cid, "guard_blocked")
    assert conv_of(cid).state == "HANDOFF"
