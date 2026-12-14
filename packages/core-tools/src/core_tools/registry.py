"""Single registry of the business tools every surface (Slack bot, MCP server) may expose.

Surfaces never call core_tools functions directly for user-initiated requests —
they go through core_tools.authz.guarded_call, which looks tools up here.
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
