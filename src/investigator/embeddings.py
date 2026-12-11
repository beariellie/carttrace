"""Text embedders for retrieval: a local Ollama model, and a deterministic stand-in for CI.

Both return unit-length vectors of EMBEDDING_DIMENSIONS, the width pinned in the database.
"""

import hashlib
import math
import re
from typing import Protocol

import httpx

from investigator.request_context import OVERVIEW_RESERVE_S, cap
from investigator.retrieval import RetrievalError

EMBEDDING_DIMENSIONS = 768
# nomic-embed-text was trained with task prefixes; other models get the text unchanged.
NOMIC_PREFIXES = ("search_document: ", "search_query: ")
TOKEN = re.compile(r"[a-z0-9_]+")


class Embedder(Protocol):
    model: str

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class HashingEmbedder:
    """Feature-hashed bag of words and word pairs. Deterministic, offline, not semantic.

    It lets CI exercise pgvector storage and cosine search without any model. Its rankings
    are keyword-like and are reported separately from real embedding results.
    """

    model = "hashing-768"

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)

    @staticmethod
    def _vector(text: str) -> list[float]:
        tokens = TOKEN.findall(text.lower())
        features = tokens + [f"{a} {b}" for a, b in zip(tokens, tokens[1:], strict=False)]
        vector = [0.0] * EMBEDDING_DIMENSIONS
        for feature in features:
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSIONS
            vector[index] += 1.0 if digest[4] % 2 else -1.0
        return _unit(vector)


class OllamaEmbedder:
    """Embeddings from a local Ollama server (`POST /api/embed`)."""

    def __init__(self, base_url: str, model: str, timeout_s: float) -> None:
        self.model = model
        self._timeout_s = timeout_s
        self._client = httpx.Client(base_url=base_url, timeout=timeout_s)
        nomic = model.split(":")[0] == "nomic-embed-text"
        self._document_prefix, self._query_prefix = NOMIC_PREFIXES if nomic else ("", "")

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embed([self._document_prefix + text for text in texts])

    def embed_query(self, text: str) -> list[float]:
        timeout_s = cap(self._timeout_s, OVERVIEW_RESERVE_S)
        if timeout_s <= 0:
            raise RetrievalError("no request time left for the embedding call")
        return self._embed([self._query_prefix + text], timeout_s)[0]

    def _embed(self, texts: list[str], timeout_s: float | None = None) -> list[list[float]]:
        if not texts:
            return []  # an unchanged corpus re-seed has nothing to embed: no network call
        try:
            response = self._client.post(
                "/api/embed",
                json={"model": self.model, "input": texts},
                timeout=timeout_s or self._timeout_s,
            )
            response.raise_for_status()
            vectors = response.json()["embeddings"]
            if not isinstance(vectors, list) or len(vectors) != len(texts):
                raise ValueError(f"expected {len(texts)} embeddings")
            return [check_vector(vector) for vector in vectors]
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise RetrievalError("the embedding model is unavailable") from error


def check_vector(vector: list[float]) -> list[float]:
    """Reject a vector of the wrong width or with non-finite values."""
    if len(vector) != EMBEDDING_DIMENSIONS or not all(math.isfinite(value) for value in vector):
        raise RetrievalError(
            f"embeddings must be {EMBEDDING_DIMENSIONS} finite values, got {len(vector)}"
        )
    return vector


def _unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    return vector if norm == 0 else [value / norm for value in vector]
