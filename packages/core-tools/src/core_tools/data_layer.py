"""Data access layer for the tools: one function per question a tool asks.

Two owners behind one interface:
  * project data (projects, tasks, dependencies, defects, compliance) belongs to
    the app service and comes from core_tools.project_source;
  * benchmarks and climate belong to this service and are SQL over its own
    database (DATABASE_URL).
Every function returns plain dicts with JSON-friendly values (dates as ISO
strings, numerics as float), whichever source served them.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, select

from core_tools import db, project_source
from core_tools.schema import climate_rain_days, duration_ratio_quantiles, historical_delays


def _plain(value: Any) -> Any:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _all(stmt: Select) -> list[dict[str, Any]]:
    with db.connect() as conn:
        return [{k: _plain(v) for k, v in row.items()} for row in conn.execute(stmt).mappings()]


def _one(stmt: Select) -> dict[str, Any] | None:
    rows = _all(stmt.limit(1))
    return rows[0] if rows else None


# ---------------------------------------------------------------- project data
# Owned by the app service; read through core_tools.project_source. Every
# function returns fresh dicts, so callers may modify what they get.

def _copy(rows) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


def _snap(project_id: str) -> dict[str, Any] | None:
    return project_source.snapshot(project_id)


def list_project_ids() -> list[str]:
    return [p["project_id"] for p in project_source.list_projects()]


def list_projects() -> list[dict[str, Any]]:
    return _copy(project_source.list_projects())


def get_project(project_id: str) -> dict[str, Any] | None:
    snap = _snap(project_id)
    return dict(snap["project"]) if snap else None


def get_task(task_id: str) -> dict[str, Any] | None:
    rows = project_source.tasks_by_ids([task_id])
    return dict(rows[0]) if rows else None


def tasks_for_project(project_id: str) -> list[dict[str, Any]]:
    snap = _snap(project_id)
    return _copy(snap["tasks"]) if snap else []


def not_started_task_names(project_id: str, limit: int = 3) -> list[str]:
    return [t["task_name"] for t in tasks_for_project(project_id) if t["actual_progress_pct"] == 0][:limit]


def tasks_by_ids(task_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not task_ids:
        return {}
    return {r["task_id"]: dict(r) for r in project_source.tasks_by_ids(task_ids)}


def task_edges(task_id: str) -> tuple[list[str], list[str]]:
    """(predecessor ids, successor ids) of a task, each sorted."""
    task = get_task(task_id)
    if task is None:
        return [], []
    edges = edges_for_project(task["project_id"])
    preds = sorted(p for p, s in edges if s == task_id)
    succs = sorted(s for p, s in edges if p == task_id)
    return preds, succs


def edges_for_project(project_id: str) -> list[tuple[str, str]]:
    """All (predecessor, successor) edges whose successor belongs to the project."""
    snap = _snap(project_id)
    return sorted(tuple(e) for e in snap["dependencies"]) if snap else []


def defects_for_project(project_id: str, defect_type: str | None = None) -> list[dict[str, Any]]:
    snap = _snap(project_id)
    rows = snap["defects"] if snap else []
    return _copy(r for r in rows if defect_type is None or r["defect_type"] == defect_type)


def defect_summary(project_id: str) -> dict[str, Any]:
    """Totals, open count, cost and count per severity."""
    rows = defects_for_project(project_id)
    by_sev: dict[str, int] = {}
    for r in rows:
        by_sev[r["severity"]] = by_sev.get(r["severity"], 0) + 1
    return {
        "total": len(rows),
        "open": sum(1 for r in rows if r["status"] == "open"),
        "cost": float(sum(r["cost_to_fix_aud"] for r in rows)),
        "by_severity": by_sev,
    }


def compliance_for_project(project_id: str) -> list[dict[str, Any]]:
    snap = _snap(project_id)
    return _copy(snap["compliance"]) if snap else []


def search_regulations(keyword: str) -> list[dict[str, Any]]:
    """Distinct regulations (code, name, category) matching a keyword.

    Reference data only: the search is not project-scoped, so it must never
    return per-project columns (project_id, status, ...) from compliance records.
    """
    return _copy(project_source.regulation_register(keyword))


# ---------------------------------------------------------------- history

def historical_delay(task_type: str, city: str | None) -> dict[str, Any] | None:
    stmt = select(historical_delays).where(historical_delays.c.task_type == task_type)
    if city is not None:
        stmt = stmt.where(historical_delays.c.city == city)
    return _one(stmt.order_by(historical_delays.c.history_id))


# ---------------------------------------------------------------- reference data

def climate_month(location: str, month: int) -> dict[str, Any] | None:
    return _one(select(climate_rain_days).where(
        climate_rain_days.c.location == location, climate_rain_days.c.month == month))


def climate_months(location: str) -> list[dict[str, Any]]:
    return _all(select(climate_rain_days).where(climate_rain_days.c.location == location)
                .order_by(climate_rain_days.c.month))


def ratio_quantiles(task_type: str) -> list[dict[str, Any]]:
    """Quantiles 0..100 of actual/planned duration for a task type (empty if none)."""
    return _all(select(duration_ratio_quantiles)
                .where(duration_ratio_quantiles.c.task_type == task_type)
                .order_by(duration_ratio_quantiles.c.quantile))
