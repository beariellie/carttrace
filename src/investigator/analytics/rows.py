"""Turn template output rows into typed results, rejecting anything off-shape.

Each template returns at most one row per period (per bucket for the breakdown). A period
or bucket with no in-scope events has no row, which means zero, not missing data.
"""

from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import Any

from investigator.analytics.contracts import (
    BUCKETS,
    BreakdownResult,
    BucketTotals,
    FunnelCounts,
    FunnelResult,
    OverviewResult,
    OverviewTotals,
    Period,
    ResultShapeError,
)
from investigator.domain import Breakdown, ComparisonWindows

type Row = Mapping[str, Any]

OVERVIEW_COUNTS = (
    "purchase_events",
    "missing_revenue_rows",
    "duplicate_transaction_rows",
    "sessions",
    "invalid_key_starts",
)
BUCKET_COUNTS = ("purchase_events", "missing_revenue_rows")
FUNNEL_COUNTS = (
    "started",
    "viewed",
    "carted",
    "checked_out",
    "purchased",
    "purchase_sessions_skipping_stage",
    "invalid_key_events",
)


def parse_overview(rows: Iterable[Row], windows: ComparisonWindows, version: str) -> OverviewResult:
    by_period = _index(rows, ("period",))
    totals = {
        period: _build(OverviewTotals, by_period.get((period,)), OVERVIEW_COUNTS, money=True)
        for period in Period
    }
    return OverviewResult(windows, totals[Period.FOCUS], totals[Period.BASELINE], version)


def parse_breakdown(
    rows: Iterable[Row], windows: ComparisonWindows, dimension: Breakdown, version: str
) -> BreakdownResult:
    by_key = _index(rows, ("period", "bucket"))
    domain = BUCKETS[dimension]
    unknown = {bucket for _, bucket in by_key if bucket not in domain}
    if unknown:
        raise ResultShapeError(f"uncontrolled {dimension} bucket labels: {sorted(unknown)}")
    buckets = {
        period: tuple(
            _build(
                BucketTotals, by_key.get((period, label)), BUCKET_COUNTS, money=True, bucket=label
            )
            for label in domain
        )
        for period in Period
    }
    return BreakdownResult(
        windows, dimension, buckets[Period.FOCUS], buckets[Period.BASELINE], version
    )


def parse_funnel(rows: Iterable[Row], windows: ComparisonWindows, version: str) -> FunnelResult:
    by_period = _index(rows, ("period",))
    counts = {
        period: _build(FunnelCounts, by_period.get((period,)), FUNNEL_COUNTS, money=False)
        for period in Period
    }
    return FunnelResult(windows, counts[Period.FOCUS], counts[Period.BASELINE], version)


def _index(rows: Iterable[Row], key_columns: tuple[str, ...]) -> dict[tuple[str, ...], Row]:
    indexed: dict[tuple[str, ...], Row] = {}
    for row in rows:
        key = tuple(row.get(column) for column in key_columns)
        if key[0] not in tuple(Period):
            raise ResultShapeError(f"unexpected period {key[0]!r}")
        if key in indexed:
            raise ResultShapeError(f"duplicate result row for {key}")
        indexed[key] = row
    return indexed


def _build[T](
    kind: type[T], row: Row | None, counts: tuple[str, ...], *, money: bool, **labels: str
) -> T:
    values: dict[str, Any] = {name: _count(row, name) for name in counts}
    if money:
        values["recorded_revenue_usd"] = _money(row)
    try:
        return kind(**labels, **values)
    except ValueError as error:
        raise ResultShapeError(str(error)) from error


def _count(row: Row | None, name: str) -> int:
    value = 0 if row is None else row.get(name)
    if type(value) is not int:  # bool is an int subclass and is not a count
        raise ResultShapeError(f"{name} must be an integer, got {type(value).__name__}")
    return value


def _money(row: Row | None) -> Decimal:
    value = Decimal(0) if row is None else row.get("recorded_revenue_usd")
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ResultShapeError("recorded_revenue_usd must be a finite NUMERIC value")
    return value
