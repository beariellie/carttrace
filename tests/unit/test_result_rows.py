from decimal import Decimal

import pytest

from investigator.analytics.contracts import DEVICE_BUCKETS, ResultShapeError
from investigator.analytics.rows import parse_breakdown, parse_funnel, parse_overview
from investigator.domain import Breakdown
from investigator.fixture import HOLIDAY_DROP

VERSION = "overview@1"


def overview_row(period: str, **overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "period": period,
        "purchase_events": 3,
        "recorded_revenue_usd": Decimal("65.00"),
        "missing_revenue_rows": 1,
        "duplicate_transaction_rows": 0,
        "sessions": 2,
        "invalid_key_starts": 1,
    }
    return row | overrides


def funnel_row(period: str, **overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "period": period,
        "started": 5,
        "viewed": 4,
        "carted": 1,
        "checked_out": 1,
        "purchased": 1,
        "purchase_sessions_skipping_stage": 2,
        "invalid_key_events": 0,
    }
    return row | overrides


def test_overview_rows_become_typed_totals_per_period() -> None:
    result = parse_overview(
        [overview_row("focus"), overview_row("baseline", sessions=5)], HOLIDAY_DROP, VERSION
    )
    assert result.focus.sessions == 2 and result.baseline.sessions == 5
    assert result.focus.recorded_revenue_usd == Decimal("65.00")
    assert result.template_version == VERSION and result.windows == HOLIDAY_DROP


def test_a_period_without_rows_is_zero_not_missing() -> None:
    result = parse_overview([overview_row("focus")], HOLIDAY_DROP, VERSION)
    assert result.baseline.purchase_events == 0
    assert result.baseline.purchase_revenue_usd == Decimal(0)
    assert result.baseline.sessions == 0


@pytest.mark.parametrize(
    "rows",
    [
        [overview_row("yesterday")],
        [overview_row("focus"), overview_row("focus")],
        [overview_row("focus", sessions=True)],
        [overview_row("focus", sessions=2.0)],
        [overview_row("focus", sessions=None)],
        [overview_row("focus", recorded_revenue_usd=65.0)],
        [overview_row("focus", recorded_revenue_usd=Decimal("NaN"))],
        [overview_row("focus", missing_revenue_rows=4)],
    ],
    ids=[
        "unknown-period",
        "duplicate-period",
        "bool-count",
        "float-count",
        "null-count",
        "float-money",
        "nan-money",
        "impossible-missing",
    ],
)
def test_off_shape_overview_rows_are_rejected(rows: list[dict[str, object]]) -> None:
    with pytest.raises(ResultShapeError):
        parse_overview(rows, HOLIDAY_DROP, VERSION)


def bucket_row(period: str, bucket: str, events: int, revenue: str, missing: int = 0):
    return {
        "period": period,
        "bucket": bucket,
        "purchase_events": events,
        "recorded_revenue_usd": Decimal(revenue),
        "missing_revenue_rows": missing,
    }


def test_breakdown_fills_the_whole_bucket_domain_in_declared_order() -> None:
    rows = [bucket_row("focus", "tablet", 1, "40.00"), bucket_row("focus", "mobile", 1, "0", 1)]
    result = parse_breakdown(rows, HOLIDAY_DROP, Breakdown.DEVICE, "breakdown@1")
    assert tuple(bucket.bucket for bucket in result.focus) == DEVICE_BUCKETS
    assert tuple(bucket.bucket for bucket in result.baseline) == DEVICE_BUCKETS
    by_label = {bucket.bucket: bucket for bucket in result.focus}
    assert by_label["tablet"].purchase_revenue_usd == Decimal("40.00")
    assert by_label["mobile"].purchase_revenue_usd is None  # rows exist, every amount missing
    assert by_label["desktop"].purchase_events == 0
    assert by_label["desktop"].purchase_revenue_usd == Decimal(0)


def test_breakdown_rejects_an_uncontrolled_label() -> None:
    rows = [bucket_row("focus", "smart tv", 1, "25.00")]
    with pytest.raises(ResultShapeError):
        parse_breakdown(rows, HOLIDAY_DROP, Breakdown.DEVICE, "breakdown@1")


def test_breakdown_rejects_a_medium_label_for_device() -> None:
    rows = [bucket_row("focus", "organic", 1, "25.00")]
    with pytest.raises(ResultShapeError):
        parse_breakdown(rows, HOLIDAY_DROP, Breakdown.DEVICE, "breakdown@1")


def test_funnel_rows_become_typed_counts() -> None:
    result = parse_funnel([funnel_row("baseline")], HOLIDAY_DROP, "funnel@1")
    assert result.baseline.stages == (5, 4, 1, 1, 1)
    assert result.focus.stages == (0, 0, 0, 0, 0)


def test_funnel_rows_that_increase_are_rejected() -> None:
    with pytest.raises(ResultShapeError):
        parse_funnel([funnel_row("focus", carted=6)], HOLIDAY_DROP, "funnel@1")
