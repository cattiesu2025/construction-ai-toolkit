"""Regulation corpus and retrieval (RAG) over public building codes.

  documents  which documents exist, their licence and attribution
  parse      PDF -> clauses (NCC 2022 numbering: Section / Part / clause, e.g. C3D3)
  chunk      long clauses -> parts, each with a "document > section > part" context header
  embed      Embedder protocol: Ollama (local, default bge-m3) and a hashing fake for tests
  store      database reads/writes: clauses, embeddings, keyword and vector search
  search     hybrid retrieval: keyword + vector, RRF fusion, clause-ref match, refusal
  cli        `import-regulations` parse / load / embed / search / stats
"""
from core_tools.regulations.search import get_regulation_clause, search_regulations

__all__ = ["search_regulations", "get_regulation_clause"]
