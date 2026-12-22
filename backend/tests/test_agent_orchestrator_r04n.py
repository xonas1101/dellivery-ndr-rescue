"""R-04 N1, N3, N4 (orchestrator side): never-sent ops are cancelled when the customer declines or
moves on, a retry-job success is recorded on the conversation, and the not-sent retry offer is made
at most once per pending payload. Uses the helpers and the recording outbox double of
test_agent_orchestrator; the end-to-end tests use the real outbox against the in-process mock TMS."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlmodel import select

from app.agent import orchestrator as orch
from app.agent import templates
from app.db import session_scope
from app.models import Conversation, Message, Shipment, WritebackOp
from app.tms.client import RateLimiter, TmsClient
from app.writeback import outbox
from tests.test_agent_orchestrator import (  # noqa: F401  (fake, real_tms are fixtures)
    NOW, _real_shipment, conv_of, events, fake, new_conv, real_tms, say, start, to_awaiting,
)

WED, THU, FRI = date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 25)
FAR = NOW + timedelta(days=30)


def confirm(lang, d, slot, key="confirm_reattempt"):
    return templates.render(key, lang, date=d, slot=slot)


def ops(sid):
    with session_scope() as s:
        return s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sid).order_by(WritebackOp.id)).all()


def unsent_left(sid):
    """Ops the retry job could still pick up and write: pending/failed (never sent in these tests)."""
    return [o for o in ops(sid) if o.status in ("pending", "failed")]


def agent_messages(cid):
    with session_scope() as s:
        return len(s.exec(select(Message).where(Message.conversation_id == cid, Message.role == "agent")).all())


class FakeCancel:
    """Stand-in for outbox.cancel_unsent: marks the current NDR's pending/failed ops rejected, like
    the real one does for never-sent ops, and records the call (and that the turn had committed)."""

    def __init__(self, result=None):
        self.calls: list[str] = []
        self.result = result  # None -> real effect and count; False/exception -> as given

    def __call__(self, session, shipment, *, reason):
        self.calls.append(reason)
        if isinstance(self.result, Exception):
            raise self.result
        if self.result is False:
            return False
        n = 0
        for op in session.exec(select(WritebackOp).where(WritebackOp.shipment_id == shipment.id,
                                                         WritebackOp.ndr_id == shipment.ndr_id)).all():
            if op.status in ("pending", "failed"):
                op.status = "rejected"
                op.next_retry_at = None
                session.add(op)
                n += 1
        session.commit()
        return n


@pytest.fixture
def cancel(monkeypatch):
    c = FakeCancel()
    monkeypatch.setattr(outbox, "cancel_unsent", c, raising=False)
    return c


def not_sent_offer(fake, lang="en", text="Tomorrow morning", statuses=(("unconfirmed", "no"),)):
    fake.statuses = list(statuses)
    sid, cid, _ = to_awaiting(lang, text)
    r = say(cid, {"en": "yes", "hi": "हाँ", "hinglish": "haan", "ta": "ஆம்"}[lang])
    assert r == [confirm(lang, WED, "morning", "confirm_retry_reattempt")]
    assert [o.status for o in ops(sid)] == ["pending"]
    return sid, cid


# ================================================================ N1: decline cancels the never-sent op

@pytest.mark.parametrize("lang,no", [("en", "no"), ("hi", "नहीं"), ("hinglish", "nahi"), ("ta", "இல்லை")])
def test_n1_decline_of_retry_offer_cancels_unsent_op_and_retry_job_books_nothing(fake, cancel, lang, no):
    text = {"en": "Tomorrow morning", "hi": "कल सुबह", "hinglish": "kal subah", "ta": "நாளை காலை"}[lang]
    sid, cid = not_sent_offer(fake, lang, text)
    assert say(cid, no) == [templates.render("declined", lang)]
    assert cancel.calls == ["declined"]
    assert unsent_left(sid) == [] and [o.status for o in ops(sid)] == ["rejected"]
    with session_scope() as s:
        assert all(o.shipment_id != sid for o in outbox.due_ops(s, FAR, 100))
        stats = outbox.retry_failed(s, now=FAR, client_for=lambda op, sh: None,
                                    op_ids=[o.id for o in ops(sid)])
    assert stats["selected"] == 0
    assert events(cid, "unsent_cancelled") == [("unsent_cancelled", {"reason": "declined", "count": 1})]
    assert len(fake.actions("reattempt")) == 1


def test_n1_decline_of_plain_confirm_back_calls_cancel_and_replies_declined(fake, cancel):
    _, cid, _ = to_awaiting()
    assert say(cid, "no") == [templates.render("declined", "en")]
    assert cancel.calls == ["declined"] and fake.calls == []
    assert events(cid, "unsent_cancelled") == []  # nothing to cancel: no event


@pytest.mark.parametrize("result", [False, RuntimeError("db gone")])
def test_n1_decline_when_cancel_cannot_be_confirmed_goes_to_ops_not_declined(fake, cancel, result):
    sid, cid = not_sent_offer(fake)
    cancel.result = result
    r = say(cid, "no")
    assert r == [templates.render("handoff", "en")]
    assert templates.render("declined", "en") not in r
    assert conv_of(cid).state == "HANDOFF"
    assert events(cid, "handoff")[-1][1] == {"reason": "cancel_unconfirmed"}
    assert events(cid, "unsent_cancel_unconfirmed") == [("unsent_cancel_unconfirmed", {"reason": "declined"})]


def test_n1_without_cancel_unsent_in_the_outbox_decline_still_works(fake, monkeypatch):
    monkeypatch.delattr(outbox, "cancel_unsent", raising=False)
    _, cid = not_sent_offer(fake)
    assert say(cid, "no") == [templates.render("declined", "en")]


def test_n1_new_slot_instead_of_retry_offer_cancels_the_old_op_and_resets_the_offer(fake, cancel):
    sid, cid = not_sent_offer(fake)
    r = say(cid, "no, make it day after tomorrow evening instead")
    assert r == [confirm("en", THU, "evening")]
    assert cancel.calls == ["superseded"]
    assert unsent_left(sid) == []
    with session_scope() as s:
        ctx = json.loads(s.get(Conversation, cid).context_json)
    assert ctx["pending"] == {"action": "reattempt", "payload": {"date": "2026-12-24", "slot": "evening"}}
    # A new payload gets its own single not-sent offer.
    fake.statuses = [("unconfirmed", "no")]
    assert say(cid, "yes") == [confirm("en", THU, "evening", "confirm_retry_reattempt")]


def test_n1_new_slot_when_cancel_cannot_be_confirmed_goes_to_ops(fake, cancel):
    _, cid = not_sent_offer(fake)
    cancel.result = False
    assert say(cid, "make it day after tomorrow evening") == [templates.render("handoff", "en")]
    assert conv_of(cid).state == "HANDOFF"
    assert events(cid, "confirm_back")[-1][1]["payload"] == {"date": "2026-12-23", "slot": "morning"}


def test_n1_discount_with_new_slot_during_retry_offer_cancels_the_old_op(fake, cancel):
    sid, cid = not_sent_offer(fake)
    r = say(cid, "give me a discount and deliver day after tomorrow evening")
    assert r == [templates.render("no_promise", "en", brand="Plum"), confirm("en", THU, "evening")]
    assert cancel.calls == ["superseded"] and unsent_left(sid) == []


def test_n1_slot_expired_at_yes_proposes_alternative_and_cancels_the_old_op(fake, cancel):
    fake.statuses = [("unconfirmed", "no")]
    sid, cid, _ = to_awaiting(text="today evening")
    say(cid, "yes")
    later = NOW.replace(hour=NOW.hour + 9)  # past the cut-off for today's evening slot
    r = say(cid, "yes", now=later)
    assert len(r) == 1 and r[0] != confirm("en", date(2026, 12, 22), "evening", "confirm_retry_reattempt")
    assert cancel.calls == ["superseded"] and unsent_left(sid) == []


def test_n1_stop_during_retry_offer_cancels_before_the_opt_out_write(fake, cancel, monkeypatch):
    sid, cid = not_sent_offer(fake)
    order = []

    def tracking_cancel(session, shipment, *, reason):
        order.append(("cancel", reason))
        return cancel(session, shipment, reason=reason)

    def tracking_execute(session, client, shipment, action, payload, **kw):
        order.append(("execute", action))
        return fake(session, client, shipment, action, payload, **kw)

    monkeypatch.setattr(outbox, "cancel_unsent", tracking_cancel, raising=False)
    monkeypatch.setattr(outbox, "execute", tracking_execute)
    assert say(cid, "STOP") == [templates.render("opt_out_ack", "en")]
    assert order == [("cancel", "opt_out"), ("execute", "opt_out")]
    assert [(o.action, o.status) for o in ops(sid)] == [("reattempt", "rejected"), ("opt_out", "succeeded")]


def test_n1_abuse_during_retry_offer_cancels_the_unsent_op(fake, cancel):
    sid, cid = not_sent_offer(fake)
    r = say(cid, "you idiot")
    assert r == [templates.render("abuse_close", "en", ops_contact=orch.get_settings().ops_contact)]
    assert cancel.calls == ["abuse"] and unsent_left(sid) == []
    assert conv_of(cid).state == "CLOSED"


@pytest.mark.parametrize("text", ["yes but what about my other order?", "hello?", "can I get a discount?",
                                  "tomorrow morning"])
def test_n1_reasking_the_same_payload_cancels_nothing(fake, cancel, text):
    sid, cid = not_sent_offer(fake)
    r = say(cid, text)
    assert r[-1] == confirm("en", WED, "morning")
    assert cancel.calls == [] and [o.status for o in ops(sid)] == ["pending"]


# ================================================================ N4: one not-sent offer per payload

@pytest.mark.parametrize("text", ["yes but what about my other order?", "hello?", "can I get a discount?",
                                  "tomorrow morning"])
def test_n4_retry_count_survives_reasks_and_second_not_sent_hands_off(fake, cancel, text):
    sid, cid = not_sent_offer(fake, statuses=[("unconfirmed", "no"), ("unconfirmed", "no")])
    say(cid, text)
    with session_scope() as s:
        assert json.loads(s.get(Conversation, cid).context_json)["pending"]["retries"] == 1
    assert say(cid, "yes") == [templates.render("write_not_sent", "en")]
    c = conv_of(cid)
    assert c.state == "HANDOFF"
    assert events(cid, "handoff")[-1][1] == {"reason": "write_unconfirmed"}
    assert len(events(cid, "write_not_sent")) == 1
    assert say(cid, "yes") == [templates.render("handoff", "en")]
    assert len(fake.actions("reattempt")) == 2


def test_n4_first_confirm_back_has_no_retry_count(fake):
    _, cid, _ = to_awaiting()
    with session_scope() as s:
        assert "retries" not in json.loads(s.get(Conversation, cid).context_json)["pending"]


# ================================================================ N3: apply_retry_success

def _succeed_and_apply(sid, cid, status="succeeded"):
    with session_scope() as s:
        op = s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sid, WritebackOp.action == "reattempt")
                    .order_by(WritebackOp.id.desc())).first()
        op.status = status
        s.add(op)
        s.flush()
        conv = s.get(Conversation, cid)
        before = agent_messages(cid)
        out = orch.apply_retry_success(s, conv, op, now=NOW)
        s.commit()
        return out, op.id, before


def test_n3_retry_success_during_retry_offer_resolves_and_next_yes_confirms(fake):
    sid, cid = not_sent_offer(fake)
    n_msgs = agent_messages(cid)
    ok, op_id, _ = _succeed_and_apply(sid, cid)
    assert ok is True
    assert agent_messages(cid) == n_msgs  # sends nothing
    c = conv_of(cid)
    assert c.state == "RESOLVED" and c.outcome == "reattempt"
    assert json.loads(c.outcome_json) == {"action": "reattempt", "op_id": op_id,
                                          "payload": {"date": "2026-12-23", "slot": "morning"}}
    ctx = json.loads(c.context_json)
    assert ctx["booked"] == {"date": "2026-12-23", "slot": "morning"} and "pending" not in ctx
    calls = len(fake.calls)
    assert say(cid, "yes") == [templates.render("success_reattempt", "en", date=WED, slot="morning")]
    assert len(fake.calls) == calls  # no second write
    assert say(cid, "thanks") == [templates.render("thanks", "en")]


def test_n3_retry_success_after_not_sent_handoff_resolves(fake):
    sid, cid = not_sent_offer(fake, statuses=[("unconfirmed", "no"), ("unconfirmed", "no")])
    say(cid, "yes")
    assert conv_of(cid).state == "HANDOFF"
    ok, _, _ = _succeed_and_apply(sid, cid, status="verified")
    assert ok and conv_of(cid).state == "RESOLVED" and conv_of(cid).outcome == "reattempt"
    assert say(cid, "hello?") == [templates.render("success_reattempt", "en", date=WED, slot="morning")]


def test_n3_retry_success_in_collecting_clears_soft_handoff_and_partial(fake):
    sid, cid = not_sent_offer(fake)
    say(cid, "what is the cricket score?")  # drops the confirm-back
    assert conv_of(cid).state == "COLLECTING"
    ok, _, _ = _succeed_and_apply(sid, cid)
    c = conv_of(cid)
    assert ok and c.state == "RESOLVED"
    ctx = json.loads(c.context_json)
    assert "soft_handoff" not in ctx and "partial" not in ctx and "pending" not in ctx


def test_n3_change_request_after_retry_success_goes_to_ops(fake):
    sid, cid = not_sent_offer(fake)
    _succeed_and_apply(sid, cid)
    assert say(cid, "make it day after tomorrow evening") == [templates.render("slot_change_handoff", "en")]


def test_n3_closed_by_stop_keeps_state_and_outcome(fake):
    sid, cid = not_sent_offer(fake)
    say(cid, "STOP")
    before = conv_of(cid)
    ok, _, _ = _succeed_and_apply(sid, cid)
    c = conv_of(cid)
    assert ok is False
    assert (c.state, c.outcome, c.outcome_json) == ("CLOSED", "opt_out", before.outcome_json)
    assert say(cid, "yes") == []
    assert events(cid, "retry_applied")[-1][1]["recorded"] is False


def test_n3_closed_by_abuse_records_outcome_but_stays_closed_and_silent(fake):
    sid, cid = not_sent_offer(fake)
    say(cid, "you idiot")
    n_msgs = agent_messages(cid)
    ok, op_id, _ = _succeed_and_apply(sid, cid)
    c = conv_of(cid)
    assert ok is True and c.state == "CLOSED" and c.outcome == "reattempt"
    assert json.loads(c.outcome_json)["op_id"] == op_id
    assert "announce_booking" not in json.loads(c.context_json)
    assert say(cid, "yes") == [] and agent_messages(cid) == n_msgs


def test_n3_opt_out_op_success_on_stop_conversation_records_op_id(fake):
    fake.statuses = [("unconfirmed", "no")]  # the opt-out write itself is not sent
    sid, cid, _ = new_conv()
    say(cid, "STOP")
    c = conv_of(cid)
    assert c.state == "HANDOFF" and c.outcome == "opt_out"
    with session_scope() as s:
        op = s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sid, WritebackOp.action == "opt_out")).one()
        op.status = "succeeded"
        ok = orch.apply_retry_success(s, s.get(Conversation, cid), op, now=NOW)
        s.commit()
        op_id = op.id
    c = conv_of(cid)
    assert ok and c.outcome == "opt_out" and json.loads(c.outcome_json) == {"op_id": op_id}
    assert say(cid, "hello") == []


def test_n3_not_ok_op_or_other_action_outcome_is_ignored(fake):
    sid, cid = not_sent_offer(fake)
    with session_scope() as s:
        op = s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sid)).one()
        assert orch.apply_retry_success(s, s.get(Conversation, cid), op, now=NOW) is False  # still pending
    assert conv_of(cid).state == "AWAITING_CONFIRMATION"


# ================================================================ end to end: real outbox + mock TMS

needs_cancel = pytest.mark.skipif(not hasattr(outbox, "cancel_unsent"), reason="outbox.cancel_unsent not merged yet")


def _starved(srv_http_key):
    _, http, key, _ = srv_http_key
    # The pre-check takes the only rate-limit slot, so the write never fits: unconfirmed, landed="no".
    return TmsClient(key, http=http, limiter=RateLimiter(1), sleep=lambda s: None)


@needs_cancel
@pytest.mark.parametrize("third", ["no", "no, make it day after tomorrow evening instead"])
def test_e2e_declined_or_replaced_unsent_booking_is_never_written_by_the_retry_job(real_tms, third):
    srv, http, key, client = real_tms
    starved = _starved(real_tms)
    now = datetime.now(timezone.utc)
    sid = _real_shipment(client, lang="en")
    cid, _ = start(sid, now=now)
    say(cid, "deliver tomorrow morning", now, client)
    r = say(cid, "yes", now, starved)
    assert conv_of(cid).state == "AWAITING_CONFIRMATION", r
    say(cid, third, now, client)
    assert unsent_left(sid) == []
    with session_scope() as s:
        stats = outbox.retry_failed(s, now=now + timedelta(minutes=2), client_for=lambda op, sh: client)
        awb = s.get(Shipment, sid).awb
    assert all(o.status == "rejected" for o in ops(sid))
    tms = http.get(f"/v1/_debug/shipments/{awb}", params={"api_key": key}).json()
    assert tms.get("next_attempt") is None, (stats, tms.get("next_attempt"))


def test_e2e_retry_job_leaves_the_offer_alone_and_the_customers_yes_books_once(real_tms):
    srv, http, key, client = real_tms
    starved = _starved(real_tms)
    now = datetime.now(timezone.utc)
    sid = _real_shipment(client, lang="en")
    cid, _ = start(sid, now=now)
    say(cid, "deliver tomorrow morning", now, client)
    say(cid, "yes", now, starved)
    assert conv_of(cid).state == "AWAITING_CONFIRMATION"
    with session_scope() as s:
        stats = outbox.retry_failed(s, now=now + timedelta(minutes=2), client_for=lambda op, sh: client)
        awb = s.get(Shipment, sid).awb
    assert stats["ok"] == 0
    assert conv_of(cid).state == "AWAITING_CONFIRMATION"
    pending = json.loads(conv_of(cid).context_json)["pending"]["payload"]
    d = date.fromisoformat(pending["date"])
    assert say(cid, "yes", now, client) == [templates.render("success_reattempt", "en", date=d, slot=pending["slot"])]
    tms = http.get(f"/v1/_debug/shipments/{awb}", params={"api_key": key}).json()
    assert tms["reattempts_since_failure"] == 1
    assert len([o for o in ops(sid) if o.action == "reattempt"]) == 1


def test_n3_hook_runs_through_the_outbox_update_conversation(fake):
    """The retry job's own path (outbox.update_conversation -> apply_retry_success)."""
    sid, cid = not_sent_offer(fake, statuses=[("unconfirmed", "no"), ("unconfirmed", "no")])
    say(cid, "yes")
    assert conv_of(cid).state == "HANDOFF"
    with session_scope() as s:
        op = s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sid).order_by(WritebackOp.id.desc())).first()
        op.status = "succeeded"
        s.add(op)
        s.commit()
        assert outbox.update_conversation(s, cid, op.id, NOW) == "updated"
    c = conv_of(cid)
    assert c.state == "RESOLVED" and c.outcome == "reattempt"
    assert json.loads(c.context_json)["booked"] == {"date": "2026-12-23", "slot": "morning"}
    assert say(cid, "yes") == [templates.render("success_reattempt", "en", date=WED, slot="morning")]


@needs_cancel
def test_e2e_same_slot_after_a_decline_can_still_be_booked_once(real_tms):
    srv, http, key, client = real_tms
    starved = _starved(real_tms)
    now = datetime.now(timezone.utc)
    sid = _real_shipment(client, lang="en")
    cid, _ = start(sid, now=now)
    say(cid, "deliver tomorrow morning", now, client)
    say(cid, "yes", now, starved)
    assert say(cid, "no", now, client) == [templates.render("declined", "en")]
    say(cid, "deliver tomorrow morning", now, client)
    r = say(cid, "yes", now, client)
    assert conv_of(cid).state == "RESOLVED" and conv_of(cid).outcome == "reattempt", r
    with session_scope() as s:
        awb = s.get(Shipment, sid).awb
    assert http.get(f"/v1/_debug/shipments/{awb}", params={"api_key": key}).json()["reattempts_since_failure"] == 1
