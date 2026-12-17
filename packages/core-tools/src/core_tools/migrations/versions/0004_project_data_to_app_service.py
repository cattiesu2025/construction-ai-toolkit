"""project data moves to the app service

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-17 12:00:00

Projects, tasks, dependencies, defects and compliance records are owned by the
app service (web/api, its own database, Prisma Migrate). The AI service reads
them through the app service's internal API (core_tools.project_source), so
its database keeps only benchmarks, climate and the regulation corpus.

Not reversible: the rows live in the app service now. To go back, check out a
revision before this one and re-seed with `construction-db seed`.
"""
from alembic import op


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

# Children first: defects and task_dependencies reference tasks, which references projects.
_TABLES = ('task_dependencies', 'defects', 'compliance_records', 'tasks', 'projects')


def upgrade() -> None:
    for table in _TABLES:
        op.drop_table(table)


def downgrade() -> None:
    raise NotImplementedError(
        "Project data now lives in the app service's database; "
        "check out a revision before 0004 and re-seed instead of downgrading."
    )
