"""construction-db — schema migrations and sample data.

  construction-db upgrade         apply pending migrations
  construction-db seed            (re)load the sample dataset
  construction-db init            upgrade + seed if the database is empty
                                  (reference tables are always reloaded)
  construction-db reset           drop everything, upgrade, seed
  construction-db current         show the applied migration revision
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from core_tools import db, seed as seed_mod

_MIGRATIONS = Path(__file__).parent / "migrations"


def alembic_config(url: str | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(_MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", (url or db.database_url()).replace("%", "%%"))
    return cfg


def _engine(url: str):
    if url.startswith("sqlite:///"):
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    return create_engine(url)


def upgrade(url: str | None = None) -> None:
    command.upgrade(alembic_config(url), "head")


def run_seed(url: str | None = None) -> dict[str, int]:
    engine = _engine(url or db.database_url())
    with engine.begin() as conn:
        counts = seed_mod.seed(conn)
    engine.dispose()
    return counts


_INIT_LOCK_ID = 727_274_001  # arbitrary app-wide id for pg_advisory_lock


def init(url: str | None = None) -> dict[str, int] | None:
    """Migrate to head and seed if empty. Safe to run concurrently from several
    containers: on PostgreSQL the whole step is serialised by an advisory lock."""
    url = url or db.database_url()
    engine = _engine(url)
    try:
        with engine.connect() as conn:
            is_pg = conn.dialect.name == "postgresql"
            if is_pg:
                conn.execute(text("SELECT pg_advisory_lock(:id)"), {"id": _INIT_LOCK_ID})
                conn.commit()
            try:
                cfg = alembic_config(url)
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
                conn.commit()
                if seed_mod.is_empty(conn):
                    counts = seed_mod.seed(conn)
                else:
                    counts = None
                    seed_mod.seed_reference(conn)  # benchmarks may have been rebuilt
                conn.commit()
            finally:
                if is_pg:
                    conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": _INIT_LOCK_ID})
                    conn.commit()
    finally:
        engine.dispose()
    return counts


def reset(url: str | None = None) -> dict[str, int]:
    url = url or db.database_url()
    _engine(url).dispose()
    command.downgrade(alembic_config(url), "base")
    upgrade(url)
    return run_seed(url)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="construction-db", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["upgrade", "seed", "init", "reset", "current"])
    args = parser.parse_args(argv)
    url = db.database_url()
    safe_url = url.split("@")[-1] if "@" in url else url
    print(f"database: {safe_url}", file=sys.stderr)

    if args.command == "upgrade":
        upgrade(url)
    elif args.command == "seed":
        print(run_seed(url))
    elif args.command == "init":
        counts = init(url)
        print(counts if counts else "already seeded — project data unchanged, reference tables reloaded")
    elif args.command == "reset":
        print(reset(url))
    elif args.command == "current":
        command.current(alembic_config(url), verbose=False)


if __name__ == "__main__":
    main()
