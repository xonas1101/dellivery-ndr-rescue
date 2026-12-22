"""B-06a: pre-deploy switches. Host polling is off unless POLL_ENABLED and a key are both
set (D1(e), R-00 F5); the webhook router exists only with WEBHOOK_SECRET (R-00 F16);
scheduler job errors are logged by type name only; the PII log filter is installed."""
import logging

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import _make_poll_job, create_app, poll_active
from app.safety.pii import PiiLogFilter

KEY = "test-key-not-real-0123456789"


def _cfg(**kw) -> Settings:
    kw.setdefault("poll_interval_s", 3600)  # never fires during a test
    return Settings(_env_file=None, **kw)


def _poll_job(app):
    return app.state.scheduler.get_job("poll")


def test_defaults_poll_off_webhook_off(monkeypatch):
    for name in ("POLL_ENABLED", "WEBHOOK_SECRET", "PHONE_HMAC_SECRET", "OPS_CONTACT"):
        monkeypatch.delenv(name, raising=False)
    cfg = Settings(_env_file=None)
    assert cfg.poll_enabled is False
    assert cfg.webhook_secret == ""
    assert cfg.phone_hmac_secret == ""
    assert cfg.ops_contact and not any(ch.isdigit() for ch in cfg.ops_contact)  # no invented number


def test_env_names_are_read(monkeypatch):
    monkeypatch.setenv("POLL_ENABLED", "true")
    monkeypatch.setenv("WEBHOOK_SECRET", "w-secret")
    monkeypatch.setenv("PHONE_HMAC_SECRET", "h-secret")
    monkeypatch.setenv("OPS_CONTACT", "ops desk")
    cfg = Settings(_env_file=None)
    assert (cfg.poll_enabled, cfg.webhook_secret, cfg.phone_hmac_secret, cfg.ops_contact) == (
        True, "w-secret", "h-secret", "ops desk")


@pytest.mark.parametrize(
    "key, enabled, expected",
    [("", False, False), (KEY, False, False), ("", True, False), (KEY, True, True)],
)
def test_poll_job_only_with_flag_and_key(key, enabled, expected):
    app = create_app(_cfg(tms_api_key=key, poll_enabled=enabled))
    with TestClient(app) as c:
        assert (_poll_job(app) is not None) is expected
        body = c.get("/health").json()
        assert body["poll"] is expected
        assert body["ok"] is True
    assert poll_active(app.state.settings) is expected
    assert not app.state.scheduler.running  # shut down with the app


def test_key_set_without_flag_starts_no_scheduler_thread():
    app = create_app(_cfg(tms_api_key=KEY))
    with TestClient(app):
        assert app.state.scheduler.get_jobs() == []
        assert not app.state.scheduler.running


def test_health_reports_eval_hooks_flag():
    for flag in (False, True):
        with TestClient(create_app(_cfg(enable_eval_hooks=flag))) as c:
            assert c.get("/health").json()["eval_hooks"] is flag


def test_webhook_not_mounted_without_secret():
    # Unmounted, the prefix is not on the auth allow-list (C6.0): with console auth unconfigured
    # it is 503 like any protected path, never a reachable route.
    with TestClient(create_app(_cfg(webhook_secret=""))) as c:
        r = c.post("/api/webhooks/tms/ndr", json={"awb": "X"})
    assert r.status_code == 503 and r.json() == {"detail": "console_auth_not_configured"}
    assert "/api/webhooks/tms/ndr" not in {getattr(r, "path", None) for r in create_app(_cfg(webhook_secret="")).routes}


def test_webhook_mounted_with_secret():
    app = create_app(_cfg(webhook_secret="w-secret-" + "x" * 16))
    paths = {getattr(r, "path", None) for r in app.routes}
    assert {"/api/webhooks/tms/ndr", "/api/webhooks/tms/{secret}/ndr"} <= paths


def test_webhook_short_secret_is_not_mounted():
    app = create_app(_cfg(webhook_secret="w-secret"))  # under 16 characters: treated as unset
    assert "/api/webhooks/tms/ndr" not in {getattr(r, "path", None) for r in app.routes}


def test_module_app_has_no_webhook_by_default():
    import app.main as m

    if m.settings.webhook_secret:
        pytest.skip("WEBHOOK_SECRET set in this environment")
    assert "/api/webhooks/tms/ndr" not in {getattr(r, "path", None) for r in m.app.routes}


def test_poll_job_error_logged_by_type_only(monkeypatch, caplog):
    import app.ingest.poller as poller

    secret_text = "boom Bearer sk-live-SECRET 9876543210 /v1/pincodes/560038"

    def raiser(*a, **k):  # (frames name functions; the leak check is about the message)
        raise RuntimeError(secret_text)

    monkeypatch.setattr(poller, "poll_once", raiser)
    job = _make_poll_job(_cfg(tms_api_key=KEY, poll_enabled=True))
    with caplog.at_level(logging.INFO):
        job()  # must not raise: APScheduler would log the traceback itself
    out = "\n".join(r.getMessage() for r in caplog.records)
    assert "RuntimeError" in out
    for leak in ("SECRET", "9876543210", "560038", "boom", KEY):
        assert leak not in out
    assert all(r.exc_info is None and r.exc_text is None for r in caplog.records)


def test_pii_log_filter_installed_on_handlers_at_startup():
    root = logging.getLogger()
    extra = logging.StreamHandler()
    root.addHandler(extra)  # a handler added after import (as uvicorn does)
    try:
        with TestClient(create_app(_cfg())):
            assert root.handlers
            for h in root.handlers:
                assert any(isinstance(f, PiiLogFilter) for f in h.filters), h
    finally:
        root.removeHandler(extra)


def _stale_engine(tmp_path):
    """A database created by an older deploy: OptOut still keyed by phone_hash."""
    from sqlalchemy import text

    from app.db import init_db, make_engine

    eng = make_engine(f"sqlite:///{(tmp_path / 'stale.db').as_posix()}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE optout (phone_hash VARCHAR PRIMARY KEY, awb VARCHAR, created_at DATETIME)"))
    init_db(eng)  # creates the other tables, never alters optout
    return eng


def test_startup_fails_on_stale_schema(tmp_path, monkeypatch, caplog):
    import app.db as db

    monkeypatch.setattr(db, "engine", _stale_engine(tmp_path))
    with caplog.at_level(logging.ERROR, logger="app.db"):
        with pytest.raises(db.SchemaMismatch):
            with TestClient(create_app(_cfg())):
                pass
    out = "\n".join(r.getMessage() for r in caplog.records)
    assert "optout.tenant" in out and "optout.phone_hmac" in out


def test_startup_ok_on_current_schema():
    from app.db import missing_schema

    assert missing_schema() == []
    with TestClient(create_app(_cfg())) as c:
        assert c.get("/health").status_code == 200
