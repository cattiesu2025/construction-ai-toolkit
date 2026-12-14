"""Database access for the regulation corpus (PostgreSQL and SQLite).

Keyword search
  PostgreSQL  GIN index on to_tsvector('english', search_text), ranked by ts_rank_cd.
              Query terms are OR-ed (natural-language questions rarely contain
              every term of the clause). ts_rank_cd is a cover-density rank, not BM25.
  SQLite      FTS5 (porter stemmer), ranked by bm25().

Vector search (cosine)
  PostgreSQL  pgvector; one partial HNSW index per embedding model on
              embedding::vector(<dim>), created by ensure_vector_index().
  SQLite      exact search in numpy over the model's vectors (cached per model);
              fine for a corpus of a few thousand clauses.
"""
from __future__ import annotations

import re
import threading
from datetime import datetime, timezone
from typing import Any, Iterable

import numpy as np
from sqlalchemy import Connection, bindparam, delete, func, insert, select, text

from core_tools.schema import clause_embeddings, regulation_clauses, regulation_documents

_STOPWORDS = frozenset(
    "a an and are as at be by can do does for from how i if in is it must of on or "
    "should that the their there this to what when where which who why with".split()
)
_SAFE_KEY = re.compile(r"^[A-Za-z0-9._:@+-]{1,100}$")


def _is_pg(conn: Connection) -> bool:
    return conn.dialect.name == "postgresql"


def _safe_key(model: str) -> str:
    if not _SAFE_KEY.match(model):
        raise ValueError(f"invalid embedding model key {model!r}")
    return model


# ---------------------------------------------------------------- writes

def load_corpus(conn: Connection, documents: list[dict], clauses: list[dict]) -> dict[str, int]:
    """Replace the given documents and all their clauses (and those clauses' embeddings)."""
    doc_ids = [d["doc_id"] for d in documents]
    old = select(regulation_clauses.c.clause_id).where(regulation_clauses.c.doc_id.in_(doc_ids))
    conn.execute(delete(clause_embeddings).where(clause_embeddings.c.clause_id.in_(old)))
    conn.execute(delete(regulation_clauses).where(regulation_clauses.c.doc_id.in_(doc_ids)))
    conn.execute(delete(regulation_documents).where(regulation_documents.c.doc_id.in_(doc_ids)))
    conn.execute(insert(regulation_documents), documents)
    if clauses:
        conn.execute(insert(regulation_clauses), clauses)
    rebuild_keyword_index(conn)
    _vector_cache.clear()
    return {"regulation_documents": len(documents), "regulation_clauses": len(clauses)}


def rebuild_keyword_index(conn: Connection) -> None:
    if not _is_pg(conn):  # FTS5 external-content table must be rebuilt after writes
        conn.execute(text("INSERT INTO regulation_fts(regulation_fts) VALUES('rebuild')"))


def clauses_missing_embeddings(conn: Connection, model: str) -> list[dict[str, Any]]:
    have = select(clause_embeddings.c.clause_id).where(clause_embeddings.c.embed_model == model)
    rows = conn.execute(select(regulation_clauses)
                        .where(regulation_clauses.c.clause_id.not_in(have))
                        .order_by(regulation_clauses.c.clause_id)).mappings()
    return [dict(r) for r in rows]


def save_embeddings(conn: Connection, model: str, clause_ids: list[str], vectors: np.ndarray) -> int:
    _safe_key(model)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = [{"clause_id": cid, "embed_model": model, "dim": int(vec.shape[0]),
             "embedding": vec, "created_at": now} for cid, vec in zip(clause_ids, vectors)]
    if rows:
        conn.execute(insert(clause_embeddings), rows)
    _vector_cache.pop(model, None)
    return len(rows)


def ensure_vector_index(conn: Connection, model: str) -> str | None:
    """PostgreSQL: partial HNSW index for one model's vectors. Returns the index name."""
    if not _is_pg(conn):
        return None
    model = _safe_key(model)
    dim = conn.execute(select(clause_embeddings.c.dim)
                       .where(clause_embeddings.c.embed_model == model).limit(1)).scalar()
    if dim is None:
        return None
    name = "ix_clause_embeddings_hnsw_" + re.sub(r"[^a-z0-9]+", "_", model.lower()).strip("_")
    conn.execute(text(
        f"CREATE INDEX IF NOT EXISTS {name} ON clause_embeddings USING hnsw "
        f"((embedding::vector({int(dim)})) vector_cosine_ops) WHERE embed_model = '{model}'"
    ))
    return name


# ---------------------------------------------------------------- reads

def embedding_models(conn: Connection) -> dict[str, int]:
    rows = conn.execute(select(clause_embeddings.c.embed_model, func.count())
                        .group_by(clause_embeddings.c.embed_model))
    return {m: n for m, n in rows}


def counts(conn: Connection) -> dict[str, Any]:
    docs = conn.execute(select(regulation_clauses.c.doc_id, func.count())
                        .group_by(regulation_clauses.c.doc_id)).all()
    return {"clauses_by_document": dict(docs), "embeddings_by_model": embedding_models(conn)}


def clauses_by_ids(conn: Connection, clause_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    ids = list(clause_ids)
    if not ids:
        return {}
    stmt = (select(regulation_clauses, regulation_documents.c.short_name,
                   regulation_documents.c.attribution)
            .join(regulation_documents)
            .where(regulation_clauses.c.clause_id.in_(ids)))
    return {r["clause_id"]: dict(r) for r in conn.execute(stmt).mappings()}


def clause_ids_for_refs(conn: Connection, refs: Iterable[str],
                        doc_ids: list[str] | None = None) -> list[str]:
    refs = list(refs)
    if not refs:
        return []
    stmt = select(regulation_clauses.c.clause_id).where(regulation_clauses.c.clause_ref.in_(refs))
    if doc_ids is not None:
        stmt = stmt.where(regulation_clauses.c.doc_id.in_(doc_ids))
    order = {r: i for i, r in enumerate(refs)}
    rows = conn.execute(stmt.add_columns(regulation_clauses.c.clause_ref,
                                         regulation_clauses.c.part)).all()
    rows.sort(key=lambda r: (order[r.clause_ref], r.clause_id.split(r.clause_ref)[0], r.part))
    return [r.clause_id for r in rows]


def query_terms(query: str) -> list[str]:
    seen: list[str] = []
    for token in re.findall(r"[a-z0-9]+", query.lower()):
        if token not in _STOPWORDS and token not in seen:
            seen.append(token)
    return seen


def keyword_search(conn: Connection, query: str, limit: int,
                   doc_ids: list[str] | None = None) -> list[tuple[str, float]]:
    terms = query_terms(query)
    if not terms:
        return []
    doc_filter = " AND c.doc_id IN :doc_ids" if doc_ids is not None else ""
    if _is_pg(conn):
        sql = text(
            "SELECT c.clause_id, ts_rank_cd(to_tsvector('english', c.search_text), q.q) AS score "
            "FROM regulation_clauses c, "
            "(SELECT to_tsquery('english', :tsq) AS q) q "
            f"WHERE to_tsvector('english', c.search_text) @@ q.q{doc_filter} "
            "ORDER BY score DESC, c.clause_id LIMIT :limit"
        )
        # Each term goes through to_tsquery's own stemming; OR them so a question
        # need not contain every word of the clause.
        params: dict[str, Any] = {"tsq": " | ".join(terms), "limit": limit}
    else:
        sql = text(
            "SELECT c.clause_id, -bm25(regulation_fts) AS score "
            "FROM regulation_fts JOIN regulation_clauses c ON c.rowid = regulation_fts.rowid "
            f"WHERE regulation_fts MATCH :match{doc_filter} "
            "ORDER BY bm25(regulation_fts), c.clause_id LIMIT :limit"
        )
        params = {"match": " OR ".join(f'"{t}"' for t in terms), "limit": limit}
    if doc_ids is not None:
        sql = sql.bindparams(bindparam("doc_ids", expanding=True))
        params["doc_ids"] = doc_ids
    return [(r[0], float(r[1])) for r in conn.execute(sql, params)]


class _VectorCache:
    """SQLite: one (ids, doc_ids, matrix) per model, reloaded when the row count changes."""

    def __init__(self):
        self._lock = threading.Lock()
        self._data: dict[str, tuple[int, np.ndarray, np.ndarray, np.ndarray]] = {}

    def get(self, conn: Connection, model: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        n = conn.execute(select(func.count()).select_from(clause_embeddings)
                         .where(clause_embeddings.c.embed_model == model)).scalar_one()
        with self._lock:
            cached = self._data.get(model)
            if cached and cached[0] == n:
                return cached[1], cached[2], cached[3]
        rows = conn.execute(select(clause_embeddings.c.clause_id, regulation_clauses.c.doc_id,
                                   clause_embeddings.c.embedding)
                            .join(regulation_clauses)
                            .where(clause_embeddings.c.embed_model == model)).all()
        ids = np.array([r[0] for r in rows], dtype=object)
        docs = np.array([r[1] for r in rows], dtype=object)
        matrix = np.vstack([r[2] for r in rows]) if rows else np.zeros((0, 1), dtype=np.float32)
        with self._lock:
            self._data[model] = (n, ids, docs, matrix)
        return ids, docs, matrix

    def pop(self, model: str, default=None):
        with self._lock:
            return self._data.pop(model, default)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


_vector_cache = _VectorCache()


def vector_search(conn: Connection, query_vec: np.ndarray, model: str, limit: int,
                  doc_ids: list[str] | None = None) -> list[tuple[str, float]]:
    """(clause_id, cosine similarity), best first. query_vec must be L2-normalised."""
    model = _safe_key(model)
    if _is_pg(conn):
        dim = int(query_vec.shape[0])
        vec = "[" + ",".join(f"{x:.7g}" for x in query_vec.tolist()) + "]"
        doc_filter = " AND c.doc_id IN :doc_ids" if doc_ids is not None else ""
        # Model and dimension are inlined (validated above) so the planner can
        # match the partial HNSW index; the vector itself is a bound parameter.
        sql = text(
            f"SELECT e.clause_id, 1 - (e.embedding::vector({dim}) <=> CAST(:qv AS vector({dim}))) AS sim "
            "FROM clause_embeddings e JOIN regulation_clauses c ON c.clause_id = e.clause_id "
            f"WHERE e.embed_model = '{model}'{doc_filter} "
            f"ORDER BY e.embedding::vector({dim}) <=> CAST(:qv AS vector({dim})) LIMIT :limit"
        )
        params: dict[str, Any] = {"qv": vec, "limit": limit}
        if doc_ids is not None:
            sql = sql.bindparams(bindparam("doc_ids", expanding=True))
            params["doc_ids"] = doc_ids
        return [(r[0], float(r[1])) for r in conn.execute(sql, params)]

    ids, docs, matrix = _vector_cache.get(conn, model)
    if len(ids) == 0:
        return []
    sims = matrix @ np.asarray(query_vec, dtype=np.float32)
    if doc_ids is not None:
        sims = np.where(np.isin(docs, doc_ids), sims, -np.inf)
    top = np.argsort(-sims)[:limit]
    return [(str(ids[i]), float(sims[i])) for i in top if np.isfinite(sims[i])]
