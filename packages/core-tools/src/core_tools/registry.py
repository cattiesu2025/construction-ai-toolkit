"""Single registry of the analysis tools the AI service exposes (POST /tools/{name}).

User-facing surfaces (web, Slack bot, MCP server) never call these directly:
they go through the app service's gateway (web/api, /api/tools), which
authorizes the call, forwards it to the AI service, which looks the tool up
here. The access policy for each tool lives in web/api/src/domain/policy.ts.
"""
from typing import Any, Callable

from core_tools import compliance, defects, forecast, regulations, schedule

TOOLS: dict[str, Callable[..., Any]] = {
    "list_projects": schedule.list_projects,
    "get_schedule_data": schedule.get_schedule_data,
    "analyze_progress_gap": schedule.analyze_progress_gap,
    "get_all_defects": defects.get_all_for_project,
    "find_defects_by_type": defects.find_by_type,
    "check_compliance": compliance.check_compliance,
    "lookup_regulation": compliance.lookup_regulation,
    "forecast_project": forecast.forecast_project,
    "search_regulations": regulations.search_regulations,
    "get_regulation_clause": regulations.get_regulation_clause,
}
