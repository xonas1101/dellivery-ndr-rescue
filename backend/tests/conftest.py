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


@pytest.fixture
def live_mock(monkeypatch):
    """The mock TMS served by uvicorn on a free local port, in a thread, so real httpx
    timeouts apply (the in-process TestClient transport ignores them). Chaos off; hangs
    are released at teardown. Returns (module, base_url)."""
    import socket
    import threading

    import uvicorn

    import mock_tms.server as srv

    monkeypatch.setattr(srv, "CHAOS_500_RATE", 0.0)
    monkeypatch.setattr(srv, "CHAOS_LOST_WRITE_RATE", 0.0)
    monkeypatch.setattr(srv, "RATE_LIMIT_PER_MIN", 100000)
    srv.HANG_RELEASE.clear()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(srv.app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        import time

        time.sleep(0.05)
    assert server.started, "live mock did not start"
    try:
        yield srv, f"http://127.0.0.1:{port}"
    finally:
        srv.HANG_RELEASE.set()
        server.should_exit = True
        thread.join(10)
        srv.HANG_RELEASE.clear()


def new_sandbox_awb(http, key: str, reason: str = "CUSTOMER_NOT_REACHABLE") -> str:
    r = http.post("/v1/sandbox/ndr", headers={"Authorization": f"Bearer {key}"},
                  json={"reason_code": reason, "language": "en", "customer_name": "Hook Test"})
    assert r.status_code == 201, r.text
    return r.json()["awb"]


def scale_settings(monkeypatch, **values) -> None:
    """Override cached Settings attributes for one test (restored by monkeypatch)."""
    from app.config import get_settings

    cfg = get_settings()
    for name, value in values.items():
        monkeypatch.setattr(cfg, name, value)


def _echo_start(session, shipment, *, channel, tms_api_key=None, tms_shipment=None, now=None, **_):
    import uuid
    from datetime import datetime, timezone

    from app.models import Conversation, Message

    now = now or datetime.now(timezone.utc)
    conv = Conversation(id=str(uuid.uuid4()), shipment_id=shipment.id, awb=shipment.awb, brand=shipment.brand,
                        reason_code=shipment.reason_code, channel=channel, tms_api_key=tms_api_key, first_contact_at=now)
    session.add(conv)
    session.flush()
    text = f"Hi, this is {shipment.brand} delivery support about your order. How can we help?"
    session.add(Message(conversation_id=conv.id, role="agent", text=text, language="en", created_at=now))
    return conv.id, [text]


def _echo_handle(session, client, conversation, text, *, now=None):
    from datetime import datetime, timezone

    from app.models import Message

    now = now or datetime.now(timezone.utc)
    session.add(Message(conversation_id=conversation.id, role="customer", text=text, created_at=now))
    reply = "Thanks, we got your message."
    session.add(Message(conversation_id=conversation.id, role="agent", text=reply, language="en", created_at=now))
    return [reply]


def _make_echo():
    from types import SimpleNamespace

    return SimpleNamespace(start_conversation=_echo_start, handle_customer_message=_echo_handle, tick=lambda session, *, now=None: 0)


# Test double for the hooks' plumbing tests: greets, acknowledges, never writes.
ECHO_ORCHESTRATOR = _make_echo()


def make_hooks(monkeypatch, builder, orchestrator=None):
    """A TestClient for the eval hooks: flag on, clients built by `builder`, and the
    orchestrator injected through the seam (default: ECHO_ORCHESTRATOR, so these plumbing
    tests do not depend on the real orchestrator's behaviour)."""
    from fastapi.testclient import TestClient

    from app.api import eval as eval_api
    from app.config import get_settings
    from app.main import create_app
    from app.tms import client as client_mod

    scale_settings(monkeypatch, enable_eval_hooks=True)
    monkeypatch.setattr(client_mod, "_builder", client_mod._builder)  # restored at teardown
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    client_mod.set_client_builder(builder)
    orch = orchestrator or ECHO_ORCHESTRATOR
    monkeypatch.setattr(eval_api, "_orchestrator", lambda: orch)
    return TestClient(create_app(get_settings()))


def write_orchestrator(on_handle=None):
    """A test orchestrator: the echo start, and a turn that makes exactly one
    outbox.execute. Text "book <date> <slot>" books a re-attempt; "<action>" writes {}."""
    from types import SimpleNamespace

    def handle(session, client, conversation, text, *, now=None):
        from app.models import Shipment
        from app.writeback import outbox

        if on_handle:
            on_handle(conversation, text)
        sh = session.get(Shipment, conversation.shipment_id)
        parts = text.split()
        if parts[0] == "book":
            action, payload = "reattempt", {"date": parts[1], "slot": parts[2]}
        else:
            action, payload = parts[0], {}
        res = outbox.execute(session, client, sh, action, payload, conversation_id=conversation.id)
        return [f"result={res.status} op={res.op_id}"]

    return SimpleNamespace(start_conversation=ECHO_ORCHESTRATOR.start_conversation,
                           handle_customer_message=handle, tick=ECHO_ORCHESTRATOR.tick)
