import logging
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine

from app.config import get_settings


def normalize_url(url: str) -> str:
    """Use the psycopg3 driver for any Postgres URL (Neon and Render hand out postgres://)."""
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def make_engine(url: str) -> Engine:
    """Engine for `url`.

    - hide_parameters: bound values (an organiser key on a Conversation row, PII on a
      Shipment) never appear in SQLAlchemy exception text or echo logs (R-01 F4).
    - SQLite: usable from scheduler/request threads, and waits up to 30 s on a locked
      database instead of failing at once (R-01 F5).
    """
    url = normalize_url(url)
    connect_args = {"check_same_thread": False, "timeout": 30} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args, pool_pre_ping=True, hide_parameters=True)


engine = make_engine(get_settings().database_url)


def init_db(bind: Engine | None = None) -> None:
    from app import models  # noqa: F401  (registers tables)

    SQLModel.metadata.create_all(bind or engine)


class SchemaMismatch(RuntimeError):
    """The database lacks tables/columns the models need (create_all never alters tables)."""


def missing_schema(bind: Engine | None = None) -> list[str]:
    """`table` or `table.column` names the models define but the database lacks.
    Extra database columns are fine. Names only, never values."""
    from sqlalchemy import inspect

    from app import models  # noqa: F401  (registers tables)

    insp = inspect(bind or engine)
    existing = set(insp.get_table_names())
    missing: list[str] = []
    for table in SQLModel.metadata.sorted_tables:
        if table.name not in existing:
            missing.append(table.name)
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        missing.extend(f"{table.name}.{c.name}" for c in table.columns if c.name not in have)
    return missing


def verify_schema(bind: Engine | None = None) -> None:
    """Raise SchemaMismatch (after logging each missing name) so startup fails and the
    host keeps the previous deploy; the fix is the DB reset in docs/DEPLOY.md."""
    missing = missing_schema(bind)
    if missing:
        log = logging.getLogger("app.db")
        for name in missing:
            log.error("schema check: missing %s (reset the database: docs/DEPLOY.md section 6)", name)
        raise SchemaMismatch(f"database schema is missing: {', '.join(missing)}")


@contextmanager
def session_scope() -> Iterator[Session]:
    with Session(engine, expire_on_commit=False) as s:
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise


def get_session() -> Iterator[Session]:
    with Session(engine, expire_on_commit=False) as s:
        yield s
