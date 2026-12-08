"""Runtime settings and the composition root that wires adapters into the investigator."""

import os
from dataclasses import dataclass

from investigator.domain import Mode
from investigator.drilldown import RuleDrillDown
from investigator.fixture import FixturePlanner, FixtureWarehouse
from investigator.graph import Investigator


class ConfigError(RuntimeError):
    """The runtime configuration cannot start the app."""


@dataclass(frozen=True)
class Settings:
    mode: Mode = Mode.FIXTURE

    @classmethod
    def from_env(cls) -> "Settings":
        raw = os.environ.get("APP_MODE", Mode.FIXTURE.value)
        try:
            return cls(mode=Mode(raw))
        except ValueError:
            raise ConfigError(f"APP_MODE must be 'fixture' or 'live', not {raw!r}") from None


def build_investigator(settings: Settings) -> Investigator:
    """The single place where concrete adapters are chosen."""
    if settings.mode is Mode.LIVE:
        raise ConfigError(
            "Live mode needs the BigQuery and model adapters, which are not built yet."
        )
    return Investigator(
        planner=FixturePlanner(),
        warehouse=FixtureWarehouse(),
        decider=RuleDrillDown(),
        mode=settings.mode,
    )
