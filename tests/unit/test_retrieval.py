from dataclasses import replace
from pathlib import Path

import pytest

from investigator.config import DEFAULT_KB_DIR
from investigator.domain import DefinitionTopic
from investigator.retrieval import (
    TOP_K,
    TOPIC_TAGS,
    ChunkKind,
    CorpusError,
    FallbackRetriever,
    KeywordRetriever,
    RetrievalError,
    RetrievalQuery,
    Retrieved,
    canonical_cards,
    load_corpus,
    parse_chunk,
    validate_corpus,
)

CHUNKS = load_corpus(DEFAULT_KB_DIR)
REPOSITORY = DEFAULT_KB_DIR.parent
BODY = " ".join(["word"] * 90)


def card_text(**overrides: str) -> str:
    fields = {
        "id": "example",
        "title": "Example",
        "kind": "google_reference",
        "topic": "",
        "tags": "sessions, example",
        "source_url": "https://support.google.com/analytics/answer/1",
        "reviewed": "2026-12-08",
    } | overrides
    header = "\n".join(f"{key}: {value}" for key, value in fields.items())
    return f"---\n{header}\n---\n{BODY}\n"


def test_the_bundled_corpus_is_valid_and_has_one_card_per_topic() -> None:
    cards = canonical_cards(CHUNKS)
    assert set(cards) == set(DefinitionTopic)
    assert all(card.kind is ChunkKind.PROJECT_DEFINITION for card in cards.values())
    assert len({chunk.chunk_id for chunk in CHUNKS}) == len(CHUNKS)


def test_every_topic_tag_is_used_by_some_chunk() -> None:
    for topic, tag in TOPIC_TAGS.items():
        assert any(tag in chunk.tags for chunk in CHUNKS), topic


def test_a_chunk_parses_and_normalises_whitespace() -> None:
    chunk = parse_chunk(card_text().replace(BODY, BODY.replace(" ", "\n", 3)), "example")
    assert chunk.body == BODY
    assert chunk.tags == ("sessions", "example")
    assert chunk.topic is None


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (BODY, "missing front matter"),
        (card_text().replace("title: Example\n", ""), "front matter must list"),
        (card_text(kind="opinion"), "opinion"),
        (card_text(topic="churn"), "churn"),
        (card_text(reviewed="last week"), "last week"),
        (card_text(id="other"), "id must match"),
    ],
)
def test_malformed_chunks_are_rejected(text: str, message: str) -> None:
    with pytest.raises(CorpusError, match=message):
        parse_chunk(text, "example")


def test_the_corpus_rejects_duplicates_and_bad_sizes() -> None:
    first = CHUNKS[0]
    with pytest.raises(CorpusError, match="unique"):
        validate_corpus((*CHUNKS, first), REPOSITORY)
    with pytest.raises(CorpusError, match="words"):
        validate_corpus((replace(first, body="too short"), *CHUNKS[1:]), REPOSITORY)


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("https://example.com/analytics", "not allowed"),
        ("http://support.google.com/analytics", "not allowed"),
        ("docs/missing.md#section", "does not exist"),
    ],
)
def test_sources_must_be_google_documentation_or_a_repository_file(url: str, message: str) -> None:
    broken = replace(CHUNKS[0], source_url=url)
    with pytest.raises(CorpusError, match=message):
        validate_corpus((broken, *CHUNKS[1:]), REPOSITORY)


def test_every_topic_needs_exactly_one_canonical_card() -> None:
    sessions = canonical_cards(CHUNKS)[DefinitionTopic.SESSIONS]
    without = tuple(chunk for chunk in CHUNKS if chunk is not sessions)
    with pytest.raises(CorpusError, match="exactly one canonical card"):
        validate_corpus((*without, replace(sessions, topic=None)), REPOSITORY)
    duplicate = replace(
        canonical_cards(CHUNKS)[DefinitionTopic.DEVICE], topic=DefinitionTopic.SESSIONS
    )
    with pytest.raises(CorpusError, match="exactly one canonical card"):
        validate_corpus(
            tuple(duplicate if c.chunk_id == duplicate.chunk_id else c for c in CHUNKS),
            REPOSITORY,
        )


def test_load_corpus_reads_a_folder(tmp_path: Path) -> None:
    kb = tmp_path / "kb"
    kb.mkdir()
    (kb / "example.md").write_text(card_text())
    with pytest.raises(CorpusError, match="canonical card"):
        load_corpus(kb)


@pytest.mark.parametrize("topic", list(DefinitionTopic))
def test_keyword_search_puts_the_canonical_card_first(topic: DefinitionTopic) -> None:
    result = KeywordRetriever(CHUNKS).search(RetrievalQuery("What does this mean?", (topic,)))
    assert result.chunks[0] is canonical_cards(CHUNKS)[topic]
    assert len(result.chunks) <= TOP_K and not result.degraded


def test_keyword_search_without_topics_uses_tags_and_words() -> None:
    result = KeywordRetriever(CHUNKS).search(RetrievalQuery("how is device category set", ()))
    assert result.chunks[0].chunk_id == "project-device"


def test_keyword_search_is_deterministic() -> None:
    query = RetrievalQuery("revenue and purchase events", (DefinitionTopic.PURCHASE_REVENUE,))
    retriever = KeywordRetriever(CHUNKS)
    assert retriever.search(query) == retriever.search(query)


def test_keyword_search_returns_nothing_for_unrelated_text() -> None:
    assert KeywordRetriever(CHUNKS).search(RetrievalQuery("zzz qqq", ())).chunks == ()


class BrokenRetriever:
    def search(self, query: RetrievalQuery) -> Retrieved:
        raise RetrievalError("down")


class StaticRetriever:
    def search(self, query: RetrievalQuery) -> Retrieved:
        return Retrieved(CHUNKS[:1])


def test_the_fallback_is_used_and_marked_degraded_when_the_primary_fails() -> None:
    query = RetrievalQuery("sessions", (DefinitionTopic.SESSIONS,))
    keyword = KeywordRetriever(CHUNKS)
    result = FallbackRetriever(BrokenRetriever(), keyword).search(query)
    assert result.degraded and result.chunks == keyword.search(query).chunks
    assert FallbackRetriever(StaticRetriever(), keyword).search(query) == Retrieved(CHUNKS[:1])
