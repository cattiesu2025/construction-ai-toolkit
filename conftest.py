"""Root conftest.py — ensures all workspace packages are importable in pytest."""
import sys
from pathlib import Path

root = Path(__file__).parent
for pkg in ["core-tools", "delay-agent", "mcp-server", "slack-bot", "ai-service"]:
    src = str(root / "packages" / pkg / "src")
    if src not in sys.path:
        sys.path.insert(0, src)

import json
import os
import pytest


@pytest.fixture(scope="session", autouse=True)
def _test_database(tmp_path_factory):
    """Fresh migrated + seeded database for the whole run.

    Defaults to a temp SQLite file; set TEST_DATABASE_URL to run the suite
    against PostgreSQL (e.g. the docker compose db).
    """
    url = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tmp_path_factory.mktemp('db') / 'test.db'}"
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    from core_tools import db, dbcli
    db.reset_engine_cache()
    dbcli.reset(url)
    yield url
    db.reset_engine_cache()
    if previous is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = previous


@pytest.fixture(scope="session", autouse=True)
def _project_fixture():
    """Project data from the bundled sample (data/), never a running app service,
    even if the developer's .env sets APP_API_URL."""
    from core_tools import project_source
    project_source.set_source(project_source.FixtureProjectSource())
    yield
    project_source.set_source(None)
