"""Hybrid retrieval over the regulation corpus.

  query ─┬─ clause refs in the query (regulation 291) ── exact match, ranked first
         ├─ keyword search  (top CANDIDATES) ─┐
         └─ vector search   (top CANDIDATES) ─┴─ Reciprocal Rank Fusion
                                                  → refusal threshold → top_k

Reciprocal Rank Fusion: score(d) = Σ_lists 1 / (RRF_K + rank_in_list(d)). It
fuses by rank, so keyword scores and cosine similarities never have to be put
on one scale.

Refusal: RRF scores say nothing about absolute relevance, so the gate is the
best cosine similarity of the vector list. Below the model's threshold (tuned
on the eval's dev split, see REFUSAL_THRESHOLDS) the search returns no clauses
instead of the least-bad ones. Exact clause-ref matches are never refused.
With no usable vectors (model not embedded, Ollama down) it degrades to
keyword-only and says so in the result; keyword-only results are not refused.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from core_tools import db
from core_tools.regulations import store
from core_tools.regulations.documents import doc_ids_for_source
from core_tools.regulations.embed import EmbeddingError, get_embedder, index_key
from core_tools.regulations import parse_legislation
from core_tools.regulations.parse import CLAUSE_REF

Mode = Literal["hybrid", "keyword", "vector"]

RRF_K = 60
CANDIDATES = 20
MAX_TOP_K = 10
TEXT_LIMIT = 1500
# Best cosine similarity below which a query is treated as out of corpus.
# Set per index key from the eval dev split (evals/rag); absent = never refuse.
REFUSAL_THRESHOLDS: dict[str, float] = {}

_REF_IN_QUERY = re.compile(rf"\b({CLAUSE_REF})\b", re.IGNORECASE)


@dataclass
class Retrieval:
    clause_ids: list[str]
    mode: str                                   # what actually ran
    similarity: dict[str, float] = field(default_factory=dict)
    ref_matches: list[str] = field(default_factory=list)
    refused: bool = False
    note: str | None = None


def rrf_fuse(rankings: list[list[str]], k: int = RRF_K) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))


def refs_in_query(query: str) -> list[str]:
    """Clause refs named in a question: NCC style (C3D3) and legislation ("regulation 291" -> R291)."""
    refs: list[str] = []
    found = [m.group(1).upper() for m in _REF_IN_QUERY.finditer(query)]
    found += parse_legislation.refs_in_query(query)
    for ref in found:
        if ref not in refs:
            refs.append(ref)
    return refs


def _threshold(key: str) -> float | None:
    env = os.getenv("REGULATION_REFUSAL_THRESHOLD")
    if env:
        return float(env)
    return REFUSAL_THRESHOLDS.get(key)


def retrieve(query: str, top_k: int = 5, *, mode: Mode = "hybrid", embed_key: str | None = None,
             doc_ids: list[str] | None = None, candidates: int = CANDIDATES,
             rrf_k: int = RRF_K, refusal_threshold: float | None = None,
             apply_refusal: bool = True) -> Retrieval:
    """Ranked clause ids. The eval calls this directly to compare configurations."""
    key = embed_key or index_key()
    with db.connect() as conn:
        ref_ids = store.clause_ids_for_refs(conn, refs_in_query(query), doc_ids)
        keyword: list[str] = []
        vector: list[tuple[str, float]] = []
        ran: list[str] = []
        note = None
        if mode in ("hybrid", "keyword"):
            keyword = [cid for cid, _ in store.keyword_search(conn, query, candidates, doc_ids)]
            ran.append("keyword")
        if mode in ("hybrid", "vector"):
            if store.embedding_models(conn).get(key):
                try:
                    qvec = get_embedder(key).embed([query], "query")[0]
                    vector = store.vector_search(conn, qvec, key, candidates, doc_ids)
                    ran.append("vector")
                except EmbeddingError as exc:
                    note = f"vector search unavailable ({exc}); keyword results only"
            else:
                note = f"no embeddings for {key!r}; keyword results only"
            if "vector" not in ran and mode == "vector":
                keyword = [cid for cid, _ in store.keyword_search(conn, query, candidates, doc_ids)]
                ran.append("keyword")

    similarity = dict(vector)
    rankings = [r for r in ([cid for cid, _ in vector], keyword) if r]
    fused = [cid for cid, _ in rrf_fuse(rankings, rrf_k)] if len(rankings) > 1 else (rankings[0] if rankings else [])
    ordered = ref_ids + [cid for cid in fused if cid not in ref_ids]
    result = Retrieval(ordered[:top_k], "+".join(ran) or "none", similarity, ref_ids, note=note)

    threshold = refusal_threshold if refusal_threshold is not None else _threshold(key)
    if apply_refusal and threshold is not None and vector and not ref_ids:
        best = max(sim for _, sim in vector)
        if best < threshold:
            result.clause_ids, result.refused = [], True
            result.note = (f"no clause is relevant enough (best similarity {best:.2f} < {threshold:.2f}); "
                           "the question may be outside the loaded codes")
    return result


def _truncate(text: str, limit: int = TEXT_LIMIT) -> str:
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


def search_regulations(query: str, top_k: int = 5, source: str | None = None) -> dict[str, Any]:
    """Find building-code clauses relevant to a question. Reference data: not project-scoped."""
    query = (query or "").strip()
    if not query:
        return {"error": "query is empty"}
    top_k = max(1, min(int(top_k), MAX_TOP_K))
    try:
        doc_ids = doc_ids_for_source(source)
    except ValueError as exc:
        return {"error": str(exc)}
    found = retrieve(query, top_k, doc_ids=doc_ids)
    with db.connect() as conn:
        rows = store.clauses_by_ids(conn, found.clause_ids)
    results = []
    for cid in found.clause_ids:
        row = rows.get(cid)
        if row is None:
            continue
        results.append({
            "clause_id": cid,
            "clause_ref": row["clause_ref"],
            "document": row["short_name"],
            "path": row["path"],
            "heading": row["heading"],
            "text": _truncate(row["text"]),
            "similarity": round(found.similarity[cid], 3) if cid in found.similarity else None,
            "exact_ref_match": cid in found.ref_matches,
        })
    out: dict[str, Any] = {"query": query, "retrieval": found.mode, "results": results}
    if found.note:
        out["note"] = found.note
    attributions = sorted({rows[c]["attribution"] for c in found.clause_ids if c in rows})
    if attributions:
        out["attribution"] = attributions
    if not results and not found.refused and not found.note:
        out["note"] = "no matching clauses"
    return out


def get_regulation_clause(clause_id: str) -> dict[str, Any]:
    """Full text of one clause: a clause_id (WHSR2011-R291), or a bare ref (R291, C3D3).

    A clause split into parts is returned whole, parts joined in order.
    """
    wanted = (clause_id or "").strip()
    with db.connect() as conn:
        rows = store.clauses_by_ids(conn, [wanted])
        if rows:
            row = rows[wanted]
            ids = store.clause_ids_for_refs(conn, [row["clause_ref"]], [row["doc_id"]])
        else:
            ids = store.clause_ids_for_refs(conn, [wanted.upper()])
            if not ids:
                return {"error": f"clause {clause_id!r} not found"}
            first_doc = store.clauses_by_ids(conn, ids[:1])[ids[0]]["doc_id"]
            ids = store.clause_ids_for_refs(conn, [wanted.upper()], [first_doc])
        parts = store.clauses_by_ids(conn, ids)
    ordered = [parts[i] for i in ids if i in parts]
    head = ordered[0]
    return {
        "clause_id": head["clause_id"] if len(ordered) == 1 else f"{head['doc_id']}-{head['clause_ref']}",
        "clause_ref": head["clause_ref"],
        "document": head["short_name"],
        "path": head["path"],
        "heading": head["heading"],
        "text": "\n".join(p["text"] for p in ordered),
        "parts": [p["clause_id"] for p in ordered],
        "attribution": head["attribution"],
    }
