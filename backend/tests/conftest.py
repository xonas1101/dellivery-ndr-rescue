import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


def _local_postgres(url: str) -> bool:
    """A Postgres URL on this machine (the CI `services:` container). A remote database
    (Neon, production) is never used by the tests, whatever DATABASE_URL says."""
    return url.startswith(("postgres://", "postgresql")) and urlsplit(url).hostname in {"localhost", "127.0.0.1", "::1"}


# Must be set before any app module is imported. The suite runs on a fresh temp SQLite
# file, or on a local Postgres when DATABASE_URL names one (CI Postgres job).
if not _local_postgres(os.environ.get("DATABASE_URL", "")):
    _tmp = Path(tempfile.mkdtemp(prefix="ndr_test_"))
    os.environ["DATABASE_URL"] = f"sqlite:///{(_tmp / 'test.db').as_posix()}"
os.environ.setdefault("LLM_PROVIDER", "none")
os.environ.setdefault("TMS_API_KEY", "")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # for mock_tms
sys.path.insert(0, str(ROOT / "backend"))

import pytest  # noqa: E402

from app.db import init_db  # noqa: E402

init_db()


def next_valid_day(offset: int = 1) -> str:
    d = datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=offset)
    if d.weekday() == 6:
        d += timedelta(days=1)
    return d.isoformat()


@pytest.fixture
def mock_tms(monkeypatch):
    """In-process mock TMS with chaos off by default. Returns (module, http client)."""
    from fastapi.testclient import TestClient

    import mock_tms.server as srv

    monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
    monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 0.0)
    monkeypatch.setattr(srv, "RATE_LIMIT_PER_MIN", 100000)
    return srv, TestClient(srv.app)
