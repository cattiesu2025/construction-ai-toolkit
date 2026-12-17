from typing import Any
from core_tools import data_layer


def check_compliance(project_id: str) -> dict[str, Any]:
    """Check compliance status for a project against all registered regulations."""
    project_compliance = data_layer.compliance_for_project(project_id)

    if not project_compliance:
        return {"error": f"No compliance records for project {project_id}"}

    by_status: dict[str, list] = {"compliant": [], "non_compliant": [], "in_review": []}
    for row in project_compliance:
        status = row["status"]
        entry = {
            "regulation_code": row["regulation_code"],
            "regulation_name": row["regulation_name"],
            "category": row["category"],
            "due_date": row["due_date"],
            "responsible_party": row["responsible_party"],
            "notes": row["notes"] or "",
        }
        if status in by_status:
            by_status[status].append(entry)

    risk_level = "LOW"
    if by_status["non_compliant"]:
        risk_level = "HIGH"
    elif by_status["in_review"]:
        risk_level = "MEDIUM"

    return {
        "project_id": project_id,
        "total_requirements": len(project_compliance),
        "compliant": len(by_status["compliant"]),
        "non_compliant": len(by_status["non_compliant"]),
        "in_review": len(by_status["in_review"]),
        "compliance_risk": risk_level,
        "non_compliant_items": by_status["non_compliant"],
        "in_review_items": by_status["in_review"],
    }


def lookup_regulation(keyword: str) -> list[dict[str, Any]]:
    """Search the regulation register (code, name, category) by keyword.

    Not project-scoped (TOOL_SCOPE is null in the app service's policy), so it returns no project
    data; a project's compliance status comes from check_compliance, which is.
    """
    return [
        {
            "regulation_code": row["regulation_code"],
            "regulation_name": row["regulation_name"],
            "category": row["category"],
        }
        for row in data_layer.search_regulations(keyword)
    ]
