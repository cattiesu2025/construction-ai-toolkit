"""Root conftest.py — ensures all workspace packages are importable in pytest."""
import sys
from pathlib import Path

root = Path(__file__).parent
for pkg in ["core-tools", "delay-agent", "mcp-server", "slack-bot"]:
    src = str(root / "packages" / pkg / "src")
    if src not in sys.path:
        sys.path.insert(0, src)

import json
import pytest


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
