import json
import math
from pathlib import Path

from core_tools.data_layer import tasks as load_tasks

_DEP_FILE = Path(__file__).parents[4] / "data" / "task_dependencies.json"


def _load_graph() -> dict:
    return json.loads(_DEP_FILE.read_text())


def get_task_dependencies(task_id: str) -> dict:
    """Return predecessor and successor tasks for a given task, with cascade risk assessment.

    Cascade risk is determined by whether any successor sits on the critical path:
      - NONE   : no successors — delay is self-contained
      - LOW    : successors exist but none are on the critical path
      - HIGH   : at least one successor is on the critical path
    """
    graph = _load_graph()
    if task_id not in graph:
        return {"error": f"Task {task_id} not found in dependency graph"}

    df = load_tasks()
    task_map = df.set_index("task_id").to_dict("index")

    node = graph[task_id]
    predecessors = node["predecessors"]
    successors = node["successors"]

    def _is_set(val) -> bool:
        """Return True if val is a non-empty, non-NaN value."""
        if val is None:
            return False
        try:
            return not math.isnan(float(val))
        except (TypeError, ValueError):
            return bool(val)

    def _detail(tid: str) -> dict:
        t = task_map.get(tid, {})
        return {
            "task_id": tid,
            "task_name": t.get("task_name", "unknown"),
            "is_critical_path": bool(t.get("is_critical_path", False)),
            "actual_progress_pct": int(t.get("actual_progress_pct", 0)),
            "has_started": _is_set(t.get("actual_start")),
        }

    this_task = task_map.get(task_id, {})
    is_completed = _is_set(this_task.get("actual_end"))

    successor_details = [_detail(tid) for tid in successors]
    predecessor_details = [_detail(tid) for tid in predecessors]

    critical_successors = [s for s in successor_details if s["is_critical_path"]]

    # For completed tasks: if all successors have already started, the delay was absorbed.
    if is_completed and all(s["has_started"] for s in successor_details) and successor_details:
        cascade_risk = "ABSORBED"
        cascade_summary = "Task is complete and all successors have already started — delay was absorbed, no ongoing cascade."
    elif not successors:
        cascade_risk = "NONE"
        cascade_summary = "No downstream tasks — any delay is self-contained."
    elif critical_successors:
        unstarted_critical = [s for s in critical_successors if not s["has_started"]]
        if unstarted_critical:
            names = ", ".join(s["task_name"] for s in unstarted_critical)
            cascade_risk = "HIGH"
            cascade_summary = f"Delay will block critical-path task(s) not yet started: {names}"
        else:
            cascade_risk = "ABSORBED"
            cascade_summary = "Critical-path successors have already started — delay was partially absorbed."
    else:
        unstarted = [s for s in successor_details if not s["has_started"]]
        if unstarted:
            names = ", ".join(s["task_name"] for s in unstarted)
            cascade_risk = "LOW"
            cascade_summary = f"Non-critical downstream tasks not yet started: {names}"
        else:
            cascade_risk = "ABSORBED"
            cascade_summary = "All downstream tasks have already started — delay was absorbed."

    return {
        "task_id": task_id,
        "is_completed": is_completed,
        "predecessors": predecessor_details,
        "successors": successor_details,
        "cascade_risk": cascade_risk,
        "cascade_summary": cascade_summary,
    }
