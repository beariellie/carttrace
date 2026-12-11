"""pgvector store tests. They need a disposable Postgres with pgvector and run only when
KB_TEST_DATABASE_URL is set (CI starts one). Each test drops and recreates the KB tables.
"""

import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest

from investigator.config import DEFAULT_KB_DIR
from investigator.domain import DefinitionTopic
from investigator.embeddings import HashingEmbedder
from investigator.kb_store import (
    PgVectorRetriever,
    apply_migrations,
    corpus_version,
    create_reader_login,
    seed,
)
from investigator.retrieval import (
    TOPIC_TAGS,
    RetrievalError,
    RetrievalQuery,
    canonical_cards,
    load_corpus,
)

pytestmark = pytest.mark.db

CONNINFO = os.environ.get("KB_TEST_DATABASE_URL", "")
MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
CHUNKS = load_corpus(DEFAULT_KB_DIR)

if not CONNINFO:
    pytest.skip("KB_TEST_DATABASE_URL is not set", allow_module_level=True)


@pytest.fixture
def database() -> Iterator[str]:
    with psycopg.connect(CONNINFO, autocommit=True) as connection:
        connection.execute("DROP TABLE IF EXISTS kb_chunks, schema_migrations")
    apply_migrations(CONNINFO, MIGRATIONS)
    yield CONNINFO


def rows(conninfo: str) -> list[tuple]:
    with psycopg.connect(conninfo) as connection:
        return connection.execute(
            "SELECT chunk_id, corpus_version, embedding_model FROM kb_chunks ORDER BY chunk_id"
        ).fetchall()


def test_migrations_apply_once(database: str) -> None:
    assert apply_migrations(database, MIGRATIONS) == []


def test_seed_embeds_everything_then_reuses_unchanged_vectors(database: str) -> None:
    first = seed(database, CHUNKS, HashingEmbedder())
    assert (first.embedded, first.reused) == (len(CHUNKS), 0)
    assert first.corpus_version == corpus_version(CHUNKS)

    edited = (replace(CHUNKS[0], body=CHUNKS[0].body + " Edited."), *CHUNKS[1:])
    second = seed(database, edited, HashingEmbedder())
    assert (second.embedded, second.reused) == (1, len(CHUNKS) - 1)
    assert {version for _, version, _ in rows(database)} == {second.corpus_version}


def test_a_failed_seed_leaves_the_previous_corpus(database: str) -> None:
    seed(database, CHUNKS, HashingEmbedder())
    before = rows(database)
    # A repeated chunk ID fails on insert, after the old rows were deleted in the transaction.
    broken = (*CHUNKS[:5], replace(CHUNKS[6], chunk_id=CHUNKS[0].chunk_id))
    with pytest.raises(psycopg.errors.UniqueViolation):
        seed(database, broken, HashingEmbedder())
    assert rows(database) == before


def test_a_bad_embedder_fails_before_touching_the_table(database: str) -> None:
    seed(database, CHUNKS, HashingEmbedder())
    before = rows(database)

    class ShortEmbedder(HashingEmbedder):
        model = "short"

        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

    with pytest.raises(RetrievalError):
        seed(database, CHUNKS, ShortEmbedder())
    assert rows(database) == before


@pytest.mark.parametrize("topic", list(DefinitionTopic))
def test_on_topic_chunks_rank_first(database: str, topic: DefinitionTopic) -> None:
    seed(database, CHUNKS, HashingEmbedder())
    retriever = PgVectorRetriever(database, HashingEmbedder(), timeout_s=3.0)
    result = retriever.search(RetrievalQuery("What does this mean?", (topic,)))
    assert canonical_cards(CHUNKS)[topic] in result.chunks
    on_topic = [chunk.topic == topic or TOPIC_TAGS[topic] in chunk.tags for chunk in result.chunks]
    assert on_topic == sorted(on_topic, reverse=True)


@pytest.mark.parametrize("topic", list(DefinitionTopic))
def test_an_untagged_card_never_outranks_on_topic_cards(
    database: str, topic: DefinitionTopic
) -> None:
    """The production query shape: planner topics plus text that matches an untagged card.

    The untagged card is the closest vector, so only the on-topic ordering keeps it below.
    """
    seed(database, CHUNKS, HashingEmbedder())
    retriever = PgVectorRetriever(database, HashingEmbedder(), timeout_s=3.0)
    untagged = [
        chunk for chunk in CHUNKS if chunk.topic is None and TOPIC_TAGS[topic] not in chunk.tags
    ]
    assert untagged, "the corpus needs an untagged card for this check"
    for filler in untagged:
        result = retriever.search(RetrievalQuery(filler.body, (topic,)))
        on_topic = [
            chunk.topic == topic or TOPIC_TAGS[topic] in chunk.tags for chunk in result.chunks
        ]
        assert any(on_topic)
        assert on_topic == sorted(on_topic, reverse=True), filler.chunk_id


def test_stored_chunks_round_trip(database: str) -> None:
    seed(database, CHUNKS, HashingEmbedder())
    retriever = PgVectorRetriever(database, HashingEmbedder(), timeout_s=3.0)
    result = retriever.search(RetrievalQuery("sessions", (DefinitionTopic.SESSIONS,)))
    by_id = {chunk.chunk_id: chunk for chunk in CHUNKS}
    for chunk in result.chunks:
        assert chunk == by_id[chunk.chunk_id]


def test_search_with_another_model_finds_no_corpus(database: str) -> None:
    seed(database, CHUNKS, HashingEmbedder())

    class OtherModel(HashingEmbedder):
        model = "other-model"

    retriever = PgVectorRetriever(database, OtherModel(), timeout_s=3.0)
    with pytest.raises(RetrievalError, match="other-model"):
        retriever.search(RetrievalQuery("sessions", (DefinitionTopic.SESSIONS,)))


def test_an_unreachable_database_is_a_retrieval_error() -> None:
    retriever = PgVectorRetriever(
        "postgresql://nobody@127.0.0.1:1/none", HashingEmbedder(), timeout_s=1.0
    )
    with pytest.raises(RetrievalError):
        retriever.search(RetrievalQuery("sessions", (DefinitionTopic.SESSIONS,)))


def test_the_reader_role_can_select_but_not_write(database: str) -> None:
    seed(database, CHUNKS, HashingEmbedder())
    with psycopg.connect(database) as connection:
        connection.execute("SET ROLE kb_reader")
        count = connection.execute("SELECT count(*) FROM kb_chunks").fetchone()
        assert count == (len(CHUNKS),)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("DELETE FROM kb_chunks")


def test_nothing_relevant_is_an_empty_result_not_an_error(database: str) -> None:
    seed(database, CHUNKS, HashingEmbedder())
    retriever = PgVectorRetriever(database, HashingEmbedder(), timeout_s=3.0)
    assert retriever.search(RetrievalQuery("zzz qqq xxx", ())).chunks == ()


def test_the_app_login_can_read_but_not_write(database: str) -> None:
    seed(database, CHUNKS, HashingEmbedder())
    create_reader_login(database, "kb_app_test", "test-only-password")
    create_reader_login(database, "kb_app_test", "test-only-password")  # idempotent
    password = "test-only-password"
    app = psycopg.conninfo.make_conninfo(database, user="kb_app_test", password=password)
    retriever = PgVectorRetriever(app, HashingEmbedder(), timeout_s=3.0)
    assert retriever.search(RetrievalQuery("sessions", (DefinitionTopic.SESSIONS,))).chunks
    with psycopg.connect(app) as connection, pytest.raises(psycopg.errors.InsufficientPrivilege):
        connection.execute("DELETE FROM kb_chunks")
