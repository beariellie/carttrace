"""Typed results of the analytics tools, their errors, and the warehouse port."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from investigator.analytics.metrics import recorded_revenue_or_none
from investigator.domain import Breakdown, ComparisonWindows

# Spec §8: each request may run at most 3 warehouse jobs.
MAX_JOBS_PER_REQUEST = 3

DEVICE_BUCKETS = ("desktop", "mobile", "tablet", "unknown", "other")
MEDIUM_BUCKETS = ("organic", "cpc", "referral", "email", "(none)", "unknown", "other")
BUCKETS: dict[Breakdown, tuple[str, ...]] = {
    Breakdown.DEVICE: DEVICE_BUCKETS,
    Breakdown.FIRST_USER_MEDIUM: MEDIUM_BUCKETS,
}


class Period(StrEnum):
    FOCUS = "focus"
    BASELINE = "baseline"


class WarehouseError(Exception):
    """An analytics tool could not return a verified result."""


class DataUnavailableError(WarehouseError):
    """The warehouse has no data for the requested windows."""


class QueryBudgetError(WarehouseError):
    """The request's job cap or the per-job byte cap would be exceeded."""


class QueryTimeoutError(WarehouseError):
    """The request deadline passed before the query finished."""


class QueryFailedError(WarehouseError):
    """The warehouse rejected the query or its outcome could not be confirmed."""


class ResultShapeError(WarehouseError):
    """A template returned rows that do not match its declared shape."""


def _check_counts(*counts: int) -> None:
    if min(counts) < 0:
        raise ValueError("counts cannot be negative")


@dataclass(frozen=True)
class OverviewTotals:
    """Overview aggregates for one window, at the grains defined in spec §3."""

    purchase_events: int
    recorded_revenue_usd: Decimal
    missing_revenue_rows: int
    duplicate_transaction_rows: int
    sessions: int
    invalid_key_starts: int

    def __post_init__(self) -> None:
        _check_counts(
            self.purchase_events,
            self.missing_revenue_rows,
            self.duplicate_transaction_rows,
            self.sessions,
            self.invalid_key_starts,
        )
        if self.missing_revenue_rows > self.purchase_events:
            raise ValueError("more missing revenue rows than purchase events")

    @property
    def purchase_revenue_usd(self) -> Decimal | None:
        """Recorded revenue, or None when every purchase row lacks an amount."""
        return recorded_revenue_or_none(
            self.purchase_events, self.missing_revenue_rows, self.recorded_revenue_usd
        )

    @property
    def revenue_complete(self) -> bool:
        return self.missing_revenue_rows == 0


@dataclass(frozen=True)
class OverviewResult:
    windows: ComparisonWindows
    focus: OverviewTotals
    baseline: OverviewTotals
    template_version: str


@dataclass(frozen=True)
class BucketTotals:
    """Purchase events and revenue for one controlled bucket in one window."""

    bucket: str
    purchase_events: int
    recorded_revenue_usd: Decimal
    missing_revenue_rows: int

    def __post_init__(self) -> None:
        _check_counts(self.purchase_events, self.missing_revenue_rows)
        if self.missing_revenue_rows > self.purchase_events:
            raise ValueError("more missing revenue rows than purchase events")

    @property
    def purchase_revenue_usd(self) -> Decimal | None:
        return recorded_revenue_or_none(
            self.purchase_events, self.missing_revenue_rows, self.recorded_revenue_usd
        )


@dataclass(frozen=True)
class BreakdownResult:
    """Per-window buckets, always the full controlled domain in its declared order."""

    windows: ComparisonWindows
    dimension: Breakdown
    focus: tuple[BucketTotals, ...]
    baseline: tuple[BucketTotals, ...]
    template_version: str


@dataclass(frozen=True)
class FunnelCounts:
    """Strict ordered funnel session counts and quality counters for one window."""

    started: int
    viewed: int
    carted: int
    checked_out: int
    purchased: int
    purchase_sessions_skipping_stage: int
    invalid_key_events: int

    def __post_init__(self) -> None:
        stages = self.stages
        _check_counts(*stages, self.purchase_sessions_skipping_stage, self.invalid_key_events)
        if list(stages) != sorted(stages, reverse=True):
            raise ValueError("funnel stage counts must not increase")

    @property
    def stages(self) -> tuple[int, ...]:
        return (self.started, self.viewed, self.carted, self.checked_out, self.purchased)


@dataclass(frozen=True)
class FunnelResult:
    windows: ComparisonWindows
    focus: FunnelCounts
    baseline: FunnelCounts
    template_version: str


@dataclass
class QueryBudget:
    """One request's warehouse allowance: a job cap and a deadline (spec §8).

    Also the request's ledger of jobs started and bytes processed, for the response.
    """

    deadline: float
    clock: Callable[[], float] = time.monotonic
    max_jobs: int = MAX_JOBS_PER_REQUEST
    jobs_used: int = 0
    processed_bytes: int = 0
    # An optional ceiling on bytes across the request, checked against each dry-run estimate
    # before submission. Validation scripts use it to keep a whole run inside a stated cost.
    byte_allowance: int | None = None

    @classmethod
    def starting_now(
        cls, allowance_s: float, clock: Callable[[], float] = time.monotonic
    ) -> "QueryBudget":
        return cls(deadline=clock() + allowance_s, clock=clock)

    def remaining_s(self) -> float:
        return self.deadline - self.clock()

    def reserve_job(self) -> None:
        """Claim one job slot, or raise if the cap or the deadline has been reached."""
        if self.jobs_used >= self.max_jobs:
            raise QueryBudgetError(f"this request already used its {self.max_jobs} queries")
        if self.remaining_s() <= 0:
            raise QueryTimeoutError("the request deadline passed before the query could start")
        self.jobs_used += 1

    def check_estimate(self, estimate: int) -> None:
        """Refuse a job whose dry-run estimate would take the request past its allowance."""
        allowance = self.byte_allowance
        if allowance is not None and self.processed_bytes + estimate > allowance:
            raise QueryBudgetError(
                f"estimate {estimate} bytes would pass the {allowance}-byte allowance"
            )


class Warehouse(Protocol):
    """The three typed analytics tools (spec §4). Each call uses one job from the budget."""

    def get_overview(self, windows: ComparisonWindows, budget: QueryBudget) -> OverviewResult: ...

    def get_breakdown(
        self, windows: ComparisonWindows, dimension: Breakdown, budget: QueryBudget
    ) -> BreakdownResult: ...

    def get_funnel(self, windows: ComparisonWindows, budget: QueryBudget) -> FunnelResult: ...
