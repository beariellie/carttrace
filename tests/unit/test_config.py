import pytest

from investigator import config
from investigator.analytics.bigquery import MAX_BYTES_PER_JOB
from investigator.config import ConfigError, LiveSettings, Settings, build_investigator
from investigator.domain import Mode
from investigator.retrieval import FallbackRetriever, KeywordRetriever


@pytest.fixture
def live_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in ("BQ_MAX_BYTES_PER_JOB", "DATABASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_MODE", "live")
    monkeypatch.setenv("BQ_PROJECT_ID", "example-project")
    return monkeypatch


def test_fixture_mode_is_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_MODE", raising=False)
    settings = Settings.from_env()
    assert settings.mode is Mode.FIXTURE and settings.live is None


def test_an_unknown_mode_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_MODE", "prod")
    with pytest.raises(ConfigError, match="fixture' or 'live"):
        Settings.from_env()


def test_live_mode_needs_a_billing_project(live_env: pytest.MonkeyPatch) -> None:
    live_env.delenv("BQ_PROJECT_ID")
    with pytest.raises(ConfigError, match="BQ_PROJECT_ID"):
        Settings.from_env()


@pytest.mark.parametrize("value", ["lots", "0", str(MAX_BYTES_PER_JOB + 1)])
def test_the_byte_cap_can_only_be_lowered(live_env: pytest.MonkeyPatch, value: str) -> None:
    live_env.setenv("BQ_MAX_BYTES_PER_JOB", value)
    with pytest.raises(ConfigError, match="BQ_MAX_BYTES_PER_JOB"):
        Settings.from_env()


def test_live_defaults_are_local_and_capped(live_env: pytest.MonkeyPatch) -> None:
    live = Settings.from_env().live
    assert live == LiveSettings(bq_project_id="example-project")
    assert live.llm_model == "qwen3:8b" and live.max_bytes_per_job == MAX_BYTES_PER_JOB


class FakeBigQueryClient:
    def __init__(self, project: str, location: str) -> None:
        self.project, self.location = project, location


def test_live_mode_wires_the_model_planner_and_keyword_search(
    live_env: pytest.MonkeyPatch,
) -> None:
    live_env.setattr(config.bigquery, "Client", FakeBigQueryClient)
    investigator = build_investigator(Settings.from_env())
    assert investigator.mode is Mode.LIVE
    assert type(investigator._planner).__name__ == "ModelPlanner"
    assert type(investigator._decider).__name__ == "ModelDrillDown"
    assert isinstance(investigator._retriever, KeywordRetriever)


def test_a_database_adds_pgvector_with_keyword_fallback(live_env: pytest.MonkeyPatch) -> None:
    live_env.setattr(config.bigquery, "Client", FakeBigQueryClient)
    live_env.setenv("DATABASE_URL", "postgresql://reader@localhost/kb")
    investigator = build_investigator(Settings.from_env())
    assert isinstance(investigator._retriever, FallbackRetriever)
