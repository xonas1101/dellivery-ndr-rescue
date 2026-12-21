"""B-06a: datetime convention (C3.1, R-00 F10), OptOut shape (C3.7), WritebackOp fields
(C3.4) and engine settings (R-01 F4/F5).

Runs against the suite's database: a temp SQLite file locally, Postgres in the CI
Postgres job (DATABASE_URL). Postgres-only checks skip unless the engine is Postgres.
"""
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable
from sqlmodel import Session, SQLModel, select

import app.db as db
from app.db import engine, make_engine, normalize_url, session_scope
from app.models import (
    Conversation,
    OptOut,
    Shipment,
    UTCDateTime,
    WritebackOp,
    ensure_utc,
    utcnow,
)
from app.safety.pii import phone_hmac

IST = ZoneInfo("Asia/Kolkata")
IS_PG = engine.dialect.name == "postgresql"
pg_only = pytest.mark.skipif(not IS_PG, reason="needs DATABASE_URL pointing at Postgres (CI job)")


def _tenant() -> str:
    return "t-" + uuid.uuid4().hex[:10]


def _shipment(s: Session, tenant: str | None = None, **kw) -> Shipment:
    sh = Shipment(
        tenant=tenant or _tenant(),
        awb="AWB" + uuid.uuid4().hex[:10].upper(),
        ndr_id="ndr-" + uuid.uuid4().hex[:8],
        brand="b",
        reason_code="CUSTOMER_NOT_REACHABLE",
        attempted_at=kw.pop("attempted_at", datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)),
        **kw,
    )
    s.add(sh)
    s.flush()
    return sh


# ------------------------------------------------------------------ helpers (no DB)

def test_ensure_utc():
    naive = datetime(2026, 12, 21, 8, 30)
    assert ensure_utc(naive) == datetime(2026, 12, 21, 8, 30, tzinfo=timezone.utc)
    ist = datetime(2026, 12, 21, 14, 0, tzinfo=IST)
    out = ensure_utc(ist)
    assert out.tzinfo is timezone.utc and out.hour == 8 and out.minute == 30
    with pytest.raises(TypeError):
        ensure_utc("2026-12-21T08:30:00Z")


@pytest.mark.parametrize("dialect", [sqlite.dialect(), postgresql.psycopg.dialect()])
def test_utcdatetime_bind_and_load(dialect):
    t = UTCDateTime()
    bound = t.process_bind_param(datetime(2026, 12, 21, 14, 0, tzinfo=IST), dialect)
    assert bound == datetime(2026, 12, 21, 8, 30) and bound.tzinfo is None
    assert t.process_bind_param(datetime(2026, 12, 21, 8, 30), dialect) == datetime(2026, 12, 21, 8, 30)
    assert t.process_bind_param(None, dialect) is None
    loaded = t.process_result_value(datetime(2026, 12, 21, 8, 30), dialect)
    assert loaded == datetime(2026, 12, 21, 8, 30, tzinfo=timezone.utc) and loaded.tzinfo is timezone.utc
    assert t.process_result_value(None, dialect) is None
    assert UTCDateTime.cache_ok is True


def test_every_datetime_column_uses_utcdatetime():
    from sqlalchemy import DateTime

    found = 0
    for table in SQLModel.metadata.sorted_tables:
        for col in table.columns:
            if isinstance(col.type, (DateTime, UTCDateTime)):
                found += 1
                assert isinstance(col.type, UTCDateTime), f"{table.name}.{col.name}"
    assert found >= 15


def test_postgres_ddl_is_timestamp_without_time_zone():
    """Offline compile against the psycopg dialect: catches DDL Postgres would reject."""
    dialect = postgresql.psycopg.dialect()
    ddl = {t.name: str(CreateTable(t).compile(dialect=dialect)) for t in SQLModel.metadata.sorted_tables}
    assert "attempted_at TIMESTAMP WITHOUT TIME ZONE NOT NULL" in ddl["shipment"]
    assert "next_retry_at TIMESTAMP WITHOUT TIME ZONE" in ddl["writebackop"]
    assert "PRIMARY KEY (tenant, awb)" in ddl["optout"]


# ------------------------------------------------------------------ round trip (AC4)

def test_aware_datetime_roundtrip_compares_with_now():
    stamp = datetime(2026, 12, 21, 14, 0, tzinfo=IST)  # 08:30 UTC
    with session_scope() as s:
        sh = _shipment(s, attempted_at=stamp)
        conv = Conversation(id=str(uuid.uuid4()), shipment_id=sh.id, awb=sh.awb, brand=sh.brand,
                            reason_code=sh.reason_code, reminder_sent_at=stamp)
        s.add(conv)
        sid, cid = sh.id, conv.id
    with Session(engine) as s:  # fresh session: values come from the database
        sh = s.get(Shipment, sid)
        conv = s.get(Conversation, cid)
        for value in (sh.attempted_at, sh.created_at, conv.reminder_sent_at, conv.created_at):
            assert value.tzinfo is not None and value.utcoffset() == timedelta(0)
            assert isinstance(utcnow() - value, timedelta)  # the F10 TypeError trap
            assert utcnow() - ensure_utc(value) >= timedelta(0)
        assert sh.attempted_at == stamp
        assert conv.reminder_sent_at == datetime(2026, 12, 21, 8, 30, tzinfo=timezone.utc)
        assert conv.first_contact_at is None


def test_where_clause_binds_aware_values():
    tenant = _tenant()
    with session_scope() as s:
        _shipment(s, tenant=tenant, attempted_at=datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc))
        _shipment(s, tenant=tenant, attempted_at=datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc))
    cutoff = datetime(2026, 12, 21, 14, 0, tzinfo=IST)  # 08:30 UTC
    with Session(engine) as s:
        older = s.exec(select(Shipment).where(Shipment.tenant == tenant, Shipment.attempted_at < cutoff)).all()
    assert [x.attempted_at.hour for x in older] == [8]


def test_writebackop_new_fields_roundtrip():
    with session_scope() as s:
        sh = _shipment(s)
        op = WritebackOp(shipment_id=sh.id, ndr_id=sh.ndr_id, action="reattempt",
                         idempotency_key="ndr-" + uuid.uuid4().hex)
        s.add(op)
        s.flush()
        assert op.executions == 0 and op.next_retry_at is None
        op.executions = 2
        op.next_retry_at = datetime(2026, 12, 21, 15, 0, tzinfo=IST)
        oid = op.id
    with Session(engine) as s:
        op = s.get(WritebackOp, oid)
        assert op.executions == 2
        assert op.next_retry_at == datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc)
        assert op.updated_at.tzinfo is not None


@pg_only
def test_postgres_session_timezone_does_not_shift_values():
    """Neon's session TimeZone must not matter (C3.1)."""
    stamp = datetime(2026, 12, 21, 8, 30, tzinfo=timezone.utc)
    with engine.connect() as conn:
        conn.execute(text("SET TIME ZONE 'Asia/Kolkata'"))
        conn.commit()  # end the autobegun txn, or the Session joins it and the row is rolled back on close
        with Session(bind=conn) as s:
            sh = _shipment(s, attempted_at=stamp)
            s.commit()
            sid = sh.id
        with Session(bind=conn) as s:
            assert s.get(Shipment, sid).attempted_at == stamp
    with Session(engine) as s:
        assert s.get(Shipment, sid).attempted_at == stamp
    cols = {c["name"]: c["type"] for c in inspect(engine).get_columns("shipment")}
    assert type(cols["attempted_at"]).__name__ == "TIMESTAMP" and not cols["attempted_at"].timezone


# ------------------------------------------------------------------ OptOut (AC3)

def test_optout_metadata_tenant_awb_key_hmac_no_plaintext_phone():
    table = OptOut.__table__
    assert [c.name for c in table.primary_key.columns] == ["tenant", "awb"]
    cols = set(table.columns.keys())
    assert "phone_hmac" in cols
    assert not table.columns["phone_hmac"].primary_key
    assert not any("phone" in c and c != "phone_hmac" for c in cols)  # no phone / phone_hash / customer_phone
    assert {"source", "conversation_id", "created_at"} <= cols


def test_two_awbs_same_phone_opt_out_independently():
    tenant, phone = _tenant(), "+91 98765 43210"
    h = phone_hmac(tenant, phone, "test-hmac-secret")
    with session_scope() as s:
        a = _shipment(s, tenant=tenant, customer_phone=phone)
        b = _shipment(s, tenant=tenant, customer_phone=phone)
        s.add(OptOut(tenant=tenant, awb=a.awb, phone_hmac=h))
        awb_a, awb_b = a.awb, b.awb
    with Session(engine) as s:
        assert s.get(OptOut, (tenant, awb_a)) is not None
        assert s.get(OptOut, (tenant, awb_b)) is None  # same phone, still reachable
        assert s.get(OptOut, (_tenant(), awb_a)) is None  # another tenant, same AWB
        row = s.get(OptOut, (tenant, awb_a))
        assert row.phone_hmac == h and phone.replace(" ", "")[-10:] not in h
        assert row.source == "customer" and row.created_at.tzinfo is not None
    with session_scope() as s:
        s.add(OptOut(tenant=tenant, awb=awb_b, phone_hmac=h, source="tms"))
    with Session(engine) as s:
        rows = s.exec(select(OptOut).where(OptOut.tenant == tenant)).all()
    assert sorted(r.awb for r in rows) == sorted([awb_a, awb_b])


def test_optout_same_tenant_awb_twice_is_rejected():
    tenant, awb = _tenant(), "AWB" + uuid.uuid4().hex[:8]
    with session_scope() as s:
        s.add(OptOut(tenant=tenant, awb=awb))
    with pytest.raises(IntegrityError):
        with session_scope() as s:
            s.add(OptOut(tenant=tenant, awb=awb))


# ------------------------------------------------------------------ engine (R-01 F4/F5)

def test_integrity_error_text_hides_bound_secret():
    secret = "sk-organiser-" + uuid.uuid4().hex
    cid = str(uuid.uuid4())
    with session_scope() as s:
        sh = _shipment(s)
        s.add(Conversation(id=cid, shipment_id=sh.id, awb=sh.awb, brand="b", reason_code="X", tms_api_key=secret))
        sid = sh.id
    with pytest.raises(IntegrityError) as ei:
        with session_scope() as s:
            s.add(Conversation(id=cid, shipment_id=sid, awb="A", brand="b", reason_code="X", tms_api_key=secret))
    assert secret not in str(ei.value)
    assert secret not in repr(ei.value)
    assert "hidden" in str(ei.value)
    assert engine.hide_parameters is True


def test_make_engine_args(monkeypatch):
    seen = []
    monkeypatch.setattr(db, "create_engine", lambda url, **kw: seen.append((url, kw)))
    make_engine("sqlite:///./x.db")
    make_engine("postgres://u:p@h/d?sslmode=require")
    (u1, k1), (u2, k2) = seen
    assert k1["connect_args"] == {"check_same_thread": False, "timeout": 30}
    assert u2 == "postgresql+psycopg://u:p@h/d?sslmode=require" and k2["connect_args"] == {}
    assert k1["hide_parameters"] is True and k2["hide_parameters"] is True


def test_normalize_url():
    assert normalize_url("postgresql://u@h/d") == "postgresql+psycopg://u@h/d"
    assert normalize_url("postgresql+psycopg://u@h/d") == "postgresql+psycopg://u@h/d"
    assert normalize_url("sqlite:///./a.db") == "sqlite:///./a.db"


def test_missing_schema_names_tables_and_columns_and_ignores_extras(tmp_path):
    from app.db import missing_schema, verify_schema, SchemaMismatch

    eng = make_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE optout (tenant VARCHAR, awb VARCHAR, extra_col VARCHAR, PRIMARY KEY (tenant, awb))"))
    gaps = missing_schema(eng)
    assert "optout.phone_hmac" in gaps and "optout.source" in gaps
    assert "optout.extra_col" not in gaps and "optout.tenant" not in gaps
    assert "shipment" in gaps  # table absent
    with pytest.raises(SchemaMismatch):
        verify_schema(eng)
    from app.db import init_db

    with eng.begin() as c:
        c.execute(text("DROP TABLE optout"))
    init_db(eng)
    with eng.begin() as c:
        c.execute(text("ALTER TABLE optout ADD COLUMN extra_col VARCHAR"))
    assert missing_schema(eng) == []  # extra columns are fine
    verify_schema(eng)
