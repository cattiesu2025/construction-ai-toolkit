"""Critical Path Method (CPM) over the task dependency graph.

Two passes over a project's activity-on-node network:

* Baseline CPM (planned durations; each task starts no earlier than its planned start)
    forward pass   ES = max(planned start, EF of predecessors), EF = ES + duration
    backward pass  LF = min(LS of successors),   LS = LF - duration
    total float    TF = LS - ES   (days a task can slip without moving the project end)
    free float     FF = min(ES of successors) - EF  (slip that doesn't touch any successor)
    critical       TF == 0
  Planned starts are kept as constraints, so buffers the planner left between
  tasks count as float: a task with 48 days of float can finish 48 days late
  without moving the project end date.

* Forecast (status-date) schedule
    Completed tasks keep their actual finish, in-progress tasks finish at the date
    their current velocity projects, and not-started tasks start no earlier than
    today, their planned start, or their predecessors' forecast finish. The
    result is a forecast finish per task and for the whole project. A task's
    slip beyond its total float is exactly how far it pushes the project end.

The critical path is derived here instead of trusting a hand-maintained
`is_critical_path` flag: a flag can't stay consistent with the network as
durations and dependencies change, the computation always does.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from graphlib import CycleError, TopologicalSorter
from typing import Any

from core_tools import clock, data_layer


@dataclass(frozen=True)
class CPMResult:
    es: int
    ef: int
    ls: int
    lf: int
    total_float: int
    free_float: int

    @property
    def critical(self) -> bool:
        return self.total_float == 0


def critical_path(durations: dict[str, int], edges: list[tuple[str, str]],
                  earliest_start: dict[str, int] | None = None) -> dict[str, CPMResult]:
    """Run the forward and backward pass. Times are in days from project start (0).

    earliest_start optionally gives "start no earlier than" constraints (e.g. the
    planned start date): a task then starts at max(constraint, predecessors'
    finish), so buffers between planned dates count as float.

    Edges that reference a task outside `durations` are ignored. Raises
    ValueError if the network contains a cycle.
    """
    earliest_start = earliest_start or {}
    preds: dict[str, list[str]] = {t: [] for t in durations}
    succs: dict[str, list[str]] = {t: [] for t in durations}
    for p, s in edges:
        if p in durations and s in durations:
            preds[s].append(p)
            succs[p].append(s)

    try:
        order = list(TopologicalSorter(preds).static_order())
    except CycleError as exc:
        raise ValueError(f"Dependency cycle: {exc.args[1]}") from exc

    es: dict[str, int] = {}
    ef: dict[str, int] = {}
    for t in order:
        es[t] = max([earliest_start.get(t, 0), *(ef[p] for p in preds[t])])
        ef[t] = es[t] + durations[t]

    project_end = max(ef.values(), default=0)
    ls: dict[str, int] = {}
    lf: dict[str, int] = {}
    for t in reversed(order):
        lf[t] = min((ls[s] for s in succs[t]), default=project_end)
        ls[t] = lf[t] - durations[t]

    return {
        t: CPMResult(
            es=es[t], ef=ef[t], ls=ls[t], lf=lf[t],
            total_float=ls[t] - es[t],
            free_float=min((es[s] for s in succs[t]), default=project_end) - ef[t],
        )
        for t in durations
    }


def _d(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def forecast_finish(task: dict[str, Any], start_floor: date, today: date) -> date:
    """Forecast finish of one task given the earliest date it may start."""
    planned_start, planned_end = _d(task["planned_start"]), _d(task["planned_end"])
    duration = timedelta(days=(planned_end - planned_start).days)
    actual_start, actual_end = _d(task["actual_start"]), _d(task["actual_end"])
    progress = float(task["actual_progress_pct"] or 0)

    if actual_end or progress >= 100:
        return actual_end or planned_end
    if actual_start and progress > 0:
        days_per_pct = (today - actual_start).days / progress
        return today + timedelta(days=round(days_per_pct * (100 - progress)))
    if actual_start:  # started, no measurable progress: assume the full duration from today
        return today + duration
    return max(today, planned_start, start_floor) + duration


def project_schedule(project_id: str) -> dict[str, Any] | None:
    """CPM + forecast for a project. Returns None if the project has no tasks."""
    tasks = data_layer.tasks_for_project(project_id)
    if not tasks:
        return None
    by_id = {t["task_id"]: t for t in tasks}
    edges = [(p, s) for p, s in data_layer.edges_for_project(project_id) if p in by_id]
    durations = {
        t["task_id"]: (date.fromisoformat(t["planned_end"]) - date.fromisoformat(t["planned_start"])).days
        for t in tasks
    }
    project_start = min(date.fromisoformat(t["planned_start"]) for t in tasks)
    snet = {t["task_id"]: (date.fromisoformat(t["planned_start"]) - project_start).days for t in tasks}
    cpm = critical_path(durations, edges, snet)

    today = clock.today()
    preds: dict[str, list[str]] = {t: [] for t in by_id}
    for p, s in edges:
        preds[s].append(p)
    order = list(TopologicalSorter(preds).static_order())

    # Baseline: the same finish-to-start pass with nothing started. Comparing the
    # forecast against this (not against raw planned_end) keeps overlapping
    # planned dates in the source data from showing up as slip.
    baseline: dict[str, date] = {}
    forecast: dict[str, date] = {}
    for tid in order:
        t = by_id[tid]
        floor = max((baseline[p] for p in preds[tid]), default=date.min)
        baseline[tid] = max(date.fromisoformat(t["planned_start"]), floor) + timedelta(days=durations[tid])
        floor = max((forecast[p] for p in preds[tid]), default=date.min)
        forecast[tid] = forecast_finish(t, floor, today)

    planned_finish = max(baseline.values())
    forecast_end = max(forecast.values())

    task_rows = {}
    for tid, r in cpm.items():
        task_rows[tid] = {
            "task_id": tid,
            "is_critical_path": r.critical,
            "total_float_days": r.total_float,
            "free_float_days": r.free_float,
            "early_start": str(project_start + timedelta(days=r.es)),
            "late_finish": str(project_start + timedelta(days=r.lf)),
            "forecast_finish": str(forecast[tid]),
            "forecast_slip_days": (forecast[tid] - baseline[tid]).days,
        }

    return {
        "project_id": project_id,
        "as_of": str(today),
        "critical_path": [t for t in sorted(cpm, key=lambda t: (cpm[t].es, t)) if cpm[t].critical],
        "planned_finish": str(planned_finish),
        "forecast_finish": str(forecast_end),
        "project_slip_days": max(0, (forecast_end - planned_finish).days),
        "tasks": task_rows,
    }
