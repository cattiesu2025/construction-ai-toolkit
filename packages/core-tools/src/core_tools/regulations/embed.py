"""Text embeddings for the regulation corpus.

Embeddings run locally through Ollama by default, consistent with the toolkit's
self-hosted option: neither the corpus nor users' questions leave the machine.

Index keys: the `embed_model` stored with each vector is the Ollama model name
(e.g. "bge-m3"), or "<model>@raw" for vectors of the clause text without its
context header (ablation). A query is embedded with the base model either way.

  REGULATION_EMBED_MODEL   index key used at query time (default bge-m3)
  OLLAMA_BASE_URL          shared with core_tools.llm
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Literal, Protocol

import numpy as np
import requests

Kind = Literal["query", "document"]
DEFAULT_MODEL = "bge-m3"
RAW_SUFFIX = "@raw"

# Models trained with task prefixes (nomic-embed-text v1/v1.5).
_PREFIXES: dict[str, dict[str, str]] = {
    "nomic-embed-text": {"query": "search_query: ", "document": "search_document: "},
}


class EmbeddingError(RuntimeError):
    pass


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str], kind: Kind) -> np.ndarray:
        """L2-normalised float32 matrix, one row per text."""
        ...


def _normalise(matrix: np.ndarray) -> np.ndarray:
    matrix = np.asarray(matrix, dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


def base_model(index_key: str) -> str:
    return index_key.removesuffix(RAW_SUFFIX)


class OllamaEmbedder:
    def __init__(self, model: str = DEFAULT_MODEL, base_url: str | None = None,
                 batch_size: int = 32, timeout_s: float = 120.0):
        self.name = model
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL") or "http://localhost:11434").rstrip("/")
        self.batch_size = batch_size
        self.timeout_s = timeout_s

    def _prefix(self, kind: Kind) -> str:
        family = self.name.split(":")[0]
        return _PREFIXES.get(family, {}).get(kind, "")

    def embed(self, texts: list[str], kind: Kind) -> np.ndarray:
        prefix = self._prefix(kind)
        rows: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = [prefix + t for t in texts[i:i + self.batch_size]]
            try:
                resp = requests.post(f"{self.base_url}/api/embed",
                                     json={"model": self.name, "input": batch, "truncate": True},
                                     timeout=self.timeout_s)
            except requests.RequestException as exc:
                raise EmbeddingError(f"Ollama not reachable at {self.base_url}") from exc
            if resp.status_code != 200:
                raise EmbeddingError(f"Ollama embed error {resp.status_code}: {resp.text[:200]}")
            rows.extend(resp.json()["embeddings"])
        return _normalise(np.array(rows, dtype=np.float32))


class HashingEmbedder:
    """Deterministic bag-of-words feature hashing. For tests: no model, no network."""

    def __init__(self, dim: int = 256):
        self.name = f"hash-{dim}"
        self.dim = dim

    def embed(self, texts: list[str], kind: Kind) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            for token in re.findall(r"[a-z0-9]+", text.lower()):
                h = int.from_bytes(hashlib.blake2b(token.encode(), digest_size=8).digest(), "big")
                out[i, h % self.dim] += 1.0 if (h >> 32) & 1 else -1.0
        return _normalise(out)


def get_embedder(index_key: str | None = None) -> Embedder:
    key = index_key or os.getenv("REGULATION_EMBED_MODEL") or DEFAULT_MODEL
    model = base_model(key)
    if model.startswith("hash-"):
        return HashingEmbedder(int(model.removeprefix("hash-")))
    return OllamaEmbedder(model)


def index_key() -> str:
    return os.getenv("REGULATION_EMBED_MODEL") or DEFAULT_MODEL
