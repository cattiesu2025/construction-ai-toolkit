"""MCP resource renderers — markdown views of tool results.

Pure functions: server.py fetches the data through the app service's gateway
(which authorizes every call) and passes it in.
"""
from __future__ import annotations

from typing import Any


def render_project_summary(project_id: str, project: dict[str, Any] | None,
                           schedule: dict[str, Any], comp: dict[str, Any]) -> str:
    if project is None:
        return f"Project {project_id} not found."
    lines = [
        f"# Project: {project['project_name']} ({project_id})",
        f"**Client:** {project['client']}",
        f"**City:** {project['city']}",
        f"**Type:** {project['project_type']}",
        f"**Timeline:** {project['start_date']} → {project['planned_end_date']} ({project['status'].replace('_', ' ')})",
        f"**Project Manager:** {project['project_manager']}",
        "",
        "## Schedule Status",
        f"- Total tasks: {schedule['total_tasks']}",
        f"- Overdue tasks: {schedule['overdue_tasks']}",
        f"- Critical path overdue: {schedule['critical_path_overdue']}",
        "",
        "## Compliance Status",
        f"- Risk level: **{comp['compliance_risk']}**",
        f"- Compliant: {comp['compliant']} | Non-compliant: {comp['non_compliant']} | In review: {comp['in_review']}",
    ]
    if comp["non_compliant_items"]:
        lines += ["", "### Non-Compliant Items"]
        for item in comp["non_compliant_items"]:
            lines.append(f"- **{item['regulation_code']}**: {item['regulation_name']} ({item['responsible_party']})")
    return "\n".join(lines)


def render_schedule_markdown(data: dict[str, Any]) -> str:
    """Render get_schedule_data output (possibly crew-scoped) as markdown."""
    if "error" in data:
        return data["error"]
    lines = [
        f"# Schedule — {data['project_id']}",
        f"*As of {data['as_of']} | {data['overdue_tasks']}/{data['total_tasks']} overdue*",
        "",
        "| Task | Type | Planned End | Progress | Critical | Overdue |",
        "|------|------|-------------|----------|----------|---------|",
    ]
    for t in data["tasks"]:
        overdue_flag = "⚠️" if t["overdue"] else ""
        critical_flag = "✓" if t["is_critical_path"] else ""
        lines.append(
            f"| {t['task_name']} | {t['task_type']} | {t['planned_end']} | {t['progress_pct']:.0f}% "
            f"| {critical_flag} | {overdue_flag} |"
        )
    return "\n".join(lines)


def render_compliance_checklist(project_id: str, comp: dict[str, Any]) -> str:
    if "error" in comp:
        return comp["error"]
    lines = [
        f"# Compliance Checklist — {project_id}",
        f"**Overall Risk: {comp['compliance_risk']}** | {comp['compliant']} compliant | "
        f"{comp['non_compliant']} non-compliant | {comp['in_review']} in review",
        "",
    ]
    for icon, key in (("❌", "non_compliant_items"), ("🔄", "in_review_items")):
        for item in comp.get(key, []):
            lines.append(f"{icon} **{item['regulation_code']}** — {item['regulation_name']}")
            if item["notes"]:
                lines.append(f"  > {item['notes']}")
    return "\n".join(lines)


def render_clause_markdown(clause: dict[str, Any]) -> str:
    if "error" in clause:
        return clause["error"]
    return "\n".join([
        f"# {clause['clause_ref']} {clause['heading']}",
        f"*{clause['document']} — {clause['path']}*",
        "",
        clause["text"],
        "",
        f"<sub>{clause['attribution']}</sub>",
    ])
