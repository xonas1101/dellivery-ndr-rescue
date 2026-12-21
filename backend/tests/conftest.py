import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# Must be set before any app module is imported.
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
