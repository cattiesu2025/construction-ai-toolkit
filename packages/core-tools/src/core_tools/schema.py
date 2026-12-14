"""Relational schema (SQLAlchemy Core). Portable across PostgreSQL and SQLite.

Alembic migrations in core_tools/migrations are the source of truth for the
deployed schema; this metadata must stay in sync with them (a test checks it).
"""
from sqlalchemy import (
    Boolean, CheckConstraint, Column, Date, Float, ForeignKey, Index, Integer,
    MetaData, Numeric, String, Table, Text,
)

metadata = MetaData(naming_convention={
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
})

projects = Table(
    "projects", metadata,
    Column("project_id", String(20), primary_key=True),
    Column("project_name", String(200), nullable=False),
    Column("client", String(200), nullable=False),
    Column("location", String(200), nullable=False),
    Column("city", String(100), nullable=False),
    Column("latitude", Float, nullable=False),
    Column("longitude", Float, nullable=False),
    Column("start_date", Date, nullable=False),
    Column("planned_end_date", Date, nullable=False),
    Column("budget_aud", Numeric(14, 2), nullable=False),
    Column("project_type", String(100), nullable=False),
    Column("project_manager", String(200), nullable=False),
)

tasks = Table(
    "tasks", metadata,
    Column("task_id", String(20), primary_key=True),
    Column("project_id", String(20), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False),
    Column("task_name", String(200), nullable=False),
    Column("task_type", String(100), nullable=False),
    Column("planned_start", Date, nullable=False),
    Column("planned_end", Date, nullable=False),
    Column("actual_start", Date),
    Column("actual_end", Date),
    Column("actual_progress_pct", Float, nullable=False, server_default="0"),
    Column("assigned_crew", String(100), nullable=False),
    Column("location", String(200), nullable=False),
    Column("is_critical_path", Boolean, nullable=False, server_default="false"),
    Column("notes", Text),
    CheckConstraint("actual_progress_pct BETWEEN 0 AND 100", name="progress_range"),
    CheckConstraint("planned_end >= planned_start", name="planned_dates"),
    Index("ix_tasks_project_id", "project_id"),
    Index("ix_tasks_project_id_assigned_crew", "project_id", "assigned_crew"),
)

task_dependencies = Table(
    "task_dependencies", metadata,
    Column("predecessor_id", String(20), ForeignKey("tasks.task_id", ondelete="CASCADE"), primary_key=True),
    Column("successor_id", String(20), ForeignKey("tasks.task_id", ondelete="CASCADE"), primary_key=True),
    CheckConstraint("predecessor_id <> successor_id", name="no_self_edge"),
    Index("ix_task_dependencies_successor_id", "successor_id"),
)

defects = Table(
    "defects", metadata,
    Column("defect_id", String(20), primary_key=True),
    Column("project_id", String(20), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False),
    Column("task_id", String(20), ForeignKey("tasks.task_id", ondelete="SET NULL")),
    Column("defect_type", String(30), nullable=False),
    Column("severity", String(20), nullable=False),
    Column("description", Text, nullable=False),
    Column("reported_date", Date, nullable=False),
    Column("resolved_date", Date),
    Column("status", String(20), nullable=False),
    Column("reported_by", String(200), nullable=False),
    Column("cost_to_fix_aud", Numeric(14, 2), nullable=False, server_default="0"),
    CheckConstraint("defect_type IN ('structural','electrical','plumbing','finish','civil')", name="defect_type"),
    CheckConstraint("severity IN ('critical','high','medium','low')", name="severity"),
    CheckConstraint("status IN ('open','resolved')", name="status"),
    Index("ix_defects_project_id_defect_type", "project_id", "defect_type"),
)

compliance_records = Table(
    "compliance_records", metadata,
    Column("compliance_id", String(20), primary_key=True),
    Column("project_id", String(20), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False),
    Column("regulation_code", String(50), nullable=False),
    Column("regulation_name", String(200), nullable=False),
    Column("category", String(100), nullable=False),
    Column("status", String(20), nullable=False),
    Column("last_checked", Date, nullable=False),
    Column("due_date", Date, nullable=False),
    Column("responsible_party", String(200), nullable=False),
    Column("notes", Text),
    CheckConstraint("status IN ('compliant','non_compliant','in_review')", name="status"),
    Index("ix_compliance_records_project_id", "project_id"),
)

historical_delays = Table(
    "historical_delays", metadata,
    Column("history_id", String(20), primary_key=True),
    Column("task_type", String(100), nullable=False),
    Column("city", String(100), nullable=False),
    Column("avg_delay_days", Integer, nullable=False),
    Column("delay_frequency_pct", Float, nullable=False),
    Column("common_causes", Text, nullable=False),  # ';'-separated
    Column("season", String(20), nullable=False),
    Column("sample_size", Integer, nullable=False),
    Column("p90_delay_days", Integer, nullable=False),
    Index("ix_historical_delays_task_type_city", "task_type", "city"),
)

# Reference data (rebuilt from public sources, reloaded on every `init`/`seed`).

climate_rain_days = Table(
    "climate_rain_days", metadata,
    Column("location", String(100), primary_key=True),
    Column("month", Integer, primary_key=True),
    Column("country", String(2), nullable=False),
    Column("rain_day_prob", Float, nullable=False),   # share of days with >= 1 mm
    Column("mean_rain_days", Float, nullable=False),
    Column("years", String(20), nullable=False),
    CheckConstraint("month BETWEEN 1 AND 12", name="month"),
    CheckConstraint("rain_day_prob BETWEEN 0 AND 1", name="rain_day_prob"),
)

duration_ratio_quantiles = Table(
    "duration_ratio_quantiles", metadata,
    Column("task_type", String(100), primary_key=True),   # 'all' = every classified activity
    Column("quantile", Integer, primary_key=True),        # 0, 5, ..., 100
    Column("ratio", Float, nullable=False),               # actual / planned duration
    Column("sample_size", Integer, nullable=False),
    Column("projects", Integer, nullable=False),
    CheckConstraint("quantile BETWEEN 0 AND 100", name="quantile"),
    CheckConstraint("ratio > 0", name="ratio"),
)
