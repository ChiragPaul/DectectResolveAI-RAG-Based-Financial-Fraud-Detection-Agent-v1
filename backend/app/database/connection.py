"""Database engine, session factory, declarative base, and FastAPI dependency.

The engine reads DATABASE_URL from the environment and defaults to a local
SQLite file for development. Models use Postgres-compatible SQLAlchemy types so
switching DATABASE_URL to a PostgreSQL DSN requires no schema changes.
"""

from __future__ import annotations

import os

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool

DEFAULT_DATABASE_URL = "sqlite:///./recoverai.db"


def _resolve_database_url() -> str:
    """Return DATABASE_URL from the environment or the SQLite dev default."""
    return os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)


def _build_engine(url: str):
    """Create the SQLAlchemy engine, tuned for the dev SQLite database.

    check_same_thread=False is required because FastAPI may serve requests from
    different threads than the one that created the SQLite connection.
    StaticPool keeps a single connection so the file-backed dev database is
    shared consistently across threads.
    """
    if url.startswith("sqlite"):
        return create_engine(
            url,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            future=True,
        )
    return create_engine(url, future=True)


engine = _build_engine(_resolve_database_url())

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    """Declarative base shared by all RecoverAI ORM models."""


def get_db():
    """Yield a scoped SQLAlchemy session for FastAPI request handling."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
