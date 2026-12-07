from typing import Any
from core_tools import data_layer


def find_by_type(project_id: str, defect_type: str) -> list[dict[str, Any]]:
    """Find all defects of a specific type in a project.

    Args:
        project_id: Project identifier e.g. 'PRJ-001'
        defect_type: One of 'structural', 'electrical', 'plumbing', 'finish', 'civil'
    """
    return [
        {
            "defect_id": row["defect_id"],
            "task_id": row["task_id"],
            "severity": row["severity"],
            "description": row["description"],
            "reported_date": row["reported_date"],
            "resolved_date": row["resolved_date"],
            "status": row["status"],
            "cost_to_fix_aud": float(row["cost_to_fix_aud"] or 0),
        }
        for row in data_layer.defects_for_project(project_id, defect_type)
    ]


def get_all_for_project(project_id: str) -> dict[str, Any]:
    """Return summary of all defects for a project grouped by severity."""
    summary = data_layer.defect_summary(project_id)
    if summary["total"] == 0:
        return {"project_id": project_id, "total": 0, "by_severity": {}}

    by_severity = {
        sev: summary["by_severity"][sev]
        for sev in ["critical", "high", "medium", "low"]
        if summary["by_severity"].get(sev)
    }
    return {
        "project_id": project_id,
        "total": summary["total"],
        "open": summary["open"],
        "by_severity": by_severity,
        "total_remediation_cost_aud": summary["cost"],
    }
