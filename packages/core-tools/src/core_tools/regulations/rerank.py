"""Cross-encoder reranking of the retrieved candidates.

Vector search embeds the question and each clause separately, so it finds the right
topic but often ranks a sibling duty first (asbestos waste disposal above the
asbestos licence requirement): 6 of 12 misses in evals/rag/FAILURES.md. A
cross-encoder reads question and clause together and scores how well that
clause answers that question, so it reorders the top CANDIDATES.

REGULATION_RERANK_MODEL names a sentence-transformers CrossEncoder (default off;
the eval uses BAAI/bge-reranker-v2-m3). Needs the optional extra:
`uv sync --all-packages --extra rerank`. If the package or model is missing,
retrieval keeps the first-stage order and says so in its note.
"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

ENV = "REGULATION_RERANK_MODEL"
MAX_LENGTH = 512        # tokens per (question, clause) pair; longer clauses are truncated


class RerankError(RuntimeError):
    pass


def rerank_model() -> str | None:
    return os.environ.get(ENV) or None


@lru_cache(maxsize=2)
def _load(model: str) -> Any:
    try:
        import torch
        from sentence_transformers import CrossEncoder
    except ImportError as exc:
        raise RerankError("sentence-transformers is not installed (extra 'rerank')") from exc
    device = "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")
    try:
        return CrossEncoder(model, max_length=MAX_LENGTH, device=device)
    except Exception as exc:  # noqa: BLE001 - missing weights, no network, bad name
        raise RerankError(f"cannot load reranker {model!r}: {exc}") from exc


def rerank(query: str, candidates: list[tuple[str, str]], model: str) -> list[tuple[str, float]]:
    """candidates: (clause_id, passage text). Returns (clause_id, score), best first."""
    if not candidates:
        return []
    encoder = _load(model)
    scores = encoder.predict([(query, text) for _, text in candidates], batch_size=32,
                             show_progress_bar=False)
    ranked = sorted(zip((cid for cid, _ in candidates), (float(s) for s in scores)),
                    key=lambda pair: pair[1], reverse=True)
    return ranked
