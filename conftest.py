"""Root conftest.py — ensures all workspace packages are importable in pytest."""
import sys
from pathlib import Path

root = Path(__file__).parent
for pkg in ["core-tools", "delay-agent", "mcp-server", "slack-bot"]:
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


@pytest.fixture(autouse=True)
def _audit_to_tmp(tmp_path, monkeypatch):
    """Keep test runs from writing to the real audit log."""
    monkeypatch.setenv("AUDIT_LOG_FILE", str(tmp_path / "audit.jsonl"))
    return tmp_path / "audit.jsonl"


TEST_USERS = {
    "users": [
        {"id": "admin", "name": "Admin", "role": "admin", "projects": "*", "slack_id": "UADMIN001"},
        {"id": "pm1", "name": "Sarah", "role": "pm", "projects": ["PRJ-001"], "slack_id": "UPM000001"},
        {"id": "worker1", "name": "Bob", "role": "worker", "crew": "Alpha Crew",
         "projects": ["PRJ-001"], "slack_id": "UWORKER01"},
        {"id": "gone", "name": "Ex", "role": "admin", "projects": "*", "slack_id": "UGONE0001",
         "disabled": True},
    ]
}


@pytest.fixture
def users_file(tmp_path):
    path = tmp_path / "users.json"
    path.write_text(json.dumps(TEST_USERS))
    return path


@pytest.fixture
def directory(users_file):
    from core_tools.authz import UserDirectory
    return UserDirectory(users_file)
