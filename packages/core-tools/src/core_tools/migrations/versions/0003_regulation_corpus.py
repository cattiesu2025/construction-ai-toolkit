"""regulation corpus: documents, clauses, embeddings, full-text index

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-14 12:00:00

PostgreSQL: enables pgvector, stores embeddings as `vector`, and indexes clause
text with GIN on to_tsvector('english', search_text). Per-model HNSW indexes are
created when a model's embeddings are loaded (core_tools.regulations.store).
SQLite: embeddings are bytes; keyword search uses the external-content FTS5
table `regulation_fts`, rebuilt after every load.
"""
from alembic import op
import sqlalchemy as sa


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def _embedding_type(is_pg: bool):
    if is_pg:
        from pgvector.sqlalchemy import Vector
        return Vector()
    return sa.LargeBinary()


def upgrade() -> None:
    is_pg = op.get_bind().dialect.name == "postgresql"
    if is_pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table('regulation_documents',
    sa.Column('doc_id', sa.String(length=40), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('short_name', sa.String(length=40), nullable=False),
    sa.Column('source', sa.String(length=20), nullable=False),
    sa.Column('edition', sa.String(length=100), nullable=False),
    sa.Column('jurisdiction', sa.String(length=20), nullable=False),
    sa.Column('licence', sa.String(length=100), nullable=False),
    sa.Column('attribution', sa.Text(), nullable=False),
    sa.Column('source_url', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('doc_id', name=op.f('pk_regulation_documents'))
    )
    op.create_table('regulation_clauses',
    sa.Column('clause_id', sa.String(length=80), nullable=False),
    sa.Column('doc_id', sa.String(length=40), nullable=False),
    sa.Column('clause_ref', sa.String(length=20), nullable=False),
    sa.Column('part', sa.Integer(), server_default='1', nullable=False),
    sa.Column('path', sa.Text(), nullable=False),
    sa.Column('heading', sa.String(length=300), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('search_text', sa.Text(), nullable=False),
    sa.Column('token_count', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['doc_id'], ['regulation_documents.doc_id'],
                            name=op.f('fk_regulation_clauses_doc_id_regulation_documents'),
                            ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('clause_id', name=op.f('pk_regulation_clauses'))
    )
    op.create_index('ix_regulation_clauses_clause_ref', 'regulation_clauses', ['clause_ref'], unique=False)
    op.create_index('ix_regulation_clauses_doc_id', 'regulation_clauses', ['doc_id'], unique=False)
    op.create_table('clause_embeddings',
    sa.Column('clause_id', sa.String(length=80), nullable=False),
    sa.Column('embed_model', sa.String(length=100), nullable=False),
    sa.Column('dim', sa.Integer(), nullable=False),
    sa.Column('embedding', _embedding_type(is_pg), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['clause_id'], ['regulation_clauses.clause_id'],
                            name=op.f('fk_clause_embeddings_clause_id_regulation_clauses'),
                            ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('clause_id', 'embed_model', name=op.f('pk_clause_embeddings'))
    )
    op.create_index('ix_clause_embeddings_embed_model', 'clause_embeddings', ['embed_model'], unique=False)

    if is_pg:
        op.execute("CREATE INDEX ix_regulation_clauses_fts ON regulation_clauses "
                   "USING gin (to_tsvector('english', search_text))")
    else:
        op.execute("CREATE VIRTUAL TABLE regulation_fts USING fts5("
                   "search_text, content='regulation_clauses', content_rowid='rowid', "
                   "tokenize='porter unicode61')")


def downgrade() -> None:
    is_pg = op.get_bind().dialect.name == "postgresql"
    if is_pg:
        op.execute("DROP INDEX IF EXISTS ix_regulation_clauses_fts")
    else:
        op.execute("DROP TABLE IF EXISTS regulation_fts")
    op.drop_index('ix_clause_embeddings_embed_model', table_name='clause_embeddings')
    op.drop_table('clause_embeddings')
    op.drop_index('ix_regulation_clauses_doc_id', table_name='regulation_clauses')
    op.drop_index('ix_regulation_clauses_clause_ref', table_name='regulation_clauses')
    op.drop_table('regulation_clauses')
    op.drop_table('regulation_documents')
