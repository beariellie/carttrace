"""Runtime settings and the composition root that wires adapters into the investigator."""

import os
from dataclasses import dataclass
from pathlib import Path

from investigator.domain import Mode
from investigator.drilldown import RuleDrillDown
from investigator.fixture import FixturePlanner, FixtureWarehouse
from investigator.graph import Investigator
from investigator.retrieval import KeywordRetriever, canonical_cards, load_corpus

# The curated corpus ships with the repository; containers set KB_DIR explicitly.
DEFAULT_KB_DIR = Path(__file__).resolve().parents[2] / "kb"
# Spec §8: runtime retrieval gets 3 seconds, including its one embedding call.
RETRIEVAL_TIMEOUT_S = 3.0
EMBEDDING_TIMEOUT_S = 2.0


class ConfigError(RuntimeError):
    """The runtime configuration cannot start the app."""


@dataclass(frozen=True)
class Settings:
    mode: Mode = Mode.FIXTURE
    kb_dir: Path = DEFAULT_KB_DIR

    @classmethod
    def from_env(cls) -> "Settings":
        raw = os.environ.get("APP_MODE", Mode.FIXTURE.value)
        try:
            mode = Mode(raw)
        except ValueError:
            raise ConfigError(f"APP_MODE must be 'fixture' or 'live', not {raw!r}") from None
        return cls(mode=mode, kb_dir=Path(os.environ.get("KB_DIR", DEFAULT_KB_DIR)))


def build_investigator(settings: Settings) -> Investigator:
    """The single place where concrete adapters are chosen."""
    if settings.mode is Mode.LIVE:
        raise ConfigError("Live mode needs the model planner adapter, which is not built yet.")
    chunks = load_corpus(settings.kb_dir)
    return Investigator(
        planner=FixturePlanner(),
        warehouse=FixtureWarehouse(),
        decider=RuleDrillDown(),
        retriever=KeywordRetriever(chunks),
        cards=canonical_cards(chunks),
        mode=settings.mode,
    )
