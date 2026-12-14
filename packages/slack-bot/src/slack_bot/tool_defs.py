import slack_bot.config  # noqa: F401

ALL_TOOLS: list[dict] = [
    {
        "name": "list_projects",
        "description": "List every project the user can access, with name, client, city, type, manager, start and planned end dates, and status as of today (not_started, in_progress, completed). Use it when asked which projects exist or are running.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_schedule_data",
        "description": "Get planned vs actual progress for all tasks in a construction project.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "Project ID e.g. PRJ-001"}
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "analyze_progress_gap",
        "description": "Analyse deviation between planned and actual progress for a specific task, returning delay estimate and downstream impact.",
        "input_schema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task ID e.g. T003"}
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "get_all_defects",
        "description": "Return a summary of all defects for a project grouped by severity.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "Project ID e.g. PRJ-001"}
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "find_defects_by_type",
        "description": "Find all defects of a specific type in a project.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "Project ID e.g. PRJ-001"},
                "defect_type": {
                    "type": "string",
                    "enum": ["structural", "electrical", "plumbing", "finish", "civil"],
                    "description": "Type of defect to filter by",
                },
            },
            "required": ["project_id", "defect_type"],
        },
    },
    {
        "name": "check_compliance",
        "description": "Check compliance status for a project against all registered regulations.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "Project ID e.g. PRJ-001"}
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "lookup_regulation",
        "description": ("Search the regulation register by keyword: returns code, name and category of "
                        "matching regulations. No project status; use check_compliance for that."),
        "input_schema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "Keyword to search e.g. 'asbestos', 'fire'"}
            },
            "required": ["keyword"],
        },
    },
    {
        "name": "forecast_project",
        "description": "Monte Carlo forecast of a project's finish date (P10/P50/P80/P90), the probability of finishing by the planned date, and, with on_date, which tasks are likely in progress that day. Based on real project data adjusted for the city's seasonal rain days.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "Project ID e.g. PRJ-001"},
                "on_date": {"type": "string", "description": "Optional ISO date e.g. 2025-03-01"},
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "search_regulations",
        "description": ("Search the text of Australian work health and safety regulations (WHS Regulations "
                        "2011, the model the states follow) for clauses relevant to a question, e.g. asbestos "
                        "removal, falls, excavation, scaffolding licences, safe work method statements. Returns "
                        "clauses with their clause_id, heading and text. Quote and cite clause_ids from the "
                        "results only; if it returns no results, say the loaded regulations do not cover it."),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "The question in plain words"},
                "top_k": {"type": "integer", "description": "Number of clauses, 1-10 (default 5)"},
                "source": {"type": "string", "enum": ["WHS", "NCC"],
                           "description": "Limit to one source (NCC only where loaded locally)"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_regulation_clause",
        "description": "Full text of one regulation clause by clause_id (e.g. WHSR2011-R291) or ref (R291).",
        "input_schema": {
            "type": "object",
            "properties": {
                "clause_id": {"type": "string", "description": "clause_id or clause ref"}
            },
            "required": ["clause_id"],
        },
    },
]

_TOOL_INDEX: dict[str, dict] = {t["name"]: t for t in ALL_TOOLS}


def filter_tools(allowed_names: list[str]) -> list[dict]:
    return [_TOOL_INDEX[name] for name in allowed_names if name in _TOOL_INDEX]
