"""Typed results of the analytics tools and the warehouse port they come through."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from investigator.domain import ComparisonWindows


class DataUnavailableError(Exception):
    """The warehouse has no data for the requested windows."""


@dataclass(frozen=True)
class OverviewTotals:
    """Overview aggregates for one window, at the grains defined in spec §3."""

    purchase_events: int
    recorded_revenue_usd: Decimal
    missing_revenue_rows: int
    duplicate_transaction_rows: int
    sessions: int

    def __post_init__(self) -> None:
        counts = (
            self.purchase_events,
            self.missing_revenue_rows,
            self.duplicate_transaction_rows,
            self.sessions,
        )
        if min(counts) < 0:
            raise ValueError("overview counts cannot be negative")
        if self.missing_revenue_rows > self.purchase_events:
            raise ValueError("more missing revenue rows than purchase events")

    @property
    def purchase_revenue_usd(self) -> Decimal | None:
        """Recorded revenue, or None when every purchase row lacks an amount."""
        if self.purchase_events > 0 and self.missing_revenue_rows == self.purchase_events:
            return None
        return self.recorded_revenue_usd

    @property
    def revenue_complete(self) -> bool:
        return self.missing_revenue_rows == 0


@dataclass(frozen=True)
class OverviewResult:
    windows: ComparisonWindows
    focus: OverviewTotals
    baseline: OverviewTotals
    template_version: str


class Warehouse(Protocol):
    def get_overview(self, windows: ComparisonWindows) -> OverviewResult: ...
