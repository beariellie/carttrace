"""Curated methodology retrieval (spec §6): the bundled corpus, its checks, and search.

The corpus is a folder of short, original Markdown summaries under `kb/`. Each file has a
small front-matter header. Every project-defined metric has exactly one canonical card, so a
definition can always be answered from the bundled files even if the vector store is down.
"""

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from investigator.domain import DefinitionTopic

TOP_K = 4
MIN_WORDS, MAX_WORDS = 80, 200
ALLOWED_SOURCE_HOSTS = frozenset({"support.google.com", "developers.google.com"})
FRONT_MATTER = re.compile(r"\A---\n(?P<header>.*?)\n---\n(?P<body>.*)\Z", re.DOTALL)
HEADER_FIELDS = ("id", "title", "kind", "topic", "tags", "source_url", "reviewed")
WORD = re.compile(r"[a-z0-9_]+")
STOPWORDS = frozenset(
    {
        *("a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from"),
        *("how", "i", "in", "is", "it", "its", "me", "of", "on", "or", "our", "the", "this"),
        *("to", "was", "we", "what", "when", "which", "who", "why", "with", "you", "your"),
    }
)
# The tag that marks a chunk as relevant to a topic, beyond its canonical card.
TOPIC_TAGS = {
    DefinitionTopic.SESSIONS: "sessions",
    DefinitionTopic.PURCHASE_EVENTS: "purchase events",
    DefinitionTopic.PURCHASE_REVENUE: "revenue",
    DefinitionTopic.FUNNEL: "funnel",
    DefinitionTopic.DEVICE: "device",
    DefinitionTopic.FIRST_USER_MEDIUM: "first user medium",
    DefinitionTopic.EXPORT_DATES: "dates",
}
# Keyword scores: the canonical card first, then topic-tagged chunks, then word overlap.
CANONICAL_SCORE, TOPIC_TAG_SCORE, TAG_PHRASE_SCORE, TITLE_WORD_SCORE = 20, 8, 3, 2


class ChunkKind(StrEnum):
    GOOGLE_REFERENCE = "google_reference"
    PROJECT_DEFINITION = "project_definition"


class CorpusError(ValueError):
    """The curated corpus is malformed, incomplete or cites a disallowed source."""


class RetrievalError(Exception):
    """The retrieval backend could not answer in time."""


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    title: str
    kind: ChunkKind
    topic: DefinitionTopic | None
    tags: tuple[str, ...]
    source_url: str
    reviewed: date
    body: str

    @property
    def content_sha256(self) -> str:
        fields = asdict(self) | {"reviewed": self.reviewed.isoformat()}
        canonical = json.dumps(fields, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(canonical.encode()).hexdigest()

    def embedding_text(self) -> str:
        return f"{self.title}\n{', '.join(self.tags)}\n{self.body}"


@dataclass(frozen=True)
class RetrievalQuery:
    text: str
    topics: tuple[DefinitionTopic, ...]


@dataclass(frozen=True)
class Retrieved:
    chunks: tuple[Chunk, ...]
    degraded: bool = False


class Retriever(Protocol):
    def search(self, query: RetrievalQuery) -> Retrieved: ...


def load_corpus(directory: Path) -> tuple[Chunk, ...]:
    """Parse and validate every `*.md` file in the folder, sorted by chunk ID."""
    chunks = tuple(
        parse_chunk(path.read_text(encoding="utf-8"), path.stem)
        for path in sorted(directory.glob("*.md"))
    )
    validate_corpus(chunks, repository_root=directory.parent)
    return chunks


def parse_chunk(text: str, name: str) -> Chunk:
    match = FRONT_MATTER.match(text)
    if match is None:
        raise CorpusError(f"{name}: missing front matter")
    header = dict(line.split(":", 1) for line in match["header"].splitlines() if line.strip())
    header = {key.strip(): value.strip() for key, value in header.items()}
    if tuple(header) != HEADER_FIELDS:
        raise CorpusError(f"{name}: front matter must list exactly {', '.join(HEADER_FIELDS)}")
    try:
        chunk = Chunk(
            chunk_id=header["id"],
            title=header["title"],
            kind=ChunkKind(header["kind"]),
            topic=DefinitionTopic(header["topic"]) if header["topic"] else None,
            tags=tuple(tag.strip().lower() for tag in header["tags"].split(",") if tag.strip()),
            source_url=header["source_url"],
            reviewed=date.fromisoformat(header["reviewed"]),
            body=" ".join(match["body"].split()),
        )
    except ValueError as error:
        raise CorpusError(f"{name}: {error}") from error
    if chunk.chunk_id != name:
        raise CorpusError(f"{name}: id must match the file name")
    return chunk


def validate_corpus(chunks: tuple[Chunk, ...], repository_root: Path) -> None:
    ids = [chunk.chunk_id for chunk in chunks]
    if len(set(ids)) != len(ids):
        raise CorpusError("chunk IDs must be unique")
    for chunk in chunks:
        words = len(chunk.body.split())
        if not MIN_WORDS <= words <= MAX_WORDS:
            raise CorpusError(f"{chunk.chunk_id}: {words} words, expected {MIN_WORDS}–{MAX_WORDS}")
        _check_source(chunk, repository_root)
        if chunk.topic is not None and chunk.kind is not ChunkKind.PROJECT_DEFINITION:
            raise CorpusError(f"{chunk.chunk_id}: only project definitions are canonical cards")
    canonical = [chunk.topic for chunk in chunks if chunk.topic is not None]
    if sorted(canonical) != sorted(DefinitionTopic):
        raise CorpusError("every definition topic needs exactly one canonical card")


def _check_source(chunk: Chunk, repository_root: Path) -> None:
    url = urlsplit(chunk.source_url)
    if url.scheme:
        if url.scheme != "https" or url.hostname not in ALLOWED_SOURCE_HOSTS:
            raise CorpusError(f"{chunk.chunk_id}: source host {url.hostname} is not allowed")
        return
    if not (repository_root / url.path).is_file():
        raise CorpusError(f"{chunk.chunk_id}: repository source {url.path} does not exist")


def canonical_cards(chunks: Iterable[Chunk]) -> dict[DefinitionTopic, Chunk]:
    return {chunk.topic: chunk for chunk in chunks if chunk.topic is not None}


def words(text: str) -> set[str]:
    return set(WORD.findall(text.lower())) - STOPWORDS


class KeywordRetriever:
    """Deterministic tag and keyword search over the bundled corpus (fixture and fallback)."""

    def __init__(self, chunks: tuple[Chunk, ...]) -> None:
        self._chunks = chunks

    def search(self, query: RetrievalQuery) -> Retrieved:
        scored = [(self._score(chunk, query), chunk.chunk_id, chunk) for chunk in self._chunks]
        ranked = sorted(
            (item for item in scored if item[0] > 0), key=lambda item: (-item[0], item[1])
        )
        return Retrieved(tuple(chunk for _, _, chunk in ranked[:TOP_K]))

    @staticmethod
    def _score(chunk: Chunk, query: RetrievalQuery) -> int:
        query_words = words(query.text)
        phrase_text = f" {' '.join(WORD.findall(query.text.lower()))} "
        score = CANONICAL_SCORE if chunk.topic in query.topics else 0
        score += TOPIC_TAG_SCORE * sum(TOPIC_TAGS[topic] in chunk.tags for topic in query.topics)
        score += TAG_PHRASE_SCORE * sum(f" {tag} " in phrase_text for tag in chunk.tags)
        score += TITLE_WORD_SCORE * len(words(chunk.title) & query_words)
        return score + len(words(chunk.body) & query_words)


class FallbackRetriever:
    """Uses the primary backend, and the bundled keyword search if it fails."""

    def __init__(self, primary: Retriever, fallback: KeywordRetriever) -> None:
        self._primary = primary
        self._fallback = fallback

    def search(self, query: RetrievalQuery) -> Retrieved:
        try:
            return self._primary.search(query)
        except RetrievalError:
            return Retrieved(self._fallback.search(query).chunks, degraded=True)
