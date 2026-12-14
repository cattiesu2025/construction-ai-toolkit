"""Shared test setup."""
import pytest


@pytest.fixture(autouse=True)
def _no_llm_in_retrieval(monkeypatch):
    """Regulation search must not call a real LLM or reranker in tests, whatever .env says."""
    monkeypatch.delenv("REGULATION_REWRITE_MODEL", raising=False)
    monkeypatch.delenv("REGULATION_RERANK_MODEL", raising=False)
