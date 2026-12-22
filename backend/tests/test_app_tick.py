"""B-10 addition: the scheduler's "tick" job (orchestrator.tick, C-07; CONTRACTS C3.9, C3.11)."""
import logging

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import _make_tick_job, create_app, register_jobs, tick_active


def _cfg(**kw) -> Settings:
    base = dict(_env_file=None, tms_api_key="", poll_enabled=False, enable_eval_hooks=False, autostart_enabled=False,
                webhook_secret="")
    base.update(kw)
    return Settings(**base)


@pytest.mark.parametrize("kw,expected", [
    ({}, False),
    ({"tms_api_key": "k"}, False),  # a key alone starts no scheduler thread
    ({"enable_eval_hooks": True}, True),  # eval conversations: no POLL_ENABLED needed
    ({"tms_api_key": "k", "poll_enabled": True}, True),
    ({"tms_api_key": "k", "autostart_enabled": True, "webhook_secret": "w" * 16}, True),
])
def test_tick_job_registered_whenever_the_scheduler_runs(kw, expected):
    cfg = _cfg(**kw, tick_interval_s=45)
    sched = BackgroundScheduler()
    register_jobs(sched, cfg)
    job = sched.get_job("tick")
    assert (job is not None) is expected is tick_active(cfg)
    assert (job is not None) == bool(sched.get_jobs())  # never the only reason the scheduler starts, never missing
    if job is not None:
        assert job.trigger.interval.total_seconds() == 45
        assert job.max_instances == 1 and job.coalesce is True


def test_tick_interval_default():
    assert Settings(_env_file=None).tick_interval_s == 60


def test_tick_job_calls_orchestrator_tick(monkeypatch):
    from app.agent import orchestrator

    calls = []

    def fake_tick(session, *, now=None):
        calls.append(session)
        return 2

    monkeypatch.setattr(orchestrator, "tick", fake_tick)
    _make_tick_job(_cfg())()
    assert len(calls) == 1


def test_tick_job_logs_an_error_id_and_never_raises(monkeypatch, caplog):
    from app.agent import orchestrator

    def boom(session, *, now=None):
        raise RuntimeError("customer text 9876543210")

    monkeypatch.setattr(orchestrator, "tick", boom)
    with caplog.at_level(logging.ERROR, logger="app"):
        _make_tick_job(_cfg())()
    assert "tick job failed error_id=" in caplog.text and "type=RuntimeError" in caplog.text
    assert "9876543210" not in caplog.text


def test_health_reports_tick():
    for flag in (False, True):
        with TestClient(create_app(_cfg(enable_eval_hooks=flag))) as c:
            assert c.get("/health").json()["tick"] is flag
