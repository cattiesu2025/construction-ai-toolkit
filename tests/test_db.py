"""Database layer: migrations, schema integrity, seeding."""
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import insert, select, func
from sqlalchemy.exc import IntegrityError

from core_tools import db, dbcli, schema


def test_migrations_match_schema_metadata():
    """Alembic head must produce exactly what core_tools.schema declares."""
    with db.get_engine().connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"include_name": schema.include_name})
        diff = compare_metadata(ctx, schema.metadata)
    assert diff == [], f"schema.py and migrations drifted: {diff}"


def test_seed_counts():
    with db.connect() as conn:
        counts = {t.name: conn.execute(select(func.count()).select_from(t)).scalar_one()
                  for t in schema.metadata.sorted_tables}
    assert counts == {
        "projects": 10, "tasks": 55, "defects": 17, "compliance_records": 35,
        "historical_delays": 13, "task_dependencies": 49,
        "climate_rain_days": 9 * 12, "duration_ratio_quantiles": 13 * 21,
        # loaded separately by `import-regulations`, never by seed
        "regulation_documents": 0, "regulation_clauses": 0, "clause_embeddings": 0,
    }


def test_init_is_idempotent(_test_database):
    assert dbcli.init(_test_database) is None  # already seeded -> no-op


def _task(**over):
    row = dict(task_id="TX1", project_id="PRJ-001", task_name="x", task_type="x",
               planned_start="2024-01-01", planned_end="2024-02-01", actual_progress_pct=0,
               assigned_crew="c", location="l", is_critical_path=False)
    row.update(over)
    from datetime import date
    for k in ("planned_start", "planned_end"):
        row[k] = date.fromisoformat(row[k])
    return row


@pytest.mark.parametrize("bad", [
    {"project_id": "PRJ-404"},                 # FK to projects
    {"actual_progress_pct": 140},              # progress 0..100
    {"planned_end": "2023-01-01"},             # end before start
])
def test_constraints_reject_bad_rows(bad):
    engine = db.get_engine()
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(insert(schema.tasks), [_task(**bad)])


def test_self_dependency_rejected():
    with pytest.raises(IntegrityError):
        with db.get_engine().begin() as conn:
            conn.execute(insert(schema.task_dependencies),
                         [{"predecessor_id": "T001", "successor_id": "T001"}])
