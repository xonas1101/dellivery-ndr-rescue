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
    """30 wrong of 64 extra cases is still 92% of all 364 cases: the extra set is gated on its own."""
    wrong = set(sorted(EXTRA_IDS)[:30])
    monkeypatch.setattr(replay, "run", fake_run({}, wrong))
    assert run.main(["--ci", "--no-save", "--verbose"]) == 1
    line = last_json(capsys)
    assert line["overall"] >= 0.9 and line["passed"] is False and line["sets"]["extra"] < 0.9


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
