import pytest
from unittest.mock import patch
from core_tools.authz import AccessDenied


def test_dispatch_routes_through_guarded_call(directory):
    from slack_bot.dispatcher import dispatch
    pm = directory.by_id("pm1")
    with patch("slack_bot.dispatcher.guarded_call", return_value={"ok": 1}) as mock_guard:
        result = dispatch("check_compliance", {"project_id": "PRJ-001"}, pm)
    mock_guard.assert_called_once_with(pm, "check_compliance", {"project_id": "PRJ-001"}, surface="slack")
    assert result == {"ok": 1}


def test_dispatch_worker_schedule_filtered_by_crew(directory):
    from slack_bot.dispatcher import dispatch
    result = dispatch("get_schedule_data", {"project_id": "PRJ-001"}, directory.by_id("worker1"))
    assert {t["crew"] for t in result["tasks"]} == {"Alpha Crew"}


def test_dispatch_worker_cannot_escalate_to_compliance(directory):
    """Even if the model calls a tool it wasn't offered, authz blocks it."""
    from slack_bot.dispatcher import dispatch
    with pytest.raises(AccessDenied):
        dispatch("check_compliance", {"project_id": "PRJ-001"}, directory.by_id("worker1"))


def test_dispatch_pm_cannot_read_other_project(directory):
    from slack_bot.dispatcher import dispatch
    with pytest.raises(AccessDenied):
        dispatch("get_schedule_data", {"project_id": "PRJ-002"}, directory.by_id("pm1"))


def test_dispatch_unknown_tool_denied(directory):
    from slack_bot.dispatcher import dispatch
    with pytest.raises(AccessDenied):
        dispatch("nonexistent_tool", {}, directory.by_id("admin"))
