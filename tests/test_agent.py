"""Tests for delay-agent — uses mocks to avoid real API calls."""
import pytest

from tests.llm_fakes import ScriptedProvider, claude_message, fake_anthropic_client, text_block, tool_use_block


class TestToolHandlers:
    """Test that tool handlers correctly bridge to core_tools."""

    def test_get_schedule_data_tool(self):
        from delay_agent.agent import _TOOL_HANDLERS
        result = _TOOL_HANDLERS["get_schedule_data"](project_id="PRJ-001")
        assert result["project_id"] == "PRJ-001"
        assert "tasks" in result

    def test_analyze_progress_gap_tool(self):
        from delay_agent.agent import _TOOL_HANDLERS
        result = _TOOL_HANDLERS["analyze_progress_gap"](task_id="T003")
        assert result["task_id"] == "T003"
        assert "gap_pct" in result

    def test_check_weather_tool(self):
        from delay_agent.agent import _TOOL_HANDLERS
        result = _TOOL_HANDLERS["check_weather_impact"](
            date_range="2024-11-01 to 2024-11-07", location="Sydney"
        )
        assert "overall_weather_risk" in result
        assert result["overall_weather_risk"] in ("LOW", "MEDIUM", "HIGH", "unknown")

    def test_get_history_delays_tool(self):
        from delay_agent.agent import _TOOL_HANDLERS
        result = _TOOL_HANDLERS["get_history_delays"](task_id="T003", project_id="PRJ-001")
        assert result["found"] is True
        assert result["task_type"] == "piling" and "p90_adjusted_days" in result

    def test_send_slack_alert_mock(self):
        from delay_agent.agent import _TOOL_HANDLERS
        result = _TOOL_HANDLERS["send_slack_alert"](
            message="Test alert", severity="HIGH"
        )
        assert "ok" in result


class TestAgentTools:
    """Verify the TOOLS list has correct schema structure."""

    def test_tools_count(self):
        from delay_agent.agent import TOOLS
        assert len(TOOLS) == 8
        names = {t["name"] for t in TOOLS}
        assert {"list_defects", "check_compliance"} <= names   # same sources the rules read

    def test_all_tools_have_required_fields(self):
        from delay_agent.agent import TOOLS
        for tool in TOOLS:
            assert "name" in tool
            assert "description" in tool
            assert "input_schema" in tool
            assert "type" in tool["input_schema"]
            assert "required" in tool["input_schema"]

    def test_send_slack_severity_enum(self):
        from delay_agent.agent import TOOLS
        slack_tool = next(t for t in TOOLS if t["name"] == "send_slack_alert")
        severity_schema = slack_tool["input_schema"]["properties"]["severity"]
        assert "enum" in severity_schema
        assert "CRITICAL" in severity_schema["enum"]


class TestNotifier:
    def test_dry_run_never_posts(self, monkeypatch):
        import delay_agent.config as cfg
        monkeypatch.setattr(cfg, "SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/REAL")
        monkeypatch.setattr(cfg, "SLACK_DRY_RUN", True)
        from delay_agent.notifier import send_slack_alert
        assert send_slack_alert("x", "HIGH").get("mock") is True

    def test_mock_slack_when_no_webhook(self, monkeypatch):
        import delay_agent.config as cfg
        monkeypatch.setattr(cfg, "SLACK_WEBHOOK_URL", "")
        from delay_agent.notifier import send_slack_alert
        result = send_slack_alert("test", "MEDIUM")
        assert result["ok"] is True
        assert result.get("mock") is True

    def test_slack_mock_placeholder_url(self, monkeypatch):
        import delay_agent.config as cfg
        monkeypatch.setattr(cfg, "SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/...")
        from delay_agent.notifier import send_slack_alert
        result = send_slack_alert("test message", "HIGH")
        assert result["ok"] is True


class TestAgentLoop:
    """Autonomous mode: the agent loop through the real AnthropicProvider with a fake SDK client."""

    def _run(self, *responses, **kw):
        kw.setdefault("mode", "autonomous")
        from core_tools.llm import AnthropicProvider
        from delay_agent.agent import run_delay_agent
        client = fake_anthropic_client(*responses)
        provider = AnthropicProvider("claude-sonnet-4-6", client=client)
        return run_delay_agent("PRJ-001", provider=provider, **kw), client

    def test_agent_returns_on_end_turn(self):
        result, _ = self._run(claude_message(text_block("Severity: LOW."), usage=(200, 100, 50, 0)))
        assert result["summary"] == "Severity: LOW."
        assert result["iterations"] == 1
        assert result["model"] == "anthropic:claude-sonnet-4-6"
        assert result["token_usage"]["cache_read"] == 50

    def test_agent_handles_tool_call_and_sends_results_back(self):
        result, client = self._run(
            claude_message(tool_use_block("get_schedule_data", {"project_id": "PRJ-001"}), stop="tool_use"),
            claude_message(text_block("LOW risk. No alert needed.")),
        )
        assert result["iterations"] == 2 and result["tool_calls"] == 1
        second = client.sent[1]["messages"]
        assert second[-1]["content"][0]["type"] == "tool_result"
        assert "PRJ-001" in second[-1]["content"][0]["content"]

    def test_alerts_are_recorded(self, monkeypatch):
        import delay_agent.config as cfg
        monkeypatch.setattr(cfg, "SLACK_DRY_RUN", True)
        result, _ = self._run(
            claude_message(tool_use_block("send_slack_alert", {"message": "m", "severity": "HIGH"}), stop="tool_use"),
            claude_message(text_block("done")),
        )
        assert result["alerts_sent"] == ["HIGH"]

    def test_agent_raises_on_max_iterations(self):
        with pytest.raises(RuntimeError, match="exceeded"):
            self._run(
                claude_message(tool_use_block("get_schedule_data", {"project_id": "PRJ-001"}), stop="tool_use"),
                max_iterations=3,
            )

    def test_cost_estimation(self):
        result, _ = self._run(claude_message(text_block("ok"), usage=(10_000, 1_000, 5_000, 0)))
        # sonnet-4-6: 10k*3 + 1k*15 + 5k*0.3 per 1M
        assert result["token_usage"]["estimated_cost_usd"] == pytest.approx(0.0465)

    def test_local_model_runs_through_same_loop(self):
        from delay_agent.agent import run_delay_agent
        provider = ScriptedProvider([("get_schedule_data", {"project_id": "PRJ-001"})], "Severity: HIGH")
        result = run_delay_agent("PRJ-001", provider=provider, mode="autonomous")
        assert result["summary"] == "Severity: HIGH" and result["tool_calls"] == 1

    def test_autonomous_agent_is_told_the_as_of_date(self, monkeypatch):
        """The model must judge the data as of AS_OF_DATE, not the real date it may know."""
        from delay_agent.agent import run_delay_agent
        monkeypatch.setenv("AS_OF_DATE", "2024-09-30")
        provider = ScriptedProvider([("list_defects", {"project_id": "PRJ-003"}),
                                     ("check_compliance", {"project_id": "PRJ-003"})], "Severity: CRITICAL")
        result = run_delay_agent("PRJ-003", provider=provider, mode="autonomous")
        assert "TODAY: 2024-09-30" in provider.calls[0]["system"]
        assert [s["tool"] for s in result["trace"]] == ["list_defects", "check_compliance"]
        assert all(s["ok"] for s in result["trace"])
