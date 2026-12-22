"""R-05 M1: after takeover -> ops reply -> hand-back the last message is `ops`; tick must still
remind (once) and then hand off for no reply, with silence measured from the ops message or the
hand-back, never only from `last_agent_at` (the console's ops send does not move it)."""
from datetime import timedelta

from app.agent import orchestrator as orch
from app.agent import templates
from app.db import session_scope
from app.models import Conversation, Message
from tests.test_agent_orchestrator import NOW, conv_of, events, fake, say  # noqa: F401
from tests.test_agent_reminders import agent_texts, conv, reminder, run_tick

AFTER = timedelta(minutes=30)


def take_over(cid):
    with session_scope() as s:
        c = s.get(Conversation, cid)
        c.taken_over_by, c.agent_paused = "ops-1", True
        s.add(c)


def ops_send(cid, at, text="Hi, this is the delivery desk. When should we come?"):
    """What `console._ops_send` stores: a Message(role="ops"), no last_agent_at update."""
    with session_scope() as s:
        s.add(Message(conversation_id=cid, role="ops", text=text, language=None, created_at=at))


def hand_back(cid, at):
    with session_scope() as s:
        c = s.get(Conversation, cid)
        c.taken_over_by, c.agent_paused = None, False
        s.add(c)
        orch.on_hand_back(s, c, now=at)


def test_takeover_ops_reply_hand_back_then_one_reminder_then_no_reply_handoff(fake):
    _, cid = conv()
    take_over(cid)
    say(cid, "hello? who is this", now=NOW + timedelta(minutes=2))  # paused: stored, no reply
    t_ops = NOW + timedelta(minutes=5)
    ops_send(cid, t_ops)
    hand_back(cid, NOW + timedelta(minutes=6))
    before = agent_texts(cid)

    run_tick(t_ops + AFTER - timedelta(minutes=2))  # 28 min after the ops reply: not yet
    assert agent_texts(cid) == before

    t1 = NOW + timedelta(minutes=6) + AFTER + timedelta(minutes=1)
    run_tick(t1)
    assert agent_texts(cid) == before + [reminder("en", now=t1)]
    assert len(events(cid, "reminder")) == 1

    run_tick(t1 + AFTER + timedelta(minutes=1))
    c = conv_of(cid)
    assert c.state == "HANDOFF" and c.outcome == "no_reply"
    assert agent_texts(cid)[-1] == templates.render("handoff", "en")
    assert len(events(cid, "reminder")) == 1
    assert fake.calls == []


def test_ops_reply_counts_as_ours_without_hand_back_marker(fake):
    """Even with no hand-back clock, silence runs from the ops message, not the older last_agent_at."""
    _, cid = conv()
    take_over(cid)
    say(cid, "hello?", now=NOW + timedelta(minutes=1))
    t_ops = NOW + timedelta(minutes=20)
    ops_send(cid, t_ops)
    with session_scope() as s:  # released without on_hand_back
        c = s.get(Conversation, cid)
        c.taken_over_by, c.agent_paused = None, False
        s.add(c)
    run_tick(NOW + AFTER + timedelta(minutes=1))  # 31 min after the greeting, 11 after the ops reply
    assert events(cid, "reminder") == []
    run_tick(t_ops + AFTER + timedelta(minutes=1))
    assert len(events(cid, "reminder")) == 1


def test_hand_back_after_a_long_takeover_takes_no_instant_action(fake):
    _, cid = conv()
    take_over(cid)
    back = NOW + timedelta(hours=3)
    hand_back(cid, back)
    before = agent_texts(cid)
    run_tick(back + timedelta(minutes=1))
    c = conv_of(cid)
    assert agent_texts(cid) == before and c.reminder_sent_at is None and c.state not in ("HANDOFF", "CLOSED")
    run_tick(back + AFTER + timedelta(minutes=1))
    assert len(events(cid, "reminder")) == 1


def test_hand_back_after_a_reminder_waits_before_the_no_reply_handoff(fake):
    _, cid = conv()
    run_tick(NOW + AFTER + timedelta(minutes=1))  # reminder sent
    take_over(cid)
    back = NOW + timedelta(hours=4)
    hand_back(cid, back)
    run_tick(back + timedelta(minutes=1))
    assert conv_of(cid).state != "HANDOFF"
    run_tick(back + AFTER + timedelta(minutes=1))
    assert conv_of(cid).outcome == "no_reply" and len(events(cid, "reminder")) == 1


def test_remind_now_after_ops_reply_and_hand_back(fake):
    _, cid = conv()
    take_over(cid)
    say(cid, "hello?", now=NOW + timedelta(minutes=1))
    ops_send(cid, NOW + timedelta(minutes=2))
    hand_back(cid, NOW + timedelta(minutes=3))
    with session_scope() as s:
        assert orch.remind_now(s, s.get(Conversation, cid), NOW + timedelta(minutes=4), ignore_quiet_hours=False) is True


def test_customer_last_after_hand_back_is_not_reminded(fake):
    _, cid = conv()
    take_over(cid)
    ops_send(cid, NOW + timedelta(minutes=2))
    say(cid, "ok will tell", now=NOW + timedelta(minutes=3))  # paused: stored, the customer spoke last
    hand_back(cid, NOW + timedelta(minutes=4))
    run_tick(NOW + timedelta(hours=2))
    assert events(cid, "reminder") == [] and conv_of(cid).state != "HANDOFF"
