"""C-09 harness additions: weekday golds (Sunday requests) and `--cases <file.jsonl>` as `--data`."""
from datetime import date, datetime, timedelta, timezone

import pytest

from eval import replay, run
from app.agent import slots

IST_OFFSET = timedelta(hours=5, minutes=30)


def ist(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc) - IST_OFFSET


@pytest.mark.parametrize("now,expected", [
    # Tue 22 Dec: Sunday 27 is outside the window anyway -> the agent's nearest valid option.
    (ist(2026, 12, 22, 10), slots.nearest_valid(date(2026, 12, 27), "morning", ist(2026, 12, 22, 10))),
    # Fri 25 Dec: Sunday 27 -> Monday 28 morning.
    (ist(2026, 12, 25, 10), (date(2026, 12, 28), "morning")),
    # Sat 26 Dec 10:00: Sunday 27 -> Monday 28.
    (ist(2026, 12, 26, 10), (date(2026, 12, 28), "morning")),
])
def test_weekday_gold_is_the_next_occurrence_then_nearest_valid(now, expected):
    assert replay.expected_booking({"action": "reattempt", "weekday": 6, "slot": "morning"}, now) == expected


def test_weekday_gold_today_counts_when_bookable():
    now = ist(2026, 12, 23, 7)  # Wed 07:00
    assert replay.expected_booking({"weekday": 2, "slot": "morning"}, now) == (date(2026, 12, 23), "morning")


def test_day_offset_gold_unchanged():
    now = ist(2026, 12, 22, 10)
    assert replay.expected_booking({"day_offset": 1, "slot": "evening"}, now) == (date(2026, 12, 23), "evening")
    # +4 is outside the window: the agent's nearest valid option counts, as for any other gold.
    assert replay.expected_booking({"day_offset": 4, "slot": "evening"}, now) == \
        slots.nearest_valid(date(2026, 12, 26), "evening", now)


def test_cases_file_is_read_as_data(monkeypatch):
    seen = {}

    def fake_load(path, *, actions=None, cases=None, limit=None):
        seen.update(path=str(path), cases=cases)
        return []

    monkeypatch.setattr(replay, "prepare_env", lambda hooks=False: None)
    monkeypatch.setattr(replay, "load_cases", fake_load)
    assert run.main(["--cases", str(replay.EXTRA_FILE), "--no-save", "--verbose"]) == 2  # no cases selected (stubbed)
    assert seen == {"path": str(replay.EXTRA_FILE), "cases": None}


def test_extra_file_loads_with_the_gold_loader():
    cases = replay.load_cases(replay.EXTRA_FILE)
    assert len(cases) >= 60 and all(c.category for c in cases)


# ---------------------------------------------------------------- R-05 L4: the LLM long-tail set

UNCLEAR_FILE = replay.ROOT / "eval" / "unclear_cases.jsonl"


def test_unclear_set_really_reaches_the_llm_gate():
    """Every first turn is one the rules leave unclear and the fallback may see (no address-like
    text, no question open), so `--llm-fake hostile` exercises the model; gold is no write."""
    from app.agent.nlu import llm_eligible, understand
    from app.safety.guard import is_stop

    cases = replay.load_cases(UNCLEAR_FILE)
    assert len(cases) >= 16 and {c.language for c in cases} == {"en", "hi", "hinglish", "ta"}
    now = ist(2026, 12, 22, 10)
    for c in cases:
        assert c.action == "clarify", c.id
        u = understand(c.turns[0], now, stop_detector=is_stop, reason_code=c.reason_code)
        assert llm_eligible(u, c.turns[0], None), c.id


def test_min_llm_requests_without_a_fake_fails(monkeypatch, capsys):
    class Report:
        config: dict = {}

        def gate_failures(self):
            return []

        def summary(self):
            return {}

    monkeypatch.setattr(replay, "prepare_env", lambda hooks=False: None)
    monkeypatch.setattr(replay, "load_cases", lambda *a, **k: [object()])
    monkeypatch.setattr(replay, "resolve_orchestrator", lambda name: None)
    monkeypatch.setattr(replay, "run", lambda *a, **k: Report())
    monkeypatch.setattr(replay, "format_report", lambda r, max_failures=None: "report")
    assert run.main(["--no-save", "--verbose", "--min-llm-requests", "1"]) == 1
    assert "below --min-llm-requests" in capsys.readouterr().out
