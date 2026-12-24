"""The background jobs must let the hosted database sleep, without losing work (app.idle)."""
from fastapi.testclient import TestClient

from app import main
from app.config import Settings
from app.idle import IdleGate


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def _gate():
    c = Clock()
    return IdleGate(7200, 3600, clock=c), c


def test_runs_every_time_while_active_then_once_per_idle_interval():
    gate, c = _gate()
    for _ in range(3):
        assert gate.due("retry")
        c.t += 30
    c.t += 7200
    assert gate.due("retry")  # the last run is over an hour old
    c.t += 30
    assert not gate.due("retry")
    c.t += 3600
    assert gate.due("retry")


def test_a_quiet_day_needs_few_database_wakeups():
    gate, c = _gate()
    c.t += 7200
    runs = 0
    for _ in range(24 * 120):  # one day at the retry job's 30 s
        runs += gate.due("retry")
        c.t += 30
    assert runs <= 25


def test_activity_resumes_the_normal_pace_and_jobs_are_counted_apart():
    gate, c = _gate()
    c.t += 8000
    assert gate.due("retry") and gate.due("tick")
    c.t += 30
    assert not gate.due("retry") and not gate.due("tick")
    gate.touch()
    assert gate.due("retry") and gate.due("tick")


def test_active_window_covers_the_reminder_and_the_handoff():
    s = Settings(_env_file=None)
    assert s.job_active_window_s > 2 * 60 * s.reminder_after_min


def test_an_idle_job_does_not_open_a_session(monkeypatch):
    gate, c = _gate()
    opened = []

    def session_scope():
        opened.append(1)
        raise RuntimeError("stop here")

    monkeypatch.setattr(main, "session_scope", session_scope)
    cfg = Settings(_env_file=None)
    jobs = [main._make_retry_job(cfg, gate), main._make_tick_job(cfg, gate)]
    c.t += 8000
    for job in jobs + jobs:
        job()
    assert len(opened) == 2


def test_only_authorised_api_writes_count_as_activity():
    cfg = Settings(_env_file=None, database_url="sqlite://", enable_eval_hooks=True,
                   console_user="u", console_password="a-long-password")
    app = main.create_app(cfg)
    seen = []
    app.state.idle_gate.touch = lambda: seen.append(1)
    client = TestClient(app, raise_server_exceptions=False)  # no lifespan: no scheduler
    client.get("/health")
    client.get("/console/")
    client.post("/api/console/conversations/x/takeover", json={})  # no credentials
    assert seen == []
    client.post("/api/eval/conversations", json={})
    assert seen == [1]
