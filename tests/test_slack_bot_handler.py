from unittest.mock import patch

from tests.llm_fakes import ScriptedProvider


def _run(principal, *steps, text="PRJ-001 risks?"):
    from slack_bot.handler import handle_mention
    provider = ScriptedProvider(*steps)
    with patch("slack_bot.handler.roles.get_principal", return_value=principal), \
         patch("slack_bot.handler.get_provider", return_value=provider):
        return handle_mention(user_id="U", text=text), provider


def test_handle_unknown_user_returns_access_denied():
    result, provider = _run(None, "unused")
    assert "access" in result.lower()
    assert provider.calls == []  # model never called for unknown users


def test_handle_worker_is_offered_only_worker_tools(directory):
    result, provider = _run(directory.by_id("worker1"), "Summary here.")
    assert result == "Summary here."
    call = provider.calls[0]
    assert [t["name"] for t in call["tools"]] == ["list_projects", "get_schedule_data", "analyze_progress_gap",
                                                 "search_regulations", "get_regulation_clause"]
    assert "Alpha Crew" in call["system"] and "PRJ-001" in call["system"]


def test_system_prompt_states_the_as_of_date(directory, monkeypatch):
    monkeypatch.setenv("AS_OF_DATE", "2024-09-30")
    _, provider = _run(directory.by_id("worker1"), "ok")
    assert "Today is 2024-09-30" in provider.calls[0]["system"]


def test_out_of_scope_call_returns_access_denied_to_model(directory):
    result, provider = _run(
        directory.by_id("worker1"),
        [("get_schedule_data", {"project_id": "PRJ-002"})],
        "You don't have permission for that.",
    )
    assert result == "You don't have permission for that."
    tool_turn = provider.calls[1]["turns"][-1]
    assert tool_turn.is_error and tool_turn.text.startswith("Access denied")


def test_unoffered_tool_is_rejected_before_execution(directory):
    with patch("slack_bot.handler.dispatch") as mock_dispatch:
        result, provider = _run(directory.by_id("worker1"),
                                [("check_compliance", {"project_id": "PRJ-001"})], "ok")
    mock_dispatch.assert_not_called()
    assert "unknown tool" in provider.calls[1]["turns"][-1].text


def test_handle_executes_tool_call_and_returns_result(directory):
    pm = directory.by_id("pm1")
    with patch("slack_bot.handler.dispatch", return_value={"tasks": []}) as mock_dispatch:
        result, _ = _run(pm, [("get_schedule_data", {"project_id": "PRJ-001"})], "No delays found.")
    mock_dispatch.assert_called_once_with("get_schedule_data", {"project_id": "PRJ-001"}, pm)
    assert result == "No delays found."


def test_provider_failure_is_not_leaked(directory):
    from slack_bot.handler import handle_mention

    class Down:
        name, model = "ollama", "x"
        def complete(self, **_):
            raise RuntimeError("connection refused to 10.0.0.5")
        def cost_usd(self, u):
            return 0.0
    with patch("slack_bot.handler.roles.get_principal", return_value=directory.by_id("pm1")), \
         patch("slack_bot.handler.get_provider", return_value=Down()):
        assert handle_mention("U", "hi") == "Something went wrong. Please try again."
