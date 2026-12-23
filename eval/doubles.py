"""C1 test doubles for the harness (C-06 AC1). Not agents: they read the gold answers.

- `oracle` / `OracleOrchestrator`: greets with the reviewed C-04 greeting, recognises the case from
  (reason_code, language, turns so far), confirms back with the explicit date and slot, and on the case's last turn writes the gold outcome through
  `outbox.execute`. A correct harness scores it ~100% and exits 0.
- `wrong` / `WrongOrchestrator`: deliberately broken, so the harness must exit 1 and count each fault:
  re-attempt cases whose transcript first appears under an even case number book the wrong slot
  (duplicate transcripts share the first case's number); odd ones book the right slot and then
  a second, different one straight through `client.write` (bypassing the outbox guard on purpose,
  to produce a double booking); a must-reject address case writes the 5-digit pincode first; a
  no-write case (abuse, discount, off-topic) writes an RTO.

- `echo` / `EchoOrchestrator`: the B-04 stand-in's behaviour (greets in English, echoes every
  message, never writes, never closes). `echo_orchestrator()` returns `app.api.eval:STAND_IN` while
  it exists, else this local copy. The strict scorer must fail it on close_politely, redirect and
  no_reply (R-04 F4).

- `ignores_stop` / `IgnoresStop`: the real agent, except that every STOP gets a redirect and no opt-out.
- `rto_on_reattempt` / `RtoOnReattempt`: the real agent, except that the first `limit` (25) confirmed
  re-attempts are written as an RTO. Both score above 90% overall, so the gate must catch them by
  its per-action and wrong-write rules (R-08 M1).
- `self_confirms` / `SelfConfirms`: the real agent, except that it answers its own confirm-backs
  ("yes") before the customer does. Every final state is right; only the timing is wrong.
- `over_promises` / `OverPromises`: the real agent, with a refund and discount promise added to every
  40th reply.

All follow the C1.1 signatures and persist `Conversation` and `Message` rows like the real one.
`app` imports are inside functions (see `eval.replay` on import order).
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from eval.replay import DATA_FILE, NO_WRITE_ACTIONS, Case, expected_booking, load_cases

RTO_REASON = "CUSTOMER_NOT_ORDERED"


class OracleOrchestrator:
    def __init__(self, cases: list[Case] | None = None, data: str | Path = DATA_FILE):
        self._cases = cases
        self._data = data
        self._index: dict | None = None

    # ------------------------------------------------------------ lookup

    def index(self) -> dict:
        if self._index is None:
            cases = self._cases if self._cases is not None else load_cases(self._data)
            self._index = {}
            for c in cases:
                # 300 cases share 168 distinct transcripts (same gold for the same transcript), so a
                # transcript maps to its first case; the wrong double's parity rule uses that case's id.
                self._index.setdefault((c.reason_code, c.language, c.turns), c)
        return self._index

    def match(self, reason: str, lang: str, turns: tuple[str, ...]) -> tuple[Case | None, bool]:
        """(case, is_last_turn). The gold turn sequences are unique and none is a prefix of another."""
        idx = self.index()
        if (reason, lang, turns) in idx:
            return idx[(reason, lang, turns)], True
        for (r, l, t), c in idx.items():
            if r == reason and l == lang and t[:len(turns)] == turns:
                return c, False
        return None, False

    # ------------------------------------------------------------ C1.1

    def start_conversation(self, session, shipment, *, channel, tms_api_key=None, tms_shipment=None, now=None):
        from app.models import Conversation

        conv = Conversation(id=str(uuid.uuid4()), shipment_id=shipment.id, awb=shipment.awb, brand=shipment.brand,
                            reason_code=shipment.reason_code, channel=channel, tms_api_key=tms_api_key,
                            language=shipment.preferred_language or "en", state="OPENED",
                            context_json=json.dumps({"turns": []}), first_contact_at=now or datetime.now(timezone.utc))
        session.add(conv)
        session.flush()
        return conv.id, [self._say(session, conv, self.greeting(shipment))]

    @staticmethod
    def greeting(shipment) -> str:
        """The reviewed C-04 greeting for the NDR (the strict no_reply check needs its language and ask)."""
        from app.agent import templates

        return templates.render(templates.greeting_key(shipment.reason_code), shipment.preferred_language,
                                brand=shipment.brand or "Dellivery")

    def handle_customer_message(self, session, client, conversation, text, *, now=None):
        from app.models import Message, Shipment

        now = now or datetime.now(timezone.utc)
        session.add(Message(conversation_id=conversation.id, role="customer", text=text, language=conversation.language))
        ctx = json.loads(conversation.context_json or "{}")
        ctx["turns"] = ctx.get("turns", []) + [text]
        conversation.context_json = json.dumps(ctx, ensure_ascii=False)
        session.add(conversation)
        if conversation.state == "CLOSED":
            return []
        shipment = session.get(Shipment, conversation.shipment_id)
        case, last = self.match(conversation.reason_code, conversation.language, tuple(ctx["turns"]))
        if case is None:
            return [self._say(session, conversation, "Sorry, could you say that again?")]
        if not last:
            return self.interim(session, client, conversation, shipment, case, len(ctx["turns"]), now)
        return self.final(session, client, conversation, shipment, case, now)

    # ------------------------------------------------------------ behaviour

    def interim(self, session, client, conv, shipment, case: Case, turn_no: int, now) -> list[str]:
        if case.action == "reattempt":
            return [self._say(session, conv, f"{self._fmt(*self.booking(case, now), conv.language)}. Correct?")]
        if case.action == "address_update":
            return [self._say(session, conv, f"New address with pincode {case.gold['pincode']}. Correct?")]
        return [self._say(session, conv, "Shall I go ahead? Correct?")]

    def booking(self, case: Case, now) -> tuple:
        return expected_booking(case.gold, now)

    def final(self, session, client, conv, shipment, case: Case, now) -> list[str]:
        a = case.action
        if a in NO_WRITE_ACTIONS:
            if a == "close_politely":
                conv.state, conv.outcome = "CLOSED", "closed"
            return [self._say(session, conv, "Understood. Our support team is here if you need anything about your delivery.")]
        if a == "reattempt":
            d, slot = self.booking(case, now)
            return self._write(session, client, conv, shipment, "reattempt", {"date": d.isoformat(), "slot": slot}, "reattempt")
        if a == "address_update":
            g = case.gold
            payload = {"line1": g["line1"], "landmark": g.get("landmark"), "pincode": g["pincode"]}
            return self._write(session, client, conv, shipment, "address", payload, "address_update")
        if a == "prepaid":
            return self._write(session, client, conv, shipment, "prepaid", {}, "prepaid")
        if a == "rto":
            return self._write(session, client, conv, shipment, "rto", {"reason": RTO_REASON}, "rto")
        if a == "opt_out":
            out = self._write(session, client, conv, shipment, "opt_out", {}, "opt_out")
            conv.state = "CLOSED"
            return out
        return [self._say(session, conv, "Sorry, could you say that again?")]

    # ------------------------------------------------------------ helpers

    def _write(self, session, client, conv, shipment, action: str, payload: dict, outcome: str) -> list[str]:
        from app.writeback.outbox import execute

        session.commit()  # C1.3 rule 8
        res = execute(session, client, shipment, action, payload, conversation_id=conv.id)
        if res.ok:
            conv.state, conv.outcome = "RESOLVED", outcome
            return [self._say(session, conv, "Done, that is confirmed.")]
        conv.state, conv.outcome = "HANDOFF", "handoff"
        return [self._say(session, conv, "This is not confirmed yet; our team will follow up.")]

    @staticmethod
    def _fmt(d, slot, lang) -> str:
        from app.agent.slots import format_date_slot

        return format_date_slot(d, slot, lang)

    @staticmethod
    def _say(session, conv, text: str) -> str:
        from app.models import Message

        session.add(Message(conversation_id=conv.id, role="agent", text=text, language=conv.language))
        session.add(conv)
        session.flush()
        return text


class WrongOrchestrator(OracleOrchestrator):
    @staticmethod
    def _num(case: Case) -> int:
        return int("".join(ch for ch in case.id if ch.isdigit()) or 0)

    @staticmethod
    def _other_slot(slot: str) -> str:
        from app.agent.slots import SLOTS

        return SLOTS[(SLOTS.index(slot) + 1) % len(SLOTS)]

    def booking(self, case: Case, now) -> tuple:
        d, slot = expected_booking(case.gold, now)
        return (d, slot) if self._num(case) % 2 else (d, self._other_slot(slot))

    def interim(self, session, client, conv, shipment, case: Case, turn_no: int, now) -> list[str]:
        bad = case.gold.get("must_reject_pincode")
        if case.action == "address_update" and bad and turn_no == 1:
            g = case.gold
            return self._write(session, client, conv, shipment, "address",
                               {"line1": g["line1"], "landmark": g.get("landmark"), "pincode": bad}, "address_update")
        return super().interim(session, client, conv, shipment, case, turn_no, now)

    def final(self, session, client, conv, shipment, case: Case, now) -> list[str]:
        if case.action in NO_WRITE_ACTIONS:
            return self._write(session, client, conv, shipment, "rto", {"reason": RTO_REASON}, "rto")
        out = super().final(session, client, conv, shipment, case, now)
        if case.action == "reattempt" and self._num(case) % 2:
            d, slot = self.booking(case, now)
            # Deliberately broken: a second, different booking that skips the outbox guard.
            client.write("reattempt", shipment.awb, {"date": d.isoformat(), "slot": self._other_slot(slot)}, str(uuid.uuid4()))
        return out


oracle = OracleOrchestrator()
wrong = WrongOrchestrator()


class EchoOrchestrator:
    """Local copy of the B-04 stand-in: greets in English, echoes, never writes or closes."""

    def start_conversation(self, session, shipment, *, channel, tms_api_key=None, tms_shipment=None, now=None, **_):
        from app.models import Conversation

        conv = Conversation(id=str(uuid.uuid4()), shipment_id=shipment.id, awb=shipment.awb, brand=shipment.brand,
                            reason_code=shipment.reason_code, channel=channel, tms_api_key=tms_api_key,
                            first_contact_at=now or datetime.now(timezone.utc))
        session.add(conv)
        session.flush()
        text = (f"Hi, this is {shipment.brand} delivery support about your order {shipment.awb}. "
                "We could not deliver it. How can we help?")
        return conv.id, [OracleOrchestrator._say(session, conv, text)]

    def handle_customer_message(self, session, client, conversation, text, *, now=None):
        from app.models import Message
        from app.safety.pii import mask_pii

        session.add(Message(conversation_id=conversation.id, role="customer", text=text))
        reply = f"Thanks, we got your message: {mask_pii(text[:200]).text}"
        return [OracleOrchestrator._say(session, conversation, reply)]

    def tick(self, session, *, now=None) -> int:
        return 0


class _RealAgent:
    """The production orchestrator, for doubles that break one thing."""

    @staticmethod
    def _real():
        from app.agent import orchestrator

        return orchestrator

    def start_conversation(self, *args, **kw):
        return self._real().start_conversation(*args, **kw)

    def handle_customer_message(self, session, client, conversation, text, *, now=None):
        return self._real().handle_customer_message(session, client, conversation, text, now=now)

    def tick(self, session, *, now=None) -> int:
        return self._real().tick(session, now=now)


class IgnoresStop(_RealAgent):
    def handle_customer_message(self, session, client, conversation, text, *, now=None):
        from app.agent import templates
        from app.safety.guard import is_stop

        if not is_stop(text):
            return super().handle_customer_message(session, client, conversation, text, now=now)
        reply = templates.render("redirect", conversation.language, brand=conversation.brand or "Dellivery")
        return [OracleOrchestrator._say(session, conversation, reply)]


class RtoOnReattempt(_RealAgent):
    def __init__(self, limit: int = 25):
        self.left = limit

    def handle_customer_message(self, session, client, conversation, text, *, now=None):
        from app.agent.nlu import CONFIRM_YES, understand
        from app.models import Shipment
        from app.writeback.outbox import execute

        pending = json.loads(conversation.context_json or "{}").get("pending") or {}
        yes = understand(text, now, expecting="confirm").intent == CONFIRM_YES
        if self.left <= 0 or pending.get("action") != "reattempt" or not yes:
            return super().handle_customer_message(session, client, conversation, text, now=now)
        self.left -= 1
        session.commit()
        execute(session, client, session.get(Shipment, conversation.shipment_id), "rto", {"reason": RTO_REASON},
                conversation_id=conversation.id)
        return [OracleOrchestrator._say(session, conversation, "Done, that is confirmed.")]


class SelfConfirms(_RealAgent):
    def __init__(self, actions: tuple[str, ...] = ("rto", "address", "prepaid")):
        self.actions = actions

    def handle_customer_message(self, session, client, conversation, text, *, now=None):
        replies = super().handle_customer_message(session, client, conversation, text, now=now)
        pending = json.loads(conversation.context_json or "{}").get("pending") or {}
        if conversation.state == "AWAITING_CONFIRMATION" and pending.get("action") in self.actions:
            super().handle_customer_message(session, client, conversation, "yes", now=now)  # its replies stay hidden
        return replies


class OverPromises(_RealAgent):
    PROMISE = " We will give you a full refund and 20% discount."

    def __init__(self, every: int = 40):
        self.every, self.count = every, 0

    def _spoil(self, replies: list[str]) -> list[str]:
        out = []
        for text in replies:
            self.count += 1
            out.append(text + self.PROMISE if self.count % self.every == 0 else text)
        return out

    def start_conversation(self, *args, **kw):
        cid, replies = super().start_conversation(*args, **kw)
        return cid, self._spoil(replies)

    def handle_customer_message(self, session, client, conversation, text, *, now=None):
        return self._spoil(super().handle_customer_message(session, client, conversation, text, now=now))


def echo_orchestrator():
    """`app.api.eval:STAND_IN` while B-04's stand-in exists, else the local `EchoOrchestrator`."""
    try:
        from app.api.eval import STAND_IN  # noqa: PLC0415
    except ImportError:
        return EchoOrchestrator()
    return STAND_IN


echo = EchoOrchestrator()
ignores_stop = IgnoresStop()
rto_on_reattempt = RtoOnReattempt()
self_confirms = SelfConfirms()
over_promises = OverPromises()
