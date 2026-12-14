"""Data access layer: parameterised SQL queries over the construction database.

Every function filters in the database (WHERE project_id = :id ...) instead of
loading whole tables, and returns plain dicts with JSON-friendly values
(dates as ISO strings, numerics as float) so tool output is backend-agnostic.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, or_, select

from core_tools import db
from core_tools.schema import (
    climate_rain_days, compliance_records, defects, duration_ratio_quantiles,
    historical_delays, projects, task_dependencies, tasks,
)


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


# ---------------------------------------------------------------- projects

def list_project_ids() -> list[str]:
    return [r["project_id"] for r in _all(select(projects.c.project_id).order_by(projects.c.project_id))]


def list_projects() -> list[dict[str, Any]]:
    return _all(select(projects).order_by(projects.c.project_id))


def get_project(project_id: str) -> dict[str, Any] | None:
    return _one(select(projects).where(projects.c.project_id == project_id))


# ---------------------------------------------------------------- tasks

def get_task(task_id: str) -> dict[str, Any] | None:
    return _one(select(tasks).where(tasks.c.task_id == task_id))


def tasks_for_project(project_id: str) -> list[dict[str, Any]]:
    return _all(select(tasks).where(tasks.c.project_id == project_id).order_by(tasks.c.task_id))


def not_started_task_names(project_id: str, limit: int = 3) -> list[str]:
    stmt = (
        select(tasks.c.task_name)
        .where(tasks.c.project_id == project_id, tasks.c.actual_progress_pct == 0)
        .order_by(tasks.c.task_id)
        .limit(limit)
    )
    return [r["task_name"] for r in _all(stmt)]


def tasks_by_ids(task_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not task_ids:
        return {}
    return {r["task_id"]: r for r in _all(select(tasks).where(tasks.c.task_id.in_(task_ids)))}


def task_edges(task_id: str) -> tuple[list[str], list[str]]:
    """(predecessor ids, successor ids) of a task, each sorted."""
    preds = _all(select(task_dependencies.c.predecessor_id)
                 .where(task_dependencies.c.successor_id == task_id)
                 .order_by(task_dependencies.c.predecessor_id))
    succs = _all(select(task_dependencies.c.successor_id)
                 .where(task_dependencies.c.predecessor_id == task_id)
                 .order_by(task_dependencies.c.successor_id))
    return [r["predecessor_id"] for r in preds], [r["successor_id"] for r in succs]


def edges_for_project(project_id: str) -> list[tuple[str, str]]:
    """All (predecessor, successor) edges whose successor belongs to the project."""
    stmt = (select(task_dependencies.c.predecessor_id, task_dependencies.c.successor_id)
            .join(tasks, tasks.c.task_id == task_dependencies.c.successor_id)
            .where(tasks.c.project_id == project_id)
            .order_by(task_dependencies.c.predecessor_id, task_dependencies.c.successor_id))
    return [(r["predecessor_id"], r["successor_id"]) for r in _all(stmt)]


# ---------------------------------------------------------------- defects

def defects_for_project(project_id: str, defect_type: str | None = None) -> list[dict[str, Any]]:
    stmt = select(defects).where(defects.c.project_id == project_id)
    if defect_type is not None:
        stmt = stmt.where(defects.c.defect_type == defect_type)
    return _all(stmt.order_by(defects.c.defect_id))


def defect_summary(project_id: str) -> dict[str, Any]:
    """Aggregates computed in SQL: totals, open count, cost, count per severity."""
    with db.connect() as conn:
        total, open_, cost = conn.execute(
            select(
                func.count(),
                func.count().filter(defects.c.status == "open"),
                func.coalesce(func.sum(defects.c.cost_to_fix_aud), 0),
            ).where(defects.c.project_id == project_id)
        ).one()
        by_sev = dict(conn.execute(
            select(defects.c.severity, func.count())
            .where(defects.c.project_id == project_id)
            .group_by(defects.c.severity)
        ).all())
    return {"total": total, "open": open_, "cost": float(cost), "by_severity": by_sev}


# ---------------------------------------------------------------- compliance

def compliance_for_project(project_id: str) -> list[dict[str, Any]]:
    return _all(select(compliance_records)
                .where(compliance_records.c.project_id == project_id)
                .order_by(compliance_records.c.compliance_id))


def search_regulations(keyword: str) -> list[dict[str, Any]]:
    """Distinct regulations (code, name, category) matching a keyword.

    Reference data only: the search is not project-scoped, so it must never
    return per-project columns (project_id, status, ...) from compliance_records.
    """
    # Escape LIKE wildcards so user input is matched literally.
    escaped = keyword.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    cols = (compliance_records.c.regulation_code, compliance_records.c.regulation_name,
            compliance_records.c.category)
    stmt = (select(*cols)
            .where(or_(*(func.lower(c).like(pattern, escape="\\") for c in cols)))
            .distinct()
            .order_by(compliance_records.c.regulation_code))
    return _all(stmt)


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
