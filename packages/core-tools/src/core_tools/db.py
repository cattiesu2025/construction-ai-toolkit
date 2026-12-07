"""Database engine and connection handling.

DATABASE_URL selects the backend:
  postgresql+psycopg://user:pass@host:5432/construction   (production / docker compose)
  sqlite:///path/to/construction.db                        (default: data/construction.db)
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import Connection, Engine, create_engine, event

_ROOT = Path(__file__).parents[4]
DEFAULT_SQLITE_PATH = _ROOT / "data" / "construction.db"


class DatabaseNotInitialised(RuntimeError):
    pass


def database_url() -> str:
    return os.getenv("DATABASE_URL") or f"sqlite:///{DEFAULT_SQLITE_PATH}"


_engines: dict[str, Engine] = {}


def _engine_for(url: str) -> Engine:
    if url not in _engines:
        _engines[url] = _create(url)
    return _engines[url]


def _create(url: str) -> Engine:
    if url.startswith("sqlite"):
        engine = create_engine(url)

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _):  # enforce FKs like Postgres does
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
        return engine
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def get_engine() -> Engine:
    url = database_url()
    if url.startswith("sqlite:///") and url != "sqlite:///:memory:":
        path = Path(url.removeprefix("sqlite:///"))
        if not path.exists():
            raise DatabaseNotInitialised(
                f"SQLite database {path} does not exist. Run: uv run construction-db init"
            )
    return _engine_for(url)


@contextmanager
def connect() -> Iterator[Connection]:
    """Read-only style connection (tools never write)."""
    with get_engine().connect() as conn:
        yield conn


def reset_engine_cache() -> None:
    """Dispose cached engines (tests switch DATABASE_URL between runs)."""
    for engine in _engines.values():
        engine.dispose()
    _engines.clear()
