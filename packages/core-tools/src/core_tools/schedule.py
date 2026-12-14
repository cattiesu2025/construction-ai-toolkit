from datetime import date, timedelta
from typing import Any
from core_tools import clock, cpm, data_layer


def list_projects() -> list[dict[str, Any]]:
    """Every project with its status as of today: not_started, in_progress or completed."""
    today = clock.today().isoformat()
    out = []
    for p in data_layer.list_projects():
        tasks = data_layer.tasks_for_project(p["project_id"])
        if str(p["start_date"]) > today:
            status = "not_started"
        elif tasks and all(float(t["actual_progress_pct"] or 0) >= 100 for t in tasks):
            status = "completed"
        else:
            status = "in_progress"
        out.append({
            "project_id": p["project_id"],
            "project_name": p["project_name"],
            "client": p["client"],
            "city": p["city"],
            "project_type": p["project_type"],
            "project_manager": p["project_manager"],
            "start_date": str(p["start_date"]),
            "planned_end_date": str(p["planned_end_date"]),
            "status": status,
        })
    return out


def get_schedule_data(project_id: str) -> dict[str, Any]:
    """Return planned vs actual schedule for all tasks in a project."""
    project_tasks = data_layer.tasks_for_project(project_id)

    if not project_tasks:
        return {"error": f"No tasks found for project {project_id}"}

    today = clock.today().isoformat()
    sched = cpm.project_schedule(project_id)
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
            "is_critical_path": sched["tasks"][row["task_id"]]["is_critical_path"],
            "total_float_days": sched["tasks"][row["task_id"]]["total_float_days"],
            "overdue": overdue,
            "crew": row["assigned_crew"],
        })

    critical_overdue = [r for r in records if r["overdue"] and r["is_critical_path"]]
    return {
        "project_id": project_id,
        "total_tasks": len(records),
        "overdue_tasks": len([r for r in records if r["overdue"]]),
        "critical_path_overdue": len(critical_overdue),
        "critical_path": sched["critical_path"],
        "planned_finish": sched["planned_finish"],
        "forecast_finish": sched["forecast_finish"],
        "project_slip_days": sched["project_slip_days"],
        "tasks": records,
        "as_of": today,
    }


def progress_metrics(planned_start: date, planned_end: date, actual_start: date | None,
                     progress: float, today: date) -> dict[str, Any]:
    """Progress gap and velocity projection for one task (no database access).

    Shared by analyze_progress_gap and the rule backtest on real projects, so
    both grade with exactly the same numbers.
    """
    planned_duration = (planned_end - planned_start).days
    # Expected progress based on elapsed time
    if actual_start:
        elapsed = (today - actual_start).days
        expected_pct = min(100.0, (elapsed / planned_duration) * 100) if planned_duration > 0 else 100.0
    else:
        elapsed = 0
        expected_pct = 0.0

    # Projected end date based on current velocity
    if progress > 0 and actual_start:
        days_per_pct = elapsed / progress
        projected_end = today + timedelta(days=int(days_per_pct * (100 - progress)))
        delay_days = max(0, (projected_end - planned_end).days)
        # The task's own slip: projected duration vs planned duration, so a
        # late start inherited from predecessors is not counted twice (the
        # CPM cascade rule judges that). Compared with the historical P90.
        overrun_days = max(0, (projected_end - actual_start).days - planned_duration)
    else:
        projected_end = None
        delay_days = 0
        overrun_days = 0
    return {"planned_duration_days": planned_duration, "elapsed_days": elapsed,
            "expected_pct": expected_pct, "gap_pct": expected_pct - progress,
            "projected_end": projected_end, "delay_days": delay_days, "overrun_days": overrun_days}


def analyze_progress_gap(task_id: str) -> dict[str, Any]:
    """Analyse the deviation between planned and actual progress for a task."""
    row = data_layer.get_task(task_id)

    if row is None:
        return {"error": f"Task {task_id} not found"}

    planned_start = date.fromisoformat(row["planned_start"])
    planned_end = date.fromisoformat(row["planned_end"])
    actual_start = date.fromisoformat(row["actual_start"]) if row["actual_start"] else None
    progress = float(row["actual_progress_pct"] or 0)
    m = progress_metrics(planned_start, planned_end, actual_start, progress, clock.today())
    planned_duration, elapsed = m["planned_duration_days"], m["elapsed_days"]
    expected_pct, gap_pct = m["expected_pct"], m["gap_pct"]
    projected_end, delay_days, overrun_days = m["projected_end"], m["delay_days"], m["overrun_days"]

    downstream = _get_downstream_tasks(task_id, row["project_id"])

    return {
        "task_id": task_id,
        "task_name": row["task_name"],
        "task_type": row["task_type"],
        "is_critical_path": cpm.project_schedule(row["project_id"])["tasks"][task_id]["is_critical_path"],
        "planned_duration_days": planned_duration,
        "elapsed_days": elapsed,
        "progress_pct": progress,
        "expected_progress_pct": round(expected_pct, 1),
        "gap_pct": round(gap_pct, 1),
        "projected_end": str(projected_end) if projected_end else None,
        "planned_end": str(planned_end),
        "delay_days_estimate": delay_days,
        "overrun_days_estimate": overrun_days,
        "downstream_tasks_at_risk": downstream,
        "notes": row["notes"] or "",
    }


def _get_downstream_tasks(task_id: str, project_id: str) -> list[str]:
    """Return names of tasks that haven't started yet in the same project (simplified dependency model)."""
    return data_layer.not_started_task_names(project_id, limit=3)
