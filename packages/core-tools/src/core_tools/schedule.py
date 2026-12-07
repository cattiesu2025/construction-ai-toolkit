from datetime import date, timedelta
from typing import Any
from core_tools import data_layer


def get_schedule_data(project_id: str) -> dict[str, Any]:
    """Return planned vs actual schedule for all tasks in a project."""
    project_tasks = data_layer.tasks_for_project(project_id)

    if not project_tasks:
        return {"error": f"No tasks found for project {project_id}"}

    today = date.today().isoformat()
    records = []
    for row in project_tasks:
        planned_end = row["planned_end"]
        progress = row["actual_progress_pct"] or 0
        overdue = bool(planned_end and planned_end < today and float(progress) < 100)

        records.append({
            "task_id": row["task_id"],
            "task_name": row["task_name"],
            "task_type": row["task_type"],
            "planned_start": row["planned_start"],
            "planned_end": row["planned_end"],
            "actual_start": row["actual_start"],
            "actual_end": row["actual_end"],
            "progress_pct": float(progress),
            "is_critical_path": bool(row["is_critical_path"]),
            "overdue": overdue,
            "crew": row["assigned_crew"],
        })

    critical_overdue = [r for r in records if r["overdue"] and r["is_critical_path"]]
    return {
        "project_id": project_id,
        "total_tasks": len(records),
        "overdue_tasks": len([r for r in records if r["overdue"]]),
        "critical_path_overdue": len(critical_overdue),
        "tasks": records,
        "as_of": today,
    }


def analyze_progress_gap(task_id: str) -> dict[str, Any]:
    """Analyse the deviation between planned and actual progress for a task."""
    row = data_layer.get_task(task_id)

    if row is None:
        return {"error": f"Task {task_id} not found"}

    today = date.today()

    planned_start = date.fromisoformat(row["planned_start"])
    planned_end = date.fromisoformat(row["planned_end"])
    planned_duration = (planned_end - planned_start).days

    actual_start = date.fromisoformat(row["actual_start"]) if row["actual_start"] else None

    progress = float(row["actual_progress_pct"] or 0)

    # Expected progress based on elapsed time
    if actual_start:
        elapsed = (today - actual_start).days
        expected_pct = min(100.0, (elapsed / planned_duration) * 100) if planned_duration > 0 else 100.0
    else:
        elapsed = 0
        expected_pct = 0.0

    gap_pct = expected_pct - progress

    # Projected end date based on current velocity
    if progress > 0 and actual_start:
        days_per_pct = elapsed / progress
        remaining_pct = 100 - progress
        projected_end = today + timedelta(days=int(days_per_pct * remaining_pct))
        delay_days = max(0, (projected_end - planned_end).days)
    else:
        projected_end = None
        delay_days = 0

    downstream = _get_downstream_tasks(task_id, row["project_id"])

    return {
        "task_id": task_id,
        "task_name": row["task_name"],
        "task_type": row["task_type"],
        "is_critical_path": bool(row["is_critical_path"]),
        "planned_duration_days": planned_duration,
        "elapsed_days": elapsed,
        "progress_pct": progress,
        "expected_progress_pct": round(expected_pct, 1),
        "gap_pct": round(gap_pct, 1),
        "projected_end": str(projected_end) if projected_end else None,
        "planned_end": str(planned_end),
        "delay_days_estimate": delay_days,
        "downstream_tasks_at_risk": downstream,
        "notes": row["notes"] or "",
    }


def _get_downstream_tasks(task_id: str, project_id: str) -> list[str]:
    """Return names of tasks that haven't started yet in the same project (simplified dependency model)."""
    return data_layer.not_started_task_names(project_id, limit=3)
