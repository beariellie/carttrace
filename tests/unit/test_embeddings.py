import json
import math

import httpx
import pytest

from investigator.embeddings import (
    EMBEDDING_DIMENSIONS,
    HashingEmbedder,
    OllamaEmbedder,
    check_vector,
)
from investigator.retrieval import RetrievalError

UNIT = [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)


def norm(vector: list[float]) -> float:
    return math.sqrt(sum(value * value for value in vector))


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hashing_vectors_are_deterministic_unit_length_and_768_wide() -> None:
    embedder = HashingEmbedder()
    first, second = embedder.embed_documents(["Purchase revenue", "Purchase revenue"])
    assert first == second == embedder.embed_query("purchase revenue")
    assert len(first) == EMBEDDING_DIMENSIONS
    assert norm(first) == pytest.approx(1.0)


def test_hashing_vectors_are_closer_for_shared_words() -> None:
    embedder = HashingEmbedder()
    query = embedder.embed_query("what counts as a session")
    near = embedder.embed_query("a session counts when it starts")
    far = embedder.embed_query("device category of the browser")
    assert cosine(query, near) > cosine(query, far)


def test_empty_text_gives_a_zero_vector() -> None:
    assert norm(HashingEmbedder().embed_query("")) == 0


def ollama(handler, model: str = "nomic-embed-text") -> OllamaEmbedder:
    embedder = OllamaEmbedder("http://ollama.test", model, timeout_s=1.0)
    embedder._client = httpx.Client(
        base_url="http://ollama.test", transport=httpx.MockTransport(handler)
    )
    return embedder


def test_ollama_sends_nomic_task_prefixes() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(200, json={"embeddings": [UNIT for _ in body["input"]]})

    embedder = ollama(handler, "nomic-embed-text:latest")
    assert embedder.embed_documents(["a", "b"]) == [UNIT, UNIT]
    assert embedder.embed_query("q") == UNIT
    assert seen[0] == {
        "model": "nomic-embed-text:latest",
        "input": ["search_document: a", "search_document: b"],
    }
    assert seen[1]["input"] == ["search_query: q"]


def test_other_models_get_the_text_unchanged() -> None:
    seen: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content)["input"])
        return httpx.Response(200, json={"embeddings": [UNIT]})

    ollama(handler, "other-embedder").embed_query("q")
    assert seen == [["q"]]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="boom"),
        httpx.Response(200, json={"vectors": []}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"embeddings": [[1.0, 0.0]]}),
    ],
)
def test_ollama_failures_become_retrieval_errors(response: httpx.Response) -> None:
    with pytest.raises(RetrievalError):
        ollama(lambda request: response).embed_query("q")


def test_ollama_timeouts_become_retrieval_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(RetrievalError):
        ollama(handler).embed_query("q")


@pytest.mark.parametrize("vector", [[0.0] * 10, [math.nan] * EMBEDDING_DIMENSIONS])
def test_check_vector_rejects_bad_vectors(vector: list[float]) -> None:
    with pytest.raises(RetrievalError):
        check_vector(vector)
