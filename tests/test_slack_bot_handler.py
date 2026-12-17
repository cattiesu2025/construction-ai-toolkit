"""Slack bot: identity via the app service, tool calls through its gateway."""
from unittest.mock import patch

import pytest

from tests.fake_gateway import SLACK_TOKEN, FakeGateway
from tests.llm_fakes import ScriptedProvider


@pytest.fixture
def gateway():
    return FakeGateway()


def _run(gateway, slack_id, *steps, text="PRJ-001 risks?"):
    from slack_bot.handler import handle_mention
    provider = ScriptedProvider(*steps)
    client = gateway.client(SLACK_TOKEN, on_behalf_of=f"slack:{slack_id}")
    with patch("slack_bot.handler.roles.client_for", return_value=client), \
         patch("slack_bot.handler.get_provider", return_value=provider):
        return handle_mention(user_id=slack_id, text=text), provider


def test_handle_unknown_user_returns_access_denied(gateway):
    result, provider = _run(gateway, "UNOBODY", "unused")
    assert "access" in result.lower()
    assert provider.calls == []  # model never called for unknown users


def test_handle_worker_is_offered_only_worker_tools(gateway):
    result, provider = _run(gateway, "UWORKER01", "Summary here.")
    assert result == "Summary here."
    call = provider.calls[0]
    assert [t["name"] for t in call["tools"]] == ["list_projects", "get_schedule_data", "analyze_progress_gap",
                                                 "search_regulations", "get_regulation_clause"]
    assert "Alpha Crew" in call["system"] and "PRJ-001" in call["system"]


def test_system_prompt_states_the_as_of_date(gateway, monkeypatch):
    monkeypatch.setenv("AS_OF_DATE", "2024-09-30")
    _, provider = _run(gateway, "UWORKER01", "ok")
    assert "Today is 2024-09-30" in provider.calls[0]["system"]


def test_out_of_scope_call_returns_access_denied_to_model(gateway):
    result, provider = _run(
        gateway, "UWORKER01",
        [("get_schedule_data", {"project_id": "PRJ-002"})],
        "You don't have permission for that.",
    )
    assert result == "You don't have permission for that."
    tool_turn = provider.calls[1]["turns"][-1]
    assert tool_turn.is_error and tool_turn.text.startswith("Access denied")


def test_unoffered_tool_is_rejected_before_execution(gateway):
    with patch("slack_bot.handler.dispatch") as mock_dispatch:
        _, provider = _run(gateway, "UWORKER01", [("check_compliance", {"project_id": "PRJ-001"})], "ok")
    mock_dispatch.assert_not_called()
    assert "unknown tool" in provider.calls[1]["turns"][-1].text


def test_tool_calls_act_for_the_slack_user(gateway):
    result, _ = _run(gateway, "UPM000001", [("get_schedule_data", {"project_id": "PRJ-001"})], "No delays found.")
    assert result == "No delays found."
    sent = [r for r in gateway.requests if r.url.path == "/api/tools/get_schedule_data"]
    assert len(sent) == 1
    assert sent[0].headers["authorization"] == f"Bearer {SLACK_TOKEN}"
    assert sent[0].headers["x-on-behalf-of"] == "slack:UPM000001"


def test_provider_failure_is_not_leaked(gateway):
    from slack_bot.handler import handle_mention

    class Down:
        name, model = "ollama", "x"
        def complete(self, **_):
            raise RuntimeError("connection refused to 10.0.0.5")
        def cost_usd(self, u):
            return 0.0
    client = gateway.client(SLACK_TOKEN, on_behalf_of="slack:UPM000001")
    with patch("slack_bot.handler.roles.client_for", return_value=client), \
         patch("slack_bot.handler.get_provider", return_value=Down()):
        assert handle_mention("UPM000001", "hi") == "Something went wrong. Please try again."


def test_app_service_down_is_not_leaked():
    import httpx
    from core_tools.app_client import AppClient
    from slack_bot.handler import handle_mention

    def refuse(_):
        raise httpx.ConnectError("connection refused to 10.0.0.9")
    client = AppClient(SLACK_TOKEN, client=httpx.Client(transport=httpx.MockTransport(refuse), base_url="http://app"))
    with patch("slack_bot.handler.roles.client_for", return_value=client):
        assert handle_mention("UPM000001", "hi") == "Something went wrong. Please try again."
