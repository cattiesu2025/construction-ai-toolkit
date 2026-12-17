"""Construction MCP server — renderers, prompts, and startup."""
from core_tools import compliance, schedule


def _project(project_id):
    return next((p for p in schedule.list_projects() if p["project_id"] == project_id), None)


class TestMCPResources:
    def test_project_summary_contains_project_name(self):
        from construction_mcp.resources import render_project_summary
        md = render_project_summary("PRJ-001", _project("PRJ-001"), schedule.get_schedule_data("PRJ-001"),
                                    compliance.check_compliance("PRJ-001"))
        assert "Harbour View Apartments" in md
        assert "Sydney" in md

    def test_project_summary_unknown(self):
        from construction_mcp.resources import render_project_summary
        assert "not found" in render_project_summary("PRJ-999", None, {}, {}).lower()

    def test_schedule_markdown_format(self):
        from construction_mcp.resources import render_schedule_markdown
        md = render_schedule_markdown(schedule.get_schedule_data("PRJ-002"))
        assert "|" in md
        assert "Progress" in md

    def test_compliance_checklist_shows_status(self):
        from construction_mcp.resources import render_compliance_checklist
        checklist = render_compliance_checklist("PRJ-002", compliance.check_compliance("PRJ-002"))
        assert "HIGH" in checklist or "MEDIUM" in checklist or "LOW" in checklist


class TestMCPPrompts:
    def test_daily_report_template_contains_project(self):
        from construction_mcp.prompts import daily_report
        prompt = daily_report("PRJ-001", _project("PRJ-001"))
        assert "PRJ-001" in prompt
        assert "Harbour View Apartments" in prompt

    def test_risk_assessment_template_has_steps(self):
        from construction_mcp.prompts import risk_assessment
        prompt = risk_assessment("PRJ-003", _project("PRJ-003"))
        assert "PRJ-003" in prompt
        assert "Melbourne" in prompt

    def test_prompts_work_without_project_details(self):
        from construction_mcp.prompts import daily_report, risk_assessment
        for project_id in ["PRJ-001", "PRJ-005", "PRJ-010"]:
            assert len(daily_report(project_id, None)) > 100
            assert len(risk_assessment(project_id, None)) > 100


class TestMCPServerImport:
    def test_server_can_be_imported(self):
        from construction_mcp.server import mcp
        assert mcp.name == "construction-tools"

    def test_every_registered_tool_is_exposed(self):
        import asyncio
        from construction_mcp.server import build_server
        from core_tools.registry import TOOLS
        server = build_server(require_auth=False)
        names = {t.name for t in asyncio.run(super(type(server), server).list_tools())}
        # get_all_defects is a Slack/agent convenience; MCP clients use find_defects_by_type.
        assert names == set(TOOLS) - {"get_all_defects"}


class TestMCPServerMain:
    def test_main_uses_streamable_http_when_port_set(self, monkeypatch):
        from unittest.mock import patch
        monkeypatch.setenv("PORT", "9001")
        import construction_mcp.server as srv
        monkeypatch.setattr(srv, "mcp", srv.mcp)  # main() may rebind it; restore after
        with patch.object(srv.SecureFastMCP, "run") as mock_run:
            srv.main()
            mock_run.assert_called_once_with(transport="streamable-http")
            assert srv.mcp.settings.port == 9001
            assert srv.mcp.settings.auth is not None, "HTTP mode must require auth"

    def test_main_uses_stdio_when_port_not_set(self, monkeypatch):
        from unittest.mock import patch
        monkeypatch.delenv("PORT", raising=False)
        with patch("construction_mcp.server.mcp.run") as mock_run:
            from construction_mcp.server import main
            main()
            mock_run.assert_called_once_with(transport="stdio")
