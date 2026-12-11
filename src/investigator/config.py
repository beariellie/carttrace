"""Runtime settings and the composition root that wires adapters into the investigator."""

import os
from dataclasses import dataclass
from pathlib import Path

from google.cloud import bigquery

from investigator.analytics.bigquery import MAX_BYTES_PER_JOB, BigQueryWarehouse
from investigator.analytics.registry import LOCATION
from investigator.domain import Mode
from investigator.drilldown import ModelDrillDown, RuleDrillDown
from investigator.embeddings import OllamaEmbedder
from investigator.fixture import FixturePlanner, FixtureWarehouse
from investigator.graph import Investigator
from investigator.kb_store import PgVectorRetriever
from investigator.models import OllamaModel
from investigator.planner import ModelPlanner
from investigator.retrieval import (
    FallbackRetriever,
    KeywordRetriever,
    Retriever,
    canonical_cards,
    load_corpus,
)

# The curated corpus ships with the repository; containers set KB_DIR explicitly.
DEFAULT_KB_DIR = Path(__file__).resolve().parents[2] / "kb"
# Spec §8: runtime retrieval gets 3 seconds, including its one embedding call.
RETRIEVAL_TIMEOUT_S = 3.0
EMBEDDING_TIMEOUT_S = 2.0
DEFAULT_OLLAMA_URL = "http://localhost:11434"
# The planner comparison (eval/planners.py) chose 8B: 23/24 held-out plans and 2/2
# drill-down agreement against 19/24 and 0/2 for 4B, at p95 5.9 s inside the 10 s budget.
DEFAULT_LLM_MODEL = "qwen3:8b"
DEFAULT_EMBEDDING_MODEL = "nomic-embed-text"


class ConfigError(RuntimeError):
    """The runtime configuration cannot start the app."""


@dataclass(frozen=True)
class LiveSettings:
    """Live mode only. The runtime model is always local (Ollama)."""

    bq_project_id: str
    max_bytes_per_job: int = MAX_BYTES_PER_JOB
    ollama_base_url: str = DEFAULT_OLLAMA_URL
    llm_model: str = DEFAULT_LLM_MODEL
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    database_url: str | None = None

    @classmethod
    def from_env(cls) -> "LiveSettings":
        project = os.environ.get("BQ_PROJECT_ID", "").strip()
        if not project:
            raise ConfigError("Live mode needs BQ_PROJECT_ID, the BigQuery billing project.")
        raw_bytes = os.environ.get("BQ_MAX_BYTES_PER_JOB", str(MAX_BYTES_PER_JOB))
        try:
            max_bytes = int(raw_bytes)
        except ValueError:
            raise ConfigError("BQ_MAX_BYTES_PER_JOB must be a whole number of bytes.") from None
        if not 0 < max_bytes <= MAX_BYTES_PER_JOB:
            raise ConfigError(f"BQ_MAX_BYTES_PER_JOB must be between 1 and {MAX_BYTES_PER_JOB}.")
        return cls(
            bq_project_id=project,
            max_bytes_per_job=max_bytes,
            ollama_base_url=os.environ.get("OLLAMA_BASE_URL", DEFAULT_OLLAMA_URL),
            llm_model=os.environ.get("LLM_MODEL", DEFAULT_LLM_MODEL),
            embedding_model=os.environ.get("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL),
            database_url=os.environ.get("DATABASE_URL") or None,
        )


@dataclass(frozen=True)
class Settings:
    mode: Mode = Mode.FIXTURE
    kb_dir: Path = DEFAULT_KB_DIR
    live: LiveSettings | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        raw = os.environ.get("APP_MODE", Mode.FIXTURE.value)
        try:
            mode = Mode(raw)
        except ValueError:
            raise ConfigError(f"APP_MODE must be 'fixture' or 'live', not {raw!r}") from None
        live = LiveSettings.from_env() if mode is Mode.LIVE else None
        return cls(mode=mode, kb_dir=Path(os.environ.get("KB_DIR", DEFAULT_KB_DIR)), live=live)


def build_investigator(settings: Settings) -> Investigator:
    """The single place where concrete adapters are chosen."""
    chunks = load_corpus(settings.kb_dir)
    keyword = KeywordRetriever(chunks)
    if settings.mode is Mode.FIXTURE:
        return Investigator(
            planner=FixturePlanner(),
            warehouse=FixtureWarehouse(),
            decider=RuleDrillDown(),
            retriever=keyword,
            cards=canonical_cards(chunks),
            mode=settings.mode,
            backends={"planner": "fixture rules", "retrieval": "keyword"},
        )
    if settings.live is None:
        raise ConfigError("Live mode needs its settings; build them with Settings.from_env().")
    live = settings.live
    model = OllamaModel(live.ollama_base_url, live.llm_model)
    client = bigquery.Client(project=live.bq_project_id, location=LOCATION)
    return Investigator(
        planner=ModelPlanner(model),
        warehouse=BigQueryWarehouse(client, live.max_bytes_per_job),
        decider=ModelDrillDown(model),
        retriever=_live_retriever(live, keyword),
        cards=canonical_cards(chunks),
        mode=settings.mode,
        backends={
            "planner": f"ollama:{live.llm_model}",
            "retrieval": "pgvector, keyword fallback" if live.database_url else "keyword",
        },
    )


def _live_retriever(live: LiveSettings, keyword: KeywordRetriever) -> Retriever:
    """pgvector with keyword fallback when a database is configured, else keyword search."""
    if live.database_url is None:
        return keyword
    embedder = OllamaEmbedder(live.ollama_base_url, live.embedding_model, EMBEDDING_TIMEOUT_S)
    primary = PgVectorRetriever(live.database_url, embedder, RETRIEVAL_TIMEOUT_S)
    return FallbackRetriever(primary, keyword)
