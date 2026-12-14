"""climate rain days and duration ratio quantiles

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-13 12:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('climate_rain_days',
    sa.Column('location', sa.String(length=100), nullable=False),
    sa.Column('month', sa.Integer(), nullable=False),
    sa.Column('country', sa.String(length=2), nullable=False),
    sa.Column('rain_day_prob', sa.Float(), nullable=False),
    sa.Column('mean_rain_days', sa.Float(), nullable=False),
    sa.Column('years', sa.String(length=20), nullable=False),
    sa.CheckConstraint('month BETWEEN 1 AND 12', name=op.f('ck_climate_rain_days_month')),
    sa.CheckConstraint('rain_day_prob BETWEEN 0 AND 1', name=op.f('ck_climate_rain_days_rain_day_prob')),
    sa.PrimaryKeyConstraint('location', 'month', name=op.f('pk_climate_rain_days'))
    )
    op.create_table('duration_ratio_quantiles',
    sa.Column('task_type', sa.String(length=100), nullable=False),
    sa.Column('quantile', sa.Integer(), nullable=False),
    sa.Column('ratio', sa.Float(), nullable=False),
    sa.Column('sample_size', sa.Integer(), nullable=False),
    sa.Column('projects', sa.Integer(), nullable=False),
    sa.CheckConstraint('quantile BETWEEN 0 AND 100', name=op.f('ck_duration_ratio_quantiles_quantile')),
    sa.CheckConstraint('ratio > 0', name=op.f('ck_duration_ratio_quantiles_ratio')),
    sa.PrimaryKeyConstraint('task_type', 'quantile', name=op.f('pk_duration_ratio_quantiles'))
    )


def downgrade() -> None:
    op.drop_table('duration_ratio_quantiles')
    op.drop_table('climate_rain_days')
