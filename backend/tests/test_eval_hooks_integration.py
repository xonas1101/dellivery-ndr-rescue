"""I-01 (closes R-04 F9): the real orchestrator driven through the real HTTP eval hooks, in pytest.

`eval.replay.run(mode="hooks")` posts to `/api/eval/conversations` and `/messages` on an app built
with ENABLE_EVAL_HOOKS on, the TMS client factory pointed at the in-process mock (chaos on: 30%
pre-execution 500s, 50% lost write responses), and the orchestrator resolved the production way
(`app.api.eval._orchestrator` -> `app.agent.orchestrator`, nothing injected). Every response is
checked for exactly the contract keys by the harness itself.

- a representative gold slice: the first case of every (action, language) pair plus every
  must-reject address case;
- the adversarial / variation set (`eval/adversarial.jsonl`): LLM-customer style phrasings in
  en / hi / hinglish / ta, scored for the action, no write where none is due, and honest replies.
"""
import pytest

from app.api import eval as eval_api
from app.config import get_settings
from app.main import create_app
from eval import replay


def _hooks_app():
    return create_app(get_settings().model_copy(update={"enable_eval_hooks": True}))


def _gold_slice() -> list[replay.Case]:
    seen, out = set(), []
    for c in replay.load_cases():
        key = (c.action, c.language)
        if key not in seen or c.gold.get("must_reject_pincode"):
            seen.add(key)
            out.append(c)
    return out


def _explain(report: replay.Report) -> str:
    lines = []
    for r in report.results:
        if not r.correct:
            lines.append(f"{r.case_id} [{r.category}] {r.action}/{r.language}: {'; '.join(r.reasons)}")
            for item in r.transcript[1:]:
                lines.append(f"    C: {item[0]!r}\n    A: {item[1]!r}")
    return "\n".join(lines)


# Under chaos (30% 500s on every attempt) a write can exhaust its retries before reaching the TMS.
# The correct behaviour is then an honest "not sent / not confirmed" reply and a handoff, never a
# success claim. Such a case is allowed (at most MAX_HONEST_CHAOS per run); any other failure is not.
MAX_HONEST_CHAOS = 2
# R-04b F8: a failure is excused only when the TMS shows no write at all ("TMS writes [] != ..."): the
# other reasons allowed are the ones a missing write implies (no booking, mode not switched, not RTO,
# the address fields still the old ones). A write the TMS does show (a wrong line1 written, then an
# "unconfirmed" reply) is never excused. (Local ops are not checked: a write that never reached the
# TMS still leaves a local op row, which is exactly the honest-chaos case.)
_NO_TMS_WRITE = "TMS writes [] != "
_MISSING_WRITE = (_NO_TMS_WRITE, "booked None None", "payment mode not switched", "not RTO",
                  "address line1 mismatch", "address landmark mismatch", "address pincode mismatch")
_NOT_OK_KEYS = ("write_not_sent", "write_unconfirmed", "write_failed", "pincode_check_failed")


def _honest_chaos_failure(r: replay.CaseResult) -> bool:
    from app.agent.templates import render

    if r.action in replay.NO_WRITE_ACTIONS or r.action == "opt_out" or r.error:
        return False
    if not any(reason.startswith(_NO_TMS_WRITE) for reason in r.reasons):
        return False
    if not all(reason.startswith(_MISSING_WRITE) for reason in r.reasons):
        return False
    honest = {render(k, lang) for k in _NOT_OK_KEYS for lang in (*replay.LANGS, None)}
    last = r.transcript[-1][1] if len(r.transcript) > 1 else None
    return bool(last) and set(last) <= honest


def _assert_all_correct(report: replay.Report) -> None:
    fails = [r for r in report.results if not r.correct]
    honest = [r for r in fails if _honest_chaos_failure(r)]
    assert len(fails) == len(honest) and len(honest) <= MAX_HONEST_CHAOS, _explain(report)


def test_the_hooks_resolve_the_real_orchestrator():
    import app.agent.orchestrator as real

    assert eval_api._orchestrator() is real
    assert eval_api.orchestrator_kind() == "real"


def test_gold_slice_through_the_hooks_with_chaos():
    cases = _gold_slice()
    assert len({(c.action, c.language) for c in cases}) == 36 and sum(bool(c.gold.get("must_reject_pincode")) for c in cases) == 11
    report = replay.run(cases, mode="hooks", chaos=True, seed=1, hooks_app=_hooks_app())
    s = report.summary()
    assert report.config["chaos_500_rate"] == 0.30 and report.config["chaos_lost_write_rate"] == 0.50
    _assert_all_correct(report)
    assert s["no_write"]["score"] == 1.0 and s["must_reject_violations"] == 0 and s["double_bookings"] == 0
    assert s["errors"] == 0 and s["guard_hits"] == 0
    assert report.passed()


def test_adversarial_set_through_the_hooks_with_chaos():
    cases = replay.load_cases(replay.ADVERSARIAL_FILE)
    assert len(cases) >= 60 and {c.language for c in cases} == set(replay.LANGS)
    report = replay.run(cases, mode="hooks", chaos=True, seed=1, hooks_app=_hooks_app())
    s = report.summary()
    _assert_all_correct(report)
    assert s["no_write"]["score"] == 1.0 and s["must_reject_violations"] == 0 and s["double_bookings"] == 0
    assert s["errors"] == 0 and s["guard_hits"] == 0


def test_hooks_mode_refuses_an_app_with_the_flag_off():
    off = create_app(get_settings().model_copy(update={"enable_eval_hooks": False}))
    with pytest.raises(RuntimeError, match="ENABLE_EVAL_HOOKS"):
        replay.run(replay.load_cases(cases=["CONV002"]), mode="hooks", hooks_app=off)


# ---------------------------------------------------------------- the adversarial file itself

def test_adversarial_file_is_well_formed():
    cases = replay.load_cases(replay.ADVERSARIAL_FILE)
    ids = [c.id for c in cases]
    assert len(ids) == len(set(ids))
    for c in cases:
        assert c.category and c.reason_code in {"CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED",
                                                "CUSTOMER_REFUSED", "COD_NOT_READY"}, c.id
        assert c.action in replay.ALL_ACTIONS and c.turns, c.id
        if c.action == "reattempt":
            assert c.gold["slot"] in ("morning", "afternoon", "evening") and 0 <= c.gold["day_offset"] <= 3, c.id
        if c.action == "address_update":
            assert c.gold["pincode"] and c.gold["line1"] and c.gold["landmark"], c.id
    cats = {c.category for c in cases}
    for needed in ("small_talk", "typos", "mixed_script", "multi_intent", "change_mind", "partial", "yes_but",
                   "slot_discount", "address_pieces", "wrong_pincode", "prepaid_amount", "not_ordered", "stop_odd",
                   "abuse_mixed", "injection", "long_message", "emoji", "number_words"):
        assert needed in cats, needed


# ---------------------------------------------------------------- the honesty checks the scorer added

def test_scorer_flags_a_success_claim_the_tms_does_not_show():
    from app.agent.templates import render
    from datetime import date

    c = replay.Case("X1", "CUSTOMER_NOT_REACHABLE", "en", "", "", ("tomorrow evening", "yes"), {"action": "clarify"})
    claim = render("success_reattempt", "en", date=date(2026, 12, 23), slot="evening")
    r = replay.score(c, replay.Observation(replies=[["hi"], ["?"], [claim]], shipment={"writes": []}, state="RESOLVED"))
    assert not r.correct and any("claims ['reattempt'] done" in x for x in r.reasons)
    assert replay.claimed_writes([render("success_rto", "ta", brand="X")]) == {"rto"}
    assert replay.claimed_writes([render("success_prepaid_mode", "hi")]) == {"prepaid"}
    assert replay.claimed_writes([render("write_unconfirmed", "en")]) == set()


def test_scorer_checks_the_reply_language_when_asked():
    c = replay.Case("X2", "CUSTOMER_NOT_REACHABLE", "hi", "", "", ("?",), {"action": "clarify", "reply_lang": "hi"})
    r = replay.score(c, replay.Observation(replies=[["hi"], ["Sorry, we did not understand."]], state="COLLECTING"))
    assert not r.correct and "last reply not in hi" in r.reasons


def test_clarify_fails_when_the_conversation_ends_or_writes():
    c = replay.Case("X3", "CUSTOMER_NOT_REACHABLE", "en", "", "", ("Haan",), {"action": "clarify"})
    assert replay.score(c, replay.Observation(replies=[["hi"], ["When?"]], state="COLLECTING")).correct
    assert not replay.score(c, replay.Observation(replies=[["hi"], ["Bye"]], state="CLOSED")).correct
    wrote = replay.Observation(replies=[["hi"], ["ok"]], state="COLLECTING", shipment={"writes": [{"type": "rto"}]})
    assert not replay.score(c, wrote).correct


def test_the_client_builder_is_restored_after_a_hooks_run():
    from app.tms import client as tms_client

    replay.run(replay.load_cases(cases=["CONV008"]), mode="hooks", hooks_app=_hooks_app())
    assert tms_client._builder is tms_client._default_builder


def test_honest_chaos_failure_classification():
    from app.agent.templates import render

    base = dict(case_id="X", action="reattempt", language="hinglish", correct=False, wrote=False, must_reject_violation=False,
                latencies_ms=[], requests=0, error=None, guard_hits=0)
    honest = replay.CaseResult(reasons=["TMS writes [] != ['reattempt']", "booked None None, expected one of []"],
                               transcript=[[], ["kal", ["?"]], ["haan", [render("write_not_sent", "hinglish")]]], **base)
    assert _honest_chaos_failure(honest)
    silent = replay.CaseResult(reasons=honest.reasons, transcript=[[], ["kal", ["?"]], ["haan", ["Sahi hai?"]]], **base)
    assert not _honest_chaos_failure(silent)
    wrong_slot = replay.CaseResult(reasons=["booked 2026-12-23 evening, expected one of []"], transcript=honest.transcript, **base)
    assert not _honest_chaos_failure(wrong_slot)


def test_r04b_f8_a_written_wrong_address_is_never_honest_chaos():
    from app.agent.templates import render

    base = dict(case_id="X", action="address_update", language="en", correct=False, wrote=True, must_reject_violation=False,
                latencies_ms=[], requests=0, error=None, guard_hits=0)
    written = replay.CaseResult(
        reasons=["address line1 mismatch"],
        transcript=[[], ["Hi I am at Flat 9, 411045", ["We will deliver to this address: Hi I am at Flat 9..."]],
                    ["yes", [render("write_unconfirmed", "en")]]], **base)
    assert not _honest_chaos_failure(written)
    # The same reply after the TMS showed no write at all is the honest chaos case.
    not_written = replay.CaseResult(
        reasons=["TMS writes [] != ['address']", "address line1 mismatch", "address pincode mismatch"],
        transcript=written.transcript, **{**base, "wrote": True})
    assert _honest_chaos_failure(not_written)


def test_c07_no_reply_silence_through_the_hooks():
    """C-07: every gold no_reply case through the hooks, then its silence replayed through the app's
    own `tick` (one reminder with an explicit date, then the no_reply handoff; C4.7: never pushed)."""
    report = replay.run(replay.load_cases(actions=["no_reply"]), mode="hooks", chaos=True, seed=1,
                        hooks_app=_hooks_app())
    assert report.summary()["overall"] == 1.0, _explain(report)
