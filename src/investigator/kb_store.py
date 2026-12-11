"""The pgvector knowledge-base store: migrations, seeding and vector search (spec §6).

Seeding runs in two phases. The load phase embeds only chunks whose content or embedding
model changed, reusing stored vectors for the rest. The activation phase replaces the whole
active set in one transaction, so a failed seed leaves the previous corpus readable.
"""

import hashlib
import math
import time
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from investigator.domain import DefinitionTopic
from investigator.embeddings import Embedder, check_vector
from investigator.request_context import OVERVIEW_RESERVE_S, cap
from investigator.retrieval import (
    TOP_K,
    TOPIC_TAGS,
    Chunk,
    ChunkKind,
    RetrievalError,
    RetrievalQuery,
    Retrieved,
)

# Chunks outside the query's topics are added only if they are this close (cosine distance).
MAX_FILL_DISTANCE = 0.5
MIGRATIONS_TABLE = "schema_migrations"

SEARCH_SQL = """
SELECT chunk_id, title, kind, topic, tags, url, reviewed, body,
  -- COALESCE: a NULL topic must rank as off-topic. In descending order PostgreSQL puts
  -- NULL before TRUE, which would let an untagged card take an on-topic card's slot.
  COALESCE(topic = ANY(%(topics)s::text[]) OR tags && %(topic_tags)s::text[], FALSE) AS on_topic
FROM kb_chunks
WHERE embedding_model = %(model)s
  AND (topic = ANY(%(topics)s::text[]) OR tags && %(topic_tags)s::text[]
       OR embedding <=> %(vector)s::vector <= %(max_distance)s)
ORDER BY on_topic DESC, embedding <=> %(vector)s::vector, chunk_id
LIMIT %(limit)s
"""
CORPUS_EXISTS_SQL = "SELECT EXISTS (SELECT 1 FROM kb_chunks WHERE embedding_model = %s)"


@dataclass(frozen=True)
class SeedReport:
    corpus_version: str
    embedded: int
    reused: int


def apply_migrations(conninfo: str, directory: Path) -> list[str]:
    """Apply each `NNN_*.sql` file once, in order. Returns the names applied this time."""
    applied: list[str] = []
    with psycopg.connect(conninfo) as connection:
        connection.execute(
            f"CREATE TABLE IF NOT EXISTS {MIGRATIONS_TABLE} "
            "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {row[0] for row in connection.execute(f"SELECT name FROM {MIGRATIONS_TABLE}")}
        for path in sorted(directory.glob("*.sql")):
            if path.name in done:
                continue
            with connection.transaction():
                connection.execute(path.read_text(encoding="utf-8"))  # type: ignore[arg-type]
                connection.execute(
                    f"INSERT INTO {MIGRATIONS_TABLE} (name) VALUES (%s)", (path.name,)
                )
            applied.append(path.name)
    return applied


def create_reader_login(conninfo: str, login: str, password: str) -> None:
    """Create or update a login role whose only privilege is membership in kb_reader."""
    role = sql.Identifier(login)
    with psycopg.connect(conninfo) as connection:
        exists = connection.execute(
            "SELECT EXISTS (SELECT FROM pg_roles WHERE rolname = %s)", (login,)
        ).fetchone()
        verb = sql.SQL("ALTER") if exists and exists[0] else sql.SQL("CREATE")
        connection.execute(
            sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(verb, role, sql.Literal(password))
        )
        connection.execute(sql.SQL("GRANT kb_reader TO {}").format(role))


def corpus_version(chunks: tuple[Chunk, ...]) -> str:
    digest = hashlib.sha256("".join(chunk.content_sha256 for chunk in chunks).encode())
    return digest.hexdigest()[:16]


def seed(conninfo: str, chunks: tuple[Chunk, ...], embedder: Embedder) -> SeedReport:
    """Embed what changed, then atomically replace the active corpus."""
    version = corpus_version(chunks)
    with psycopg.connect(conninfo) as connection:
        stored = _stored_vectors(connection, embedder.model)
        changed = [chunk for chunk in chunks if chunk.content_sha256 not in stored]
        fresh = embedder.embed_documents([chunk.embedding_text() for chunk in changed])
        if len(fresh) != len(changed):
            raise RetrievalError("the embedder returned the wrong number of vectors")
        vectors = stored | {
            chunk.content_sha256: check_vector(vector)
            for chunk, vector in zip(changed, fresh, strict=True)
        }
        with connection.transaction():
            connection.execute("DELETE FROM kb_chunks")
            for chunk in chunks:
                _insert(connection, chunk, version, embedder.model, vectors[chunk.content_sha256])
    return SeedReport(version, embedded=len(changed), reused=len(chunks) - len(changed))


def _stored_vectors(connection: psycopg.Connection, model: str) -> dict[str, list[float]]:
    rows = connection.execute(
        "SELECT content_sha256, embedding::text FROM kb_chunks WHERE embedding_model = %s",
        (model,),
    )
    return {sha: _parse_vector(text) for sha, text in rows}


def _insert(
    connection: psycopg.Connection, chunk: Chunk, version: str, model: str, vector: list[float]
) -> None:
    connection.execute(
        "INSERT INTO kb_chunks (chunk_id, title, body, url, tags, kind, topic, reviewed, "
        "content_sha256, corpus_version, embedding_model, embedding) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)",
        (
            chunk.chunk_id,
            chunk.title,
            chunk.body,
            chunk.source_url,
            list(chunk.tags),
            chunk.kind.value,
            chunk.topic.value if chunk.topic else None,
            chunk.reviewed,
            chunk.content_sha256,
            version,
            model,
            _vector_literal(vector),
        ),
    )


class PgVectorRetriever:
    """Cosine search over the active corpus: on-topic chunks first, then by distance."""

    def __init__(self, conninfo: str, embedder: Embedder, timeout_s: float) -> None:
        self._conninfo = conninfo
        self._embedder = embedder
        self._timeout_s = timeout_s

    def search(self, query: RetrievalQuery) -> Retrieved:
        # The embedding call and the database share one allowance, inside the request's
        # deadline and leaving time for the overview query. Without time, keyword search runs.
        started = time.monotonic()
        allowance = cap(self._timeout_s, OVERVIEW_RESERVE_S)
        if allowance <= 0:
            raise RetrievalError("no request time left for vector search")
        vector = self._embedder.embed_query(query.text)
        left = allowance - (time.monotonic() - started)
        if left <= 0.1:
            raise RetrievalError("the embedding call used the vector search allowance")
        parameters = {
            "topics": [topic.value for topic in query.topics],
            "topic_tags": [TOPIC_TAGS[topic] for topic in query.topics],
            "model": self._embedder.model,
            "vector": _vector_literal(vector),
            "max_distance": MAX_FILL_DISTANCE,
            "limit": TOP_K,
        }
        try:
            with psycopg.connect(
                self._conninfo,
                connect_timeout=max(1, math.ceil(left)),
                # Each statement gets what is left; the second only runs on an empty result.
                options=f"-c statement_timeout={max(1, int(left * 1000))}",
                row_factory=dict_row,
            ) as connection:
                rows = connection.execute(SEARCH_SQL, parameters).fetchall()  # type: ignore[arg-type]
                exists = (
                    rows
                    or connection.execute(CORPUS_EXISTS_SQL, (self._embedder.model,)).fetchone()[
                        "exists"
                    ]
                )  # type: ignore[index]
        except psycopg.Error as error:
            raise RetrievalError("the knowledge base is unavailable") from error
        if not exists:
            raise RetrievalError(f"no active corpus is embedded with {self._embedder.model}")
        return Retrieved(tuple(_chunk(row) for row in rows))


def _chunk(row: dict) -> Chunk:
    return Chunk(
        chunk_id=row["chunk_id"],
        title=row["title"],
        kind=ChunkKind(row["kind"]),
        topic=DefinitionTopic(row["topic"]) if row["topic"] else None,
        tags=tuple(row["tags"]),
        source_url=row["url"],
        reviewed=row["reviewed"],
        body=row["body"],
    )


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"


def _parse_vector(text: str) -> list[float]:
    return [float(value) for value in text.strip("[]").split(",")]
