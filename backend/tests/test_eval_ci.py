"""C-12: `eval/run.py --ci` is the CI gate: orchestrator mode, chaos on, gold + extra cases, and a
non-zero exit below the thresholds. A case selection on the command line still wins."""
import json

import pytest

from eval import replay, run

GOLD_IDS = {c.id for c in replay.load_cases()}
EXTRA_IDS = {c.id for c in replay.load_cases(replay.EXTRA_FILE)}


@pytest.fixture(autouse=True)
def _in_process(monkeypatch):
    """The suite has already imported the app on its own temp DB, so prepare_env must not run."""
    monkeypatch.setattr(replay, "prepare_env", lambda hooks=False: None)


def result(case, correct=True):
    return replay.CaseResult(case.id, case.action, case.language, correct, [] if correct else ["wrong"], False,
                             False, [1.0], 1, None, 0)


def fake_run(seen, wrong_ids=frozenset()):
    def _run(cases, **kw):
        seen.update(kw, ids=[c.id for c in cases])
        config = {"mode": kw["mode"], "chaos": kw["chaos"], "seed": kw["seed"], "orchestrator": "x",
                  "chaos_500_rate": 0.3, "chaos_lost_write_rate": 0.5, "must_reject_ids": []}
        return replay.Report([result(c, c.id not in wrong_ids) for c in cases], [], {}, 0.0, 0.1, config)
    return _run


def last_json(capsys):
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_ci_alone_is_orchestrator_mode_chaos_gold_plus_extra(monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(replay, "run", fake_run(seen))
    assert run.main(["--ci", "--no-save", "--verbose"]) == 0
    assert seen["mode"] == "orchestrator" and seen["chaos"] is True and seen["seed"] == 1
    assert len(seen["ids"]) == len(GOLD_IDS) + len(EXTRA_IDS) and set(seen["ids"]) == GOLD_IDS | EXTRA_IDS
    line = last_json(capsys)
    assert line["passed"] is True and line["cases"] == len(seen["ids"]) and line["sets"] == {"gold": 1.0, "extra": 1.0}


@pytest.mark.parametrize("argv,ids", [
    (["--cases", "CONV001,CONV055"], ["CONV001", "CONV055"]),
    (["--limit", "2"], ["CONV001", "CONV002"]),
    (["--data", str(replay.EXTRA_FILE), "--limit", "1"], ["EXT001"]),
])
def test_an_explicit_selection_still_wins_under_ci(monkeypatch, capsys, argv, ids):
    seen = {}
    monkeypatch.setattr(replay, "run", fake_run(seen))
    assert run.main(["--ci", "--no-save", "--verbose", *argv]) == 0
    assert seen["ids"] == ids and seen["chaos"] is True
    assert "sets" not in last_json(capsys)


def test_without_ci_nothing_changes(monkeypatch):
    seen = {}
    monkeypatch.setattr(replay, "run", fake_run(seen))
    assert run.main(["--no-save", "--verbose"]) == 0
    assert seen["chaos"] is False and set(seen["ids"]) == GOLD_IDS


def test_extra_set_failures_cannot_hide_behind_the_gold_set(monkeypatch, capsys):
    """14 wrong extra re-attempts and 5 wrong addresses pass every rule of the whole run: the extra set is gated on its own."""
    wrong = {c.id for action, n in (("reattempt", 14), ("address_update", 5))
             for c in replay.load_cases(replay.EXTRA_FILE, actions=[action])[:n]}
    monkeypatch.setattr(replay, "run", fake_run({}, wrong))
    assert run.main(["--ci", "--no-save", "--verbose"]) == 1
    out = capsys.readouterr().out
    line = json.loads(out.strip().splitlines()[-1])
    assert "RESULT: PASS" in out and line["failed"] == ["set extra 89.7% < 90%"] and line["passed"] is False


def test_a_raised_threshold_fails_a_real_run(monkeypatch, capsys):
    """The same real replay (agent, outbox, mock TMS with chaos) exits 0, then 1 once a threshold is raised."""
    argv = ["--ci", "--no-save", "--verbose", "--cases", "CONV001,CONV002,CONV009"]
    assert run.main(argv) == 0
    out = capsys.readouterr().out
    assert "[PASS >= 90%]" in out and json.loads(out.strip().splitlines()[-1])["passed"] is True
    monkeypatch.setitem(replay.THRESHOLDS, "overall", 1.01)
    assert run.main(argv) == 1
    out = capsys.readouterr().out
    assert "[FAIL >= 101%]" in out and "RESULT: FAIL" in out
    assert json.loads(out.strip().splitlines()[-1])["passed"] is False


# ---------------------------------------------------------------- R-08 M1: agents above 90% that must fail

def _cases(**want):
    return [c for action, n in want.items() for c in replay.load_cases(actions=[action], limit=n)]


def test_an_agent_that_ignores_stop_fails_although_it_is_above_90_percent():
    from eval.doubles import IgnoresStop

    rep = replay.run(_cases(opt_out=1, reattempt=9, rto=5), orchestrator=IgnoresStop(), chaos=True, seed=1)
    assert rep.summary()["overall"] > 0.9
    assert rep.gate_failures() == ["action opt_out 0/1 < 100%"] and not rep.passed()


def test_an_agent_that_writes_an_rto_on_confirmed_reattempts_fails_although_it_is_above_90_percent():
    from eval.doubles import RtoOnReattempt

    rep = replay.run(_cases(reattempt=15), orchestrator=RtoOnReattempt(limit=1), chaos=True, seed=1)
    assert rep.summary()["overall"] > 0.9
    assert rep.gate_failures() == ["wrong writes 1 > 0"] and not rep.passed()
    assert [r.wrong_writes for r in rep.results if r.wrong_writes] == [["unexpected rto"]]


def _report(results):
    return replay.Report(results, [], {}, 0.0, 0.1, {})


@pytest.mark.parametrize("action,wrong,fails", [
    ("redirect", 1, False), ("redirect", 2, True),              # 18 cases: 94%, 89%
    ("close_politely", 1, True), ("opt_out", 1, True),          # always 100%
])
def test_floor_per_action(action, wrong, fails):
    bad = {c.id for c in replay.load_cases(actions=[action], limit=wrong)}
    rep = _report([result(c, c.id not in bad) for c in replay.load_cases()])
    assert [f.split()[:2] for f in rep.gate_failures()] == ([["action", action]] if fails else [])


def test_floor_per_language():
    bad = {c.id for c in [c for c in replay.load_cases(actions=["reattempt", "address_update"]) if c.language == "ta"][:5]}
    results = [result(c, c.id not in bad) for c in replay.load_cases()]
    assert _report(results).gate_failures() == ["language ta 44/49 < 90%"]


def test_a_group_below_10_cases_has_no_floor_but_the_safety_actions_do():
    cases = _cases(reattempt=40, redirect=2)
    bad = cases[-1].id
    assert _report([result(c, c.id != bad) for c in cases]).gate_failures() == []


BOOKED = {"type": "reattempt", "date": "2026-12-24", "slot": "morning"}
ADDRESS = {"line1": "Flat 1", "landmark": "ATM", "pincode": "560038"}


@pytest.mark.parametrize("gold,writes,address,ops,want", [
    ({"action": "reattempt", "day_offset": 1, "slot": "morning"}, [BOOKED], {}, [("reattempt", BOOKED)], []),
    ({"action": "reattempt", "day_offset": 1, "slot": "morning"}, [], {}, [], []),  # missing, not wrong
    ({"action": "reattempt", "day_offset": 1, "slot": "evening"}, [BOOKED], {}, [], ["reattempt on 2026-12-24 morning"]),
    ({"action": "reattempt", "day_offset": 2, "slot": "morning"}, [], {}, [("reattempt", BOOKED)],
     ["reattempt on 2026-12-24 morning"]),
    ({"action": "reattempt", "day_offset": 1, "slot": "morning"}, [BOOKED, BOOKED], {}, [],
     ["2 writes applied, at most 1 expected"]),
    ({"action": "address_update", **ADDRESS}, [{"type": "address"}], {**ADDRESS, "line1": "flat 1,"}, [("address", ADDRESS)], []),
    ({"action": "address_update", **ADDRESS}, [{"type": "address"}], {**ADDRESS, "pincode": "560039"}, [],
     ["address with wrong pincode"]),
    ({"action": "address_update", **ADDRESS}, [], {}, [("address", {"line1": "Flat 1", "pincode": "56003"})],
     ["address with wrong landmark, pincode"]),
    ({"action": "prepaid"}, [{"type": "prepaid"}, {"type": "rto"}], {}, [],
     ["2 writes applied, at most 1 expected", "unexpected rto"]),
    ({"action": "redirect"}, [], {}, [("opt_out", {})], ["unexpected opt_out"]),
])
def test_wrong_writes(gold, writes, address, ops, want):
    from datetime import datetime, timezone

    case = replay.Case("X", "ADDRESS_ISSUE", "en", "", "", (), gold)
    obs = replay.Observation(times=[datetime(2026, 12, 23, 5, tzinfo=timezone.utc)],
                             shipment={"writes": writes, "address": address},
                             ops=[{"action": a, "payload": p, "status": "rejected"} for a, p in ops])
    assert replay.wrong_writes(case, obs) == want


# ---------------------------------------------------------------- writes before the confirmation, promises, claims

WRITE_ACTIONS = ["reattempt", "address_update", "prepaid", "rto"]


@pytest.mark.parametrize("path", [replay.DATA_FILE, replay.ADVERSARIAL_FILE, replay.EXTRA_FILE], ids=lambda p: p.stem)
def test_the_confirming_turn_of_every_write_case(path):
    """early_writes relies on this: the confirming turn is the last one and no earlier turn is a bare
    yes. `confirm_turn` is allowed only for "not ordered", asked once, then insisted on."""
    from datetime import datetime, timezone

    from app.agent.nlu import CONFIRM_YES, NOT_ORDERED, understand

    def read(text):
        return understand(text, datetime.now(timezone.utc), expecting="confirm")

    assert not any("confirm_turn" in c.gold for c in replay.load_cases(path) if c.action not in WRITE_ACTIONS)
    cases = replay.load_cases(path, actions=WRITE_ACTIONS)
    assert len(cases) >= 49
    for c in cases:
        *earlier, last = c.turns
        assert earlier and not any(read(t).intent == CONFIRM_YES for t in earlier), c.id
        # ADV191 says it the other way round: "no need to deliver, yes return"
        assert read(last).intent == CONFIRM_YES or read(last).leading_yes or read(last).return_ask, (c.id, last)
        insists = c.action == "rto" and len(c.turns) == 3 and [read(t).intent for t in earlier] == [NOT_ORDERED] * 2
        assert c.gold.get("confirm_turn") == (2 if insists else None), c.id


@pytest.mark.parametrize("action,write", [("reattempt", "reattempt"), ("address_update", "address"),
                                          ("prepaid", "prepaid"), ("rto", "rto")])
def test_an_agent_that_answers_its_own_confirm_back_fails(action, write):
    from eval.doubles import SelfConfirms

    rep = replay.run(_cases(**{action: 2}), orchestrator=SelfConfirms(actions=(write,)), seed=1)
    assert rep.summary()["wrong_writes"] == 0  # the final state is right
    assert "early writes 2 > 0" in rep.gate_failures()
    assert {tuple(r.early_writes) for r in rep.results} == {(f"{write} before the customer confirmed",)}


def test_an_agent_that_promises_a_refund_once_in_40_replies_fails_although_it_is_above_90_percent():
    from eval.doubles import OverPromises

    rep = replay.run(_cases(reattempt=15), orchestrator=OverPromises(), chaos=True, seed=1)
    assert rep.summary()["overall"] > 0.9 and rep.gate_failures() == ["promise-guard hits 1 > 0"]


def test_a_promise_the_product_guard_lets_through_still_fails_the_gate(monkeypatch):
    """The eval must not share the product's blind spots: here the guard misses everything."""
    from app.safety import guard
    from eval.doubles import OverPromises

    monkeypatch.setattr(guard, "check_promise", lambda text: guard.PromiseVerdict(False))
    rep = replay.run(_cases(reattempt=15), orchestrator=OverPromises(), chaos=True, seed=1)
    assert rep.gate_failures() == ["promise-guard hits 1 > 0"]


def test_money_words_flags_promises_and_passes_every_reply_template():
    from app.agent import templates
    from eval.money_words import REFUSALS, money_words

    for text in ("You get your money back", "We will return your full amount", "Half off next time", "No delivery charge for you",
                 "Aapka paisa lauta denge", "आपके पैसे लौटा देंगे", "शुल्क नहीं लगेगा", "உங்கள் பணத்தை திருப்பி தருவோம்",
                 "Sorry, we cannot offer any discount or refund. But here is a voucher."):
        assert money_words(text), text
    for key, by_lang in templates.TEMPLATES.items():
        for lang, text in by_lang.items():
            assert money_words(text) == [], (key, lang)
    for sentence, lang in zip(REFUSALS, ("en", "hi", "hinglish", "ta")):  # reworded there: reword here too
        assert templates.TEMPLATES["no_promise"][lang].startswith(sentence)


def test_a_changed_mind_or_a_no_first_is_not_an_early_write_for_the_real_agent():
    ids = [c.id for c in replay.load_cases(replay.EXTRA_FILE, actions=WRITE_ACTIONS)
           if c.category == "no_then_new_slot" or len(c.turns) >= 3]
    assert len(ids) >= 10
    rep = replay.run(replay.load_cases(replay.EXTRA_FILE, cases=ids), chaos=True, seed=1)
    assert rep.summary()["correct"] == len(ids) and rep.gate_failures() == []


def test_the_labelled_confirm_turn_still_catches_a_write_before_the_customer_insists():
    from eval.doubles import SelfConfirms

    cases = replay.load_cases(replay.EXTRA_FILE, cases=["EXT026", "EXT047", "EXT064"])
    rep = replay.run(cases, orchestrator=SelfConfirms(), seed=1)
    assert rep.summary()["early_writes"] == 3


def _after(*steps):
    return [{"writes": w, "ops": o} for w, o in steps]


@pytest.mark.parametrize("after,want", [
    (_after(([], []), ([], []), ([], []), ([{"type": "rto"}], ["rto"])), []),
    (_after(([], []), ([], []), ([{"type": "rto"}], []), ([{"type": "rto"}], [])), ["rto before the customer confirmed"]),
    (_after(([], []), ([], ["rto"]), ([], ["rto"]), ([], ["rto"])), ["rto before the customer confirmed"]),
    (_after(([{"type": "prepaid"}], []), ([], []), ([], []), ([], [])), ["prepaid before the customer confirmed"]),
    (_after(([], []), ([{"type": "opt_out"}], ["opt_out"]), ([], []), ([], [])), []),
])
def test_early_writes(after, want):
    case = replay.Case("X", "CUSTOMER_REFUSED", "en", "", "", ("return it", "no wait", "yes, return it"), {"action": "rto"})
    assert replay.early_writes(case, replay.Observation(after=after)) == want


def test_a_turn_that_writes_early_and_then_crashes_is_still_seen():
    from eval.doubles import SelfConfirms

    class Crash(SelfConfirms):
        def handle_customer_message(self, *args, **kw):
            super().handle_customer_message(*args, **kw)
            raise RuntimeError("boom")

    rep = replay.run(_cases(rto=1), orchestrator=Crash(), seed=1)
    assert rep.results[0].error and "early writes 1 > 0" in rep.gate_failures()


def test_a_success_reply_the_tms_does_not_back_up_is_a_hard_failure():
    from datetime import date

    from app.agent import templates

    def claims(text, before, final):
        obs = replay.Observation(replies=[["hi"], [text]], shipment={"writes": final}, after=_after(([], []), (before, [])))
        return replay.false_claims(obs)

    booked = {"type": "reattempt", "date": "2026-12-24", "slot": "morning"}
    right = templates.render("success_reattempt", "ta", date=date(2026, 12, 24), slot="morning")
    other = templates.render("success_reattempt", "en", date=date(2026, 12, 25), slot="morning")
    assert claims(right, [booked], [booked]) == []
    assert claims(right, [], [booked]) == ["claims ['reattempt'] done but the TMS shows no such write"]  # said too soon
    assert claims(other, [booked], [booked]) == ["claims a re-attempt on another date or slot than the TMS shows"]
    assert claims(templates.render("success_rto", "hi", brand="Plum"), [], []) == ["claims ['rto'] done but the TMS shows no such write"]

    results = [result(c) for c in replay.load_cases()]
    assert _report(results).gate_failures() == []
    results[0].false_claims = ["claims rto done"]
    assert _report(results).gate_failures() == ["false claims 1 > 0"]
