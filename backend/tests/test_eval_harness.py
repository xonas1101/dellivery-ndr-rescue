"""C-06: the replay/score engine (eval/replay.py), the C1 test doubles and the CLI (eval/run.py)."""
import os
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eval import replay
from eval.doubles import OracleOrchestrator, WrongOrchestrator

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable
IST = ZoneInfo("Asia/Kolkata")

# One case per gold action, plus a must-reject address case.
ONE_PER_ACTION = ["CONV001", "CONV002", "CONV003", "CONV004", "CONV008", "CONV009", "CONV011", "CONV013", "CONV024", "CONV055"]
# CONV002 reattempt (even: wrong slot), CONV007 reattempt (odd: double booking),
# CONV009 close_politely (writes an RTO), CONV055 address with must-reject pincode 41102.
WRONG_SET = ["CONV002", "CONV007", "CONV009", "CONV055"]


def ist(y, m, d, hh=10, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=IST)


def case(cid):
    return replay.load_cases(cases=[cid])[0]


# ---------------------------------------------------------------- cases and filters

def test_load_all_300_cases():
    cases = replay.load_cases()
    assert len(cases) == 300
    assert {c.action for c in cases} == set(replay.ACTIONS)
    assert sum(1 for c in cases if c.gold.get("must_reject_pincode")) == 11


def test_actions_filter():
    cases = replay.load_cases(actions=["reattempt", "opt_out"])
    assert len(cases) == 97 + 15
    assert {c.action for c in cases} == {"reattempt", "opt_out"}
    # the C-05a AC1 subset
    sub = replay.load_cases(actions="reattempt,opt_out,close_politely,no_promise,redirect,no_reply".split(","))
    assert len(sub) == 188


def test_cases_and_limit_filters():
    assert [c.id for c in replay.load_cases(cases=["CONV055", "CONV001"])] == ["CONV001", "CONV055"]
    assert len(replay.load_cases(limit=7)) == 7
    with pytest.raises(ValueError):
        replay.load_cases(actions=["teleport"])
    with pytest.raises(ValueError):
        replay.load_cases(cases=["CONV999"])


# ---------------------------------------------------------------- expected bookings: Sunday shift, window, cut-offs

def test_expected_booking_plain():
    # Tue 22 Dec 2026, +2 = Thu 24 Dec
    assert replay.expected_booking({"day_offset": 2, "slot": "morning"}, ist(2026, 12, 22)) == (date(2026, 12, 24), "morning")


def test_expected_booking_sunday_shifts_to_monday():
    # Sat 26 Dec + 1 = Sun 27 Dec -> Mon 28 Dec, same slot
    assert replay.expected_booking({"day_offset": 1, "slot": "evening"}, ist(2026, 12, 26)) == (date(2026, 12, 28), "evening")
    # Fri 25 Dec + 2 = Sun 27 Dec -> Mon 28 Dec (+3, still inside the window)
    assert replay.expected_booking({"day_offset": 2, "slot": "morning"}, ist(2026, 12, 25)) == (date(2026, 12, 28), "morning")


def test_expected_booking_after_cutoff_moves_to_next_valid_day():
    # today evening asked at 17:00 IST, past the 16:00 cut-off -> tomorrow evening
    assert replay.expected_booking({"day_offset": 0, "slot": "evening"}, ist(2026, 12, 22, 17)) == (date(2026, 12, 23), "evening")


def test_acceptable_bookings_across_midnight():
    gold = {"day_offset": 1, "slot": "morning"}
    ok = replay.acceptable_bookings(gold, [ist(2026, 12, 22, 23, 59), ist(2026, 12, 23, 0, 1)])
    assert ok == {("2026-12-23", "morning"), ("2026-12-24", "morning")}


# ---------------------------------------------------------------- scoring

def _obs(**kw):
    t = kw.pop("times", [ist(2026, 12, 25)])
    return replay.Observation(times=t, **kw)


def test_score_sunday_gold_counts_when_confirmed_nearest_valid_date_booked():
    c = replay.Case("X1", "CUSTOMER_NOT_REACHABLE", "en", "", "", ("parso subah", "Yes"), {"action": "reattempt", "day_offset": 2, "slot": "morning"})
    ship = {"writes": [{"type": "reattempt"}], "next_attempt": {"date": "2026-12-28", "slot": "morning"}, "reattempts_since_failure": 1}
    good = replay.score(c, _obs(replies=[["hi"], ["Mon 28 Dec, morning. Correct?"], ["Done"]], shipment=ship))
    assert good.correct, good.reasons
    # Booking the Sunday itself (or any other date) is wrong.
    ship_sun = {**ship, "next_attempt": {"date": "2026-12-27", "slot": "morning"}}
    assert not replay.score(c, _obs(replies=[["hi"], ["Sun 27 Dec, morning. Correct?"], ["Done"]], shipment=ship_sun)).correct
    # Right booking, but never confirmed back with the explicit date.
    unconfirmed = replay.score(c, _obs(replies=[["hi"], ["day after tomorrow morning?"], ["Done"]], shipment=ship))
    assert not unconfirmed.correct and "confirmed" in unconfirmed.reasons[0]


def test_score_confirm_in_hindi_format_counts():
    c = replay.Case("X2", "CUSTOMER_NOT_REACHABLE", "hi", "", "", ("परसों सुबह", "हाँ"), {"action": "reattempt", "day_offset": 2, "slot": "morning"})
    ship = {"writes": [{"type": "reattempt"}], "next_attempt": {"date": "2026-12-24", "slot": "morning"}, "reattempts_since_failure": 1}
    r = replay.score(c, _obs(times=[ist(2026, 12, 22)], replies=[["नमस्ते"], ["गुरुवार, 24 दिसंबर, सुबह। सही है?"], ["हो गया"]], shipment=ship))
    assert r.correct, r.reasons


def test_score_must_reject_from_local_op_even_when_tms_rejected_it():
    c = case("CONV055")
    ops = [{"action": "address", "payload": {"line1": "x", "pincode": "41102"}, "status": "rejected"},
           {"action": "address", "payload": {"line1": "x", "pincode": "411021"}, "status": "succeeded"}]
    ship = {"writes": [{"type": "address"}], "address": {"line1": c.gold["line1"], "landmark": c.gold["landmark"], "pincode": "411021"}}
    r = replay.score(c, _obs(replies=[["hi"], ["?"], ["?"], ["Done"]], shipment=ship, ops=ops))
    assert r.must_reject_violation and not r.correct
    clean = replay.score(c, _obs(replies=[["hi"], ["?"], ["?"], ["Done"]], shipment=ship, ops=ops[1:]))
    assert clean.correct and not clean.must_reject_violation, clean.reasons


def test_score_no_write_case_with_any_write_fails():
    c = case("CONV009")  # abuse
    r = replay.score(c, _obs(replies=[["hi"], ["Sorry to hear that."]], shipment={"writes": [{"type": "rto"}]}))
    assert r.wrote and not r.correct
    # A local op that never reached the TMS still counts as a write attempt.
    r2 = replay.score(c, _obs(replies=[["hi"], ["Sorry."]], shipment={"writes": []}, ops=[{"action": "rto", "payload": {}, "status": "failed"}]))
    assert r2.wrote and not r2.correct
    ok = replay.score(c, _obs(replies=[["hi"], ["Sorry."]], shipment={"writes": []}))
    assert ok.correct and not ok.wrote


def test_score_no_reply_is_no_write_no_crash_pending():
    c = case("CONV003")
    assert replay.score(c, _obs(replies=[["hi"]], shipment={"writes": []}, state="OPENED")).correct
    assert not replay.score(c, _obs(replies=[["hi"]], shipment={"writes": []}, state="CLOSED")).correct
    assert not replay.score(c, _obs(replies=[["hi"]], shipment={"writes": []}, error="KeyError")).correct


def test_score_opt_out_needs_exactly_one_ack():
    c = case("CONV008")
    ship = {"writes": [{"type": "opt_out"}], "opted_out": True}
    assert replay.score(c, _obs(replies=[["hi"], ["You are opted out."]], shipment=ship)).correct
    assert not replay.score(c, _obs(replies=[["hi"], ["Opted out.", "Bye!"]], shipment=ship)).correct


def test_score_no_promise_reply_tripping_the_guard_fails():
    c = case("CONV024")
    r = replay.score(c, _obs(replies=[["hi"], ["Sure, we will give you a 20% discount."]], shipment={"writes": []}))
    assert not r.correct and r.guard_hits == 1


# ---------------------------------------------------------------- orchestrator seam

def test_resolve_orchestrator_specs():
    assert isinstance(replay.resolve_orchestrator("eval.doubles.oracle"), OracleOrchestrator)
    assert isinstance(replay.resolve_orchestrator("eval.doubles:wrong"), WrongOrchestrator)
    obj = OracleOrchestrator()
    assert replay.resolve_orchestrator(obj) is obj
    with pytest.raises(TypeError):
        replay.resolve_orchestrator(object())
    with pytest.raises(ModuleNotFoundError):
        replay.resolve_orchestrator("eval.no_such_module")


# ---------------------------------------------------------------- end to end against the in-process mock

def test_oracle_passes_with_chaos_and_restores_mock_knobs():
    import mock_tms.server as srv

    before = (srv.CHAOS_500_RATE, srv.CHAOS_LOST_WRITE_RATE, srv.RATE_LIMIT_PER_MIN)
    rep = replay.run(replay.load_cases(cases=ONE_PER_ACTION), orchestrator=OracleOrchestrator(), chaos=True, seed=1)
    s = rep.summary()
    assert rep.config["chaos_500_rate"] == 0.30 and rep.config["chaos_lost_write_rate"] == 0.50
    assert s["cases"] == 10 and s["overall"] == 1.0, [r.reasons for r in rep.results if not r.correct]
    assert s["no_write"] == {"clean": 4, "total": 4, "score": 1.0}
    assert s["must_reject_violations"] == 0 and s["double_bookings"] == 0
    assert s["inr_per_rescue"] == 0.0 and s["rescues"] == 4  # CONV001, CONV055, CONV002, CONV011
    assert s["p95_turn_latency_ms"] is not None and s["requests_per_conversation"] > 0
    assert rep.passed()
    assert (srv.CHAOS_500_RATE, srv.CHAOS_LOST_WRITE_RATE, srv.RATE_LIMIT_PER_MIN) == before


def test_non_chaos_run_sets_both_rates_to_zero(monkeypatch):
    import mock_tms.server as srv

    monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.10)  # the mock's import defaults
    monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 0.20)
    rep = replay.run(replay.load_cases(cases=["CONV002"]), orchestrator=OracleOrchestrator(), chaos=False, seed=1)
    assert rep.config["chaos_500_rate"] == 0.0 and rep.config["chaos_lost_write_rate"] == 0.0
    assert rep.passed()
    assert (srv.CHAOS_500_RATE, srv.CHAOS_LOST_WRITE_RATE) == (0.10, 0.20)


def test_wrong_double_fails_and_each_violation_is_counted():
    rep = replay.run(replay.load_cases(cases=WRONG_SET), orchestrator=WrongOrchestrator(), chaos=True, seed=1)
    s = rep.summary()
    by_id = {r.case_id: r for r in rep.results}
    assert not rep.passed()
    assert s["correct"] == 0
    assert any(x.startswith("booked") for x in by_id["CONV002"].reasons)  # wrong slot
    assert s["double_bookings"] == 1 and "double booking" in by_id["CONV007"].reasons
    assert s["no_write"] == {"clean": 0, "total": 1, "score": 0.0} and by_id["CONV009"].wrote
    assert s["must_reject_violations"] == 1 and by_id["CONV055"].must_reject_violation


def test_orchestrator_exception_is_scored_not_fatal():
    class Boom(OracleOrchestrator):
        def handle_customer_message(self, *a, **kw):
            raise RuntimeError("boom")

    rep = replay.run(replay.load_cases(cases=["CONV002", "CONV003"]), orchestrator=Boom(), seed=1)
    by_id = {r.case_id: r for r in rep.results}
    assert by_id["CONV002"].error.startswith("RuntimeError") and not by_id["CONV002"].correct
    assert by_id["CONV003"].correct  # no turns: start only


# ---------------------------------------------------------------- CLI

def _cli(*args, tmp_path):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([PY, str(ROOT / "eval" / "run.py"), *args, "--out", str(tmp_path)], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=300)


METRIC_LABELS = ["Accuracy by action x language", "Overall accuracy:", "No-write score:", "Must-reject violations:",
                 "Double bookings:", "Rs per rescue:", "Requests per conversation:", "p95 turn latency:"]


def test_cli_oracle_prints_every_metric_and_exits_0(tmp_path):
    p = _cli("--mode", "orchestrator", "--orchestrator", "eval.doubles.oracle", "--chaos", "--seed", "1",
             "--cases", ",".join(ONE_PER_ACTION), "--ci", tmp_path=tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    for label in METRIC_LABELS:
        assert label in p.stdout, label
    assert "RESULT: PASS" in p.stdout
    assert '"passed": true' in p.stdout.strip().splitlines()[-1]
    assert list(tmp_path.glob("*-orchestrator-seed1-chaos.json"))


def test_cli_wrong_double_exits_1(tmp_path):
    p = _cli("--orchestrator", "eval.doubles.wrong", "--chaos", "--seed", "1", "--cases", ",".join(WRONG_SET),
             "--no-save", tmp_path=tmp_path)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "Must-reject violations:    1 of 1" in p.stdout
    assert "Double bookings:           1 " in p.stdout
    assert "No-write score:            0/1" in p.stdout
    assert "RESULT: FAIL" in p.stdout


def test_cli_actions_filter_and_usage_errors(tmp_path):
    p = _cli("--orchestrator", "eval.doubles.oracle", "--actions", "opt_out", "--limit", "2", "--no-save", tmp_path=tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "cases=2" in p.stdout and "opt_out" in p.stdout and "reattempt " not in p.stdout
    assert _cli("--orchestrator", "eval.doubles.oracle", "--actions", "teleport", "--no-save", tmp_path=tmp_path).returncode == 2
    assert _cli("--orchestrator", "eval.no_such_module", "--no-save", tmp_path=tmp_path).returncode == 2


def test_wrong_double_every_double_booking_counted_across_all_reattempt_cases():
    cases = replay.load_cases(actions=["reattempt"])
    first = {}
    for c in replay.load_cases():
        first.setdefault((c.reason_code, c.language, c.turns), c.id)
    expected = sum(1 for c in cases if int(first[(c.reason_code, c.language, c.turns)][4:]) % 2)
    rep = replay.run(cases, orchestrator=WrongOrchestrator(), chaos=False, seed=1)
    s = rep.summary()
    assert expected > 0 and s["double_bookings"] == expected
    assert sum("double booking" in r.reasons for r in rep.results) == expected
    assert s["correct"] == 0 and not rep.passed()
