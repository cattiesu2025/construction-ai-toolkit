"""The AI service's database: migrations, schema integrity, seeding.

Project tables (and their constraints) belong to the app service; they are
tested there (web/api) and must not exist here.
"""
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, select, func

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
        "historical_delays": 13,
        "climate_rain_days": 9 * 12, "duration_ratio_quantiles": 13 * 21,
        # loaded separately by `import-regulations`, never by seed
        "regulation_documents": 0, "regulation_clauses": 0, "clause_embeddings": 0,
    }


def test_init_is_idempotent(_test_database):
    assert dbcli.init(_test_database) is None  # already seeded -> no-op


def test_project_tables_are_not_in_the_ai_database():
    tables = set(inspect(db.get_engine()).get_table_names())
    assert not tables & {"projects", "tasks", "task_dependencies", "defects", "compliance_records"}
