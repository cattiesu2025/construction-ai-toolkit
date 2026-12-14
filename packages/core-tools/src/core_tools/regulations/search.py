"""Retrieval over the regulation corpus.

  query ─┬─ regulation numbers in the query ("regulation 291") ── exact match, ranked first
         ├─ vector search  (top CANDIDATES, cosine) ─┐
         └─ keyword search (top CANDIDATES) ─────────┴─ weighted Reciprocal Rank Fusion
                                                       → refusal threshold → top_k

Weighted RRF: score(d) = Σ_lists w / (RRF_K + rank_in_list(d)). It fuses by rank,
so keyword scores and cosine similarities never have to share a scale.

The keyword weight was chosen on the eval's dev split and is 0 on the WHS corpus:
fusing in keyword search lowered accuracy at every weight tried (see
evals/RAG_COMPARISON.md), so the default is vector search plus exact regulation
numbers, and keyword search is the fallback when vectors cannot be used (model
not embedded, Ollama down) — the result says so in its note. The fused path
stays available (keyword_weight) for other corpora and for the eval.

Refusal: the gate is the best cosine similarity of the vector list. Below the
index key's threshold (REFUSAL_THRESHOLDS, tuned on the dev split) the search
returns no clauses instead of the least-bad ones. Exact regulation-number
matches are never refused; keyword-only results are not refused (no score).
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
from core_tools.regulations.rerank import RerankError, rerank, rerank_model
from core_tools.regulations.rewrite import expanded_query, rewrite_model
from core_tools.regulations import parse_legislation
from core_tools.regulations.parse import CLAUSE_REF

Mode = Literal["hybrid", "keyword", "vector"]

RRF_K = 60
_ENV: Any = object()   # "use the environment's setting" sentinel for retrieve()
# Weight of the keyword list in the fusion (vector list = 1). Chosen on the eval's dev
# split (evals/RAG_COMPARISON.md): on the WHS corpus every weight > 0 lowered Hit@1
# (0 -> 65%, 0.25 -> 63%, 1.0 -> 47%), so keyword search is the fallback, not a fused list.
KEYWORD_WEIGHT = 0.0
CANDIDATES = 20
MAX_TOP_K = 10
TEXT_LIMIT = 1500
# Best cosine similarity below which a query is treated as out of corpus, per index
# key, tuned on the eval's dev split (evals/rag/run_rag_eval.py); absent = never refuse.
REFUSAL_THRESHOLDS: dict[str, float] = {"bge-m3": 0.517}

_REF_IN_QUERY = re.compile(rf"\b({CLAUSE_REF})\b", re.IGNORECASE)


@dataclass
class Retrieval:
    clause_ids: list[str]
    mode: str                                   # what actually ran
    similarity: dict[str, float] = field(default_factory=dict)
    ref_matches: list[str] = field(default_factory=list)
    refused: bool = False
    note: str | None = None
    rewritten: str | None = None                # search terms the rewriter added, if any
    gate_similarity: float | None = None        # best cosine of the ORIGINAL question (refusal gate)


def rrf_fuse(rankings: list[list[str]], k: int = RRF_K,
             weights: list[float] | None = None) -> list[tuple[str, float]]:
    """Weighted RRF: score(d) = Σ_i w_i / (k + rank_i(d)); weights default to 1."""
    weights = weights or [1.0] * len(rankings)
    scores: dict[str, float] = {}
    for ranking, w in zip(rankings, weights):
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + w / (k + rank)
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
             rrf_k: int = RRF_K, keyword_weight: float | None = None,
             rewrite: str | None = _ENV, rerank_with: str | None = _ENV,
             rerank_query: Literal["question", "expanded"] = "question",
             refusal_threshold: float | None = None,
             apply_refusal: bool = True) -> Retrieval:
    """Ranked clause ids. The eval calls this directly to compare configurations.

    mode="hybrid" (default): vector search, fused with keyword search when
    keyword_weight > 0 (default KEYWORD_WEIGHT); keyword search alone when no
    vectors are available. "keyword" / "vector": one list only (vector falls back
    to keyword when it cannot run).
    """
    key = embed_key or index_key()
    kw_weight = KEYWORD_WEIGHT if keyword_weight is None else keyword_weight
    rewrite_with = rewrite_model() if rewrite is _ENV else rewrite
    keyword: list[str] = []
    vector: list[tuple[str, float]] = []
    gate: float | None = None
    ran: list[str] = []
    notes: list[str] = []
    refs = refs_in_query(query)
    # "regulation 299" needs no rewriting; the exact match already answers it.
    search_text, terms, rw_note = expanded_query(query, None if refs else rewrite_with)
    if rw_note:
        notes.append(rw_note)
    with db.connect() as conn:
        ref_ids = store.clause_ids_for_refs(conn, refs, doc_ids)
        if mode in ("hybrid", "vector"):
            if store.embedding_models(conn).get(key):
                try:
                    texts = [search_text] if terms is None else [search_text, query]
                    vecs = get_embedder(key).embed(texts, "query")
                    vector = store.vector_search(conn, vecs[0], key, candidates, doc_ids)
                    if terms is None:
                        gate = vector[0][1] if vector else None
                    else:   # refusal is judged on the question as asked, never on the rewrite
                        top = store.vector_search(conn, vecs[1], key, 1, doc_ids)
                        gate = top[0][1] if top else None
                    ran.append("vector")
                except EmbeddingError as exc:
                    notes.append(f"vector search unavailable ({exc}); keyword results only")
            else:
                notes.append(f"no embeddings for {key!r}; keyword results only")
        vector_ran = "vector" in ran
        if mode == "keyword" or not vector_ran or (mode == "hybrid" and kw_weight > 0):
            keyword = [cid for cid, _ in store.keyword_search(conn, search_text, candidates, doc_ids)]
            ran.insert(0, "keyword")
    if terms is not None:
        ran.insert(0, "rewrite")
    note = "; ".join(notes) or None

    similarity = dict(vector)
    vector_ids = [cid for cid, _ in vector]
    if vector_ran and keyword:
        fused = [cid for cid, _ in rrf_fuse([vector_ids, keyword], rrf_k, [1.0, kw_weight])]
    else:
        fused = vector_ids or keyword
    reranker = rerank_model() if rerank_with is _ENV else rerank_with
    if reranker and len(fused) > 1:
        pool = fused[:candidates]
        with db.connect() as conn:
            rows = store.clauses_by_ids(conn, pool)
        try:
            scored = rerank(search_text if rerank_query == "expanded" else query,
                            [(cid, rows[cid]["search_text"]) for cid in pool if cid in rows], reranker)
            fused = [cid for cid, _ in scored] + fused[candidates:]
            ran.append("rerank")
        except RerankError as exc:
            note = "; ".join(filter(None, [note, f"reranker unavailable ({exc}); first-stage order kept"]))
    ordered = ref_ids + [cid for cid in fused if cid not in ref_ids]
    result = Retrieval(ordered[:top_k], "+".join(ran) or "none", similarity, ref_ids, note=note,
                       rewritten=terms, gate_similarity=gate)

    threshold = refusal_threshold if refusal_threshold is not None else _threshold(key)
    if apply_refusal and threshold is not None and gate is not None and not ref_ids:
        best = gate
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
    if found.rewritten:
        out["searched_with_terms"] = found.rewritten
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
