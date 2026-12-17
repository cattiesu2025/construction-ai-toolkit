"""Relational schema of the AI service's own database (SQLAlchemy Core).
Portable across PostgreSQL and SQLite.

Alembic migrations in core_tools/migrations are the source of truth for the
deployed schema; this metadata must stay in sync with them (a test checks it).
"""
import numpy as np
from sqlalchemy import (
    CheckConstraint, Column, DateTime, Float, ForeignKey, Index, Integer,
    LargeBinary, MetaData, String, Table, Text,
)
from sqlalchemy.types import TypeDecorator


class Embedding(TypeDecorator):
    """A float32 vector: pgvector `vector` on PostgreSQL, raw bytes on SQLite.

    The column is dimensionless so embeddings from models of different sizes can
    sit side by side (one row per clause per model); PostgreSQL indexes each model
    with a partial HNSW index on `embedding::vector(<dim>)` (core_tools.regulations.store).
    Values come back as numpy float32 arrays on both backends.
    """
    impl = LargeBinary
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            from pgvector.sqlalchemy import Vector
            return dialect.type_descriptor(Vector())
        return dialect.type_descriptor(LargeBinary())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        arr = np.asarray(value, dtype=np.float32)
        return arr if dialect.name == "postgresql" else arr.tobytes()

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if dialect.name == "postgresql":
            return np.asarray(value, dtype=np.float32)
        return np.frombuffer(value, dtype=np.float32)

metadata = MetaData(naming_convention={
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
})

# Project data (projects, tasks, dependencies, defects, compliance) is owned by
# the app service (web/api, Prisma). This database holds only what the AI
# service owns: benchmarks, climate, and the regulation corpus. Tools read
# project data through core_tools.project_source.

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


# Objects created by migrations outside this metadata (full-text search). Alembic
# autogenerate and the schema-sync test ignore them.
UNMANAGED_NAMES = frozenset({"regulation_fts", "ix_regulation_clauses_fts"})


def include_name(name, type_, parent_names) -> bool:
    if type_ == "table" and name and name.startswith("regulation_fts"):
        return False  # FTS5 table and its shadow tables (SQLite)
    return name not in UNMANAGED_NAMES


# Regulation corpus (core_tools.regulations): clause text from public building codes,
# loaded by `import-regulations load`, embedded by `import-regulations embed`.
# Keyword search uses a full-text index that is not expressible here: a GIN index on
# to_tsvector('english', search_text) on PostgreSQL, the FTS5 table `regulation_fts`
# on SQLite (both created in migration 0003).

regulation_documents = Table(
    "regulation_documents", metadata,
    Column("doc_id", String(40), primary_key=True),          # e.g. WHSR2011
    Column("title", String(300), nullable=False),
    Column("short_name", String(40), nullable=False),         # e.g. WHS Regs 2011
    Column("source", String(20), nullable=False),             # WHS | NCC
    Column("edition", String(100), nullable=False),
    Column("jurisdiction", String(20), nullable=False),       # AU, NSW, ...
    Column("licence", String(100), nullable=False),
    Column("attribution", Text, nullable=False),
    Column("source_url", Text, nullable=False),
)

regulation_clauses = Table(
    "regulation_clauses", metadata,
    Column("clause_id", String(80), primary_key=True),        # e.g. WHSR2011-R291, WHSR2011-R5-P2
    Column("doc_id", String(40), ForeignKey("regulation_documents.doc_id", ondelete="CASCADE"),
           nullable=False),
    Column("clause_ref", String(20), nullable=False),         # R291 (regulation 291), SCH3-1, C3D3
    Column("part", Integer, nullable=False, server_default="1"),  # >1 when a long clause was split
    Column("path", Text, nullable=False),                     # Section C Fire ... > Part C3 ...
    Column("heading", String(300), nullable=False),
    Column("text", Text, nullable=False),
    Column("search_text", Text, nullable=False),              # path + heading + text
    Column("token_count", Integer, nullable=False),
    Index("ix_regulation_clauses_clause_ref", "clause_ref"),
    Index("ix_regulation_clauses_doc_id", "doc_id"),
)

clause_embeddings = Table(
    "clause_embeddings", metadata,
    Column("clause_id", String(80), ForeignKey("regulation_clauses.clause_id", ondelete="CASCADE"),
           primary_key=True),
    Column("embed_model", String(100), primary_key=True),
    Column("dim", Integer, nullable=False),
    Column("embedding", Embedding, nullable=False),
    Column("created_at", DateTime, nullable=False),
    Index("ix_clause_embeddings_embed_model", "embed_model"),
)
