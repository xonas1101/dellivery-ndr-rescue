"""C-09 / R-00c N3: `orchestrator.remind_now`, the B-11 demo "Non-responder follow-up".

It runs tick's reminder path for one conversation: the `reminder` template, the `reminder` event,
`reminder_sent_at`, and on web the dropped confirm-back (`pending_dropped`). Same eligibility as
tick plus MAX_REMINDERS; no silence interval; `ignore_quiet_hours` only skips 21:00-09:00 IST.
"""
from datetime import date, timedelta

import pytest

from app.agent import orchestrator as orch
from app.agent import templates
from app.db import session_scope
from app.models import Conversation, Message
from tests.test_agent_orchestrator import NOW, conv_of, events, fake, ist, make_shipment, say, start  # noqa: F401
from tests.test_agent_reminders import (
    _abuse_closed, _handoff, _opted_out, _paused, _resolved, _stopped, _taken_over, agent_texts, conv, ctx_of,
    reminder, run_tick,
)

SOON = NOW + timedelta(minutes=2)  # well inside REMINDER_AFTER_MIN: the demo does not wait


def remind(cid, now=SOON, ignore_quiet_hours=False):
    with session_scope() as s:
        return orch.remind_now(s, s.get(Conversation, cid), now, ignore_quiet_hours=ignore_quiet_hours)


@pytest.mark.parametrize("lang", ["en", "hi", "hinglish", "ta"])
@pytest.mark.parametrize("channel", ["web", "eval"])
def test_remind_now_sends_the_tick_reminder_at_once(fake, lang, channel):
    _, cid = conv(lang, channel)
    before = agent_texts(cid)
    assert remind(cid) is True
    assert agent_texts(cid) == before + [reminder(lang, now=SOON)]
    (_, detail), = events(cid, "reminder")
    with session_scope() as s:
        msg = s.get(Message, detail["message_id"])
        assert msg.conversation_id == cid and msg.role == "agent" and msg.text == reminder(lang, now=SOON)
    c = conv_of(cid)
    assert c.reminder_sent_at == SOON and c.last_agent_at == SOON
    assert set(detail) == {"message_id"}
    assert fake.calls == []  # never a write


def test_remind_now_is_idempotent_and_shares_the_marker_with_tick(fake):
    _, cid = conv()
    assert remind(cid) is True
    n = len(agent_texts(cid))
    assert remind(cid) is False  # MAX_REMINDERS reached
    assert remind(cid, now=SOON + timedelta(hours=1)) is False
    assert len(agent_texts(cid)) == n and len(events(cid, "reminder")) == 1
    # tick sees the reminder as sent: its next step is the no_reply handoff, never a second reminder.
    run_tick(SOON + timedelta(minutes=31))
    assert len(events(cid, "reminder")) == 1
    assert conv_of(cid).state == "HANDOFF" and conv_of(cid).outcome == "no_reply"


def test_tick_reminder_blocks_remind_now(fake):
    _, cid = conv()
    run_tick(NOW + timedelta(minutes=31))
    assert len(events(cid, "reminder")) == 1
    assert remind(cid, now=NOW + timedelta(minutes=32)) is False


@pytest.mark.parametrize("make", [_opted_out, _paused, _taken_over, _stopped, _abuse_closed, _resolved, _handoff])
def test_remind_now_not_eligible(fake, make):
    cid = make()
    before, c = agent_texts(cid), conv_of(cid)
    assert remind(cid) is False
    after = conv_of(cid)
    assert agent_texts(cid) == before and after.reminder_sent_at is None
    assert (after.state, after.outcome) == (c.state, c.outcome) and events(cid, "reminder") == []


def test_remind_now_not_when_the_last_message_is_the_customers(fake):
    _, cid = conv()
    from tests.test_agent_orchestrator import set_paused
    set_paused(cid)
    say(cid, "hello?", now=NOW + timedelta(minutes=1))
    set_paused(cid, False)
    assert remind(cid) is False and conv_of(cid).reminder_sent_at is None


def test_remind_now_not_for_a_superseded_conversation(fake):
    sid = make_shipment(lang="en")
    old, _ = start(sid, channel="web")
    new, _ = start(sid, channel="web")
    assert remind(old) is False
    assert remind(new) is True


def test_remind_now_respects_quiet_hours_unless_told_to_ignore_them(fake):
    night = ist(2026, 12, 22, 22, 30)
    _, cid = conv(now=ist(2026, 12, 22, 20, 45))
    before = agent_texts(cid)
    assert remind(cid, now=night) is False
    assert agent_texts(cid) == before and conv_of(cid).reminder_sent_at is None
    assert remind(cid, now=night, ignore_quiet_hours=True) is True
    assert agent_texts(cid) == before + [reminder("en", now=night)]
    assert remind(cid, now=night, ignore_quiet_hours=True) is False  # still one reminder


def test_ignore_quiet_hours_skips_only_the_quiet_hours_check(fake):
    cid = _stopped()
    assert remind(cid, now=ist(2026, 12, 22, 23, 0), ignore_quiet_hours=True) is False
    cid = _paused()
    assert remind(cid, now=ist(2026, 12, 22, 23, 0), ignore_quiet_hours=True) is False


def test_remind_now_on_web_drops_the_confirm_back_a_later_yes_cannot_confirm_it(fake):
    _, cid = conv()
    say(cid, "Tomorrow morning")
    assert conv_of(cid).state == "AWAITING_CONFIRMATION"
    assert remind(cid) is True
    c = conv_of(cid)
    assert c.state == "COLLECTING" and "pending" not in ctx_of(cid)
    assert ctx_of(cid)["partial"] == {"date": "2026-12-23", "slot": "morning"}
    (_, detail), = events(cid, "reminder")
    assert detail["pending_dropped"] is True and isinstance(detail["message_id"], int)
    r = say(cid, "Yes, correct", now=SOON + timedelta(minutes=1))
    assert r and fake.calls == [] and conv_of(cid).state != "RESOLVED"


def test_remind_now_on_eval_keeps_the_confirm_back(fake):
    _, cid = conv(channel="eval")
    say(cid, "Tomorrow morning")
    assert remind(cid) is True
    assert conv_of(cid).state == "AWAITING_CONFIRMATION" and ctx_of(cid)["pending"]["action"] == "reattempt"
    say(cid, "Yes, correct", now=SOON + timedelta(minutes=1))
    assert [c["payload"] for c in fake.calls] == [{"date": "2026-12-23", "slot": "morning"}]


def test_remind_now_runs_the_promise_guard(fake, monkeypatch):
    bad = dict(templates.TEMPLATES["reminder"])
    bad["en"] = "Reminder: reply now for free delivery and a 50% refund between {first_date} and {last_date}."
    monkeypatch.setitem(templates.TEMPLATES, "reminder", bad)
    _, cid = conv()
    remind(cid)
    texts = agent_texts(cid)
    assert texts[-1] == templates.render("handoff", "en") and not any("free delivery" in t for t in texts)
    assert events(cid, "guard_blocked") and conv_of(cid).state == "HANDOFF"


def test_remind_now_with_no_bookable_day_sends_nothing(fake, monkeypatch):
    _, cid = conv()
    monkeypatch.setattr(orch, "_first_last_dates", lambda now: None)
    assert remind(cid) is False
    assert conv_of(cid).reminder_sent_at is None and conv_of(cid).state == "OPENED"


def test_remind_now_needs_an_aware_now(fake):
    from datetime import datetime
    _, cid = conv()
    with pytest.raises(ValueError):
        remind(cid, now=datetime(2026, 12, 22, 10, 0))


def test_reminder_dates_are_explicit(fake):
    _, cid = conv()
    remind(cid)
    first, last = orch._first_last_dates(SOON)
    assert (first, last) == (date(2026, 12, 22), date(2026, 12, 25))
