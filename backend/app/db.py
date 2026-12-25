"""Database engine / session handling and health probes."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from .config import settings

log = logging.getLogger("utrace.db")

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=5,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """For background jobs: commit on success, rollback on failure."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def db_health() -> dict:
    """Real connectivity + capability probe, never a hardcoded 'ok'."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            postgis = conn.execute(text("SELECT postgis_lib_version()")).scalar()
            schema = conn.execute(
                text("SELECT count(*) FROM information_schema.tables WHERE table_schema = :s"),
                {"s": settings.db_schema},
            ).scalar()
            tables = conn.execute(
                text(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_schema = :s"
                ),
                {"s": settings.db_schema},
            ).scalar()
            return {
                "connected": True,
                "database": settings.db_name,
                "schema": settings.db_schema,
                "postgis_version": postgis,
                "table_count": int(tables or 0),
            }
    except Exception as exc:  # pragma: no cover - depends on runtime env
        log.warning("database health check failed: %s", exc)
        return {"connected": False, "error": str(exc)}
