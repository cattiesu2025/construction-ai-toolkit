from core_tools import cpm, data_layer


def get_task_dependencies(task_id: str) -> dict:
    """Return predecessor and successor tasks for a given task, with cascade risk assessment.

    Float and slip come from a CPM pass over the project's dependency graph
    (core_tools.cpm), not from a stored flag. Cascade risk compares the task's
    forecast slip with its float:
      - HIGH     : slip exceeds total float — the project end date moves
      - LOW      : slip exceeds free float — successors start late, but float absorbs it
      - NONE     : no successors and the project end is unaffected
      - ABSORBED : task complete, or its slip fits within free float
    """
    task = data_layer.get_task(task_id)
    if task is None:
        return {"error": f"Task {task_id} not found in dependency graph"}
    sched = cpm.project_schedule(task["project_id"])["tasks"]

    predecessors, successors = data_layer.task_edges(task_id)
    task_map = data_layer.tasks_by_ids([task_id, *predecessors, *successors])

    def _is_set(val) -> bool:
        return bool(val)

    def _detail(tid: str) -> dict:
        t = task_map.get(tid, {})
        return {
            "task_id": tid,
            "task_name": t.get("task_name", "unknown"),
            "is_critical_path": sched[tid]["is_critical_path"] if tid in sched else False,
            "total_float_days": sched[tid]["total_float_days"] if tid in sched else None,
            "actual_progress_pct": int(t.get("actual_progress_pct") or 0),
            "has_started": _is_set(t.get("actual_start")),
        }

    this_task = task_map.get(task_id, {})
    is_completed = _is_set(this_task.get("actual_end"))

    successor_details = [_detail(tid) for tid in successors]
    predecessor_details = [_detail(tid) for tid in predecessors]

    own = sched[task_id]
    slip = own["forecast_slip_days"]
    impact = max(0, slip - own["total_float_days"])
    unstarted = [s["task_name"] for s in successor_details if not s["has_started"]]

    if is_completed:
        cascade_risk = "ABSORBED"
        cascade_summary = "Task is complete — any overrun is already reflected in its successors."
    elif impact > 0:
        cascade_risk = "HIGH"
        target = f"blocking {', '.join(unstarted)}" if unstarted else "as the final task"
        cascade_summary = (f"Forecast {slip} days late with {own['total_float_days']} days of float: "
                           f"moves the project end date by {impact} days ({target}).")
    elif not successors:
        cascade_risk = "NONE"
        cascade_summary = "No downstream tasks and the project end date is unaffected."
    elif slip > own["free_float_days"]:
        cascade_risk = "LOW"
        cascade_summary = (f"Forecast {slip} days late: delays the start of {', '.join(unstarted) or 'successors'}, "
                           f"but {own['total_float_days']} days of float protect the project end date.")
    else:
        cascade_risk = "ABSORBED"
        cascade_summary = f"Forecast slip of {slip} days fits within {own['free_float_days']} days of free float."

    return {
        "task_id": task_id,
        "is_completed": is_completed,
        "is_critical_path": own["is_critical_path"],
        "total_float_days": own["total_float_days"],
        "forecast_slip_days": own["forecast_slip_days"],
        "free_float_days": own["free_float_days"],
        "project_impact_days": impact,
        "predecessors": predecessor_details,
        "successors": successor_details,
        "cascade_risk": cascade_risk,
        "cascade_summary": cascade_summary,
    }
