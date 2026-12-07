from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fixtures.ga4_synthetic import EVENTS, EXPECTED

from investigator.domain import ComparisonWindows, DateWindow


def test_event_date_is_the_utc_date_of_the_timestamp() -> None:
    # The real sample has this property for 100% of rows (docs/dataset-validation.md).
    for event in EVENTS:
        utc = datetime.fromtimestamp(event["event_timestamp"] / 1_000_000, tz=UTC)
        assert event["event_date"] == utc.strftime("%Y%m%d")


def test_expected_windows_are_a_server_derived_comparison() -> None:
    focus_day = date.fromisoformat(EXPECTED["focus_date"])
    windows = ComparisonWindows.for_focus(DateWindow(focus_day, focus_day))
    assert windows.baseline.start.isoformat() == EXPECTED["baseline_date"]


@pytest.mark.parametrize("dimension", ["device", "first_user_medium"])
@pytest.mark.parametrize("period", ["baseline", "focus"])
def test_hand_calculated_breakdowns_reconcile_with_the_overview(
    dimension: str, period: str
) -> None:
    buckets = EXPECTED[dimension][period].values()
    overview = EXPECTED["overview"][period]
    assert sum(events for events, _ in buckets) == overview["purchase_events"]
    recorded = sum(Decimal(revenue) for _, revenue in buckets if revenue is not None)
    assert recorded == Decimal(overview["recorded_revenue_usd"])


@pytest.mark.parametrize("period", ["baseline", "focus"])
def test_hand_calculated_funnel_never_increases(period: str) -> None:
    funnel = EXPECTED["funnel"][period]
    stages = [funnel[name] for name in ("started", "viewed", "carted", "checked_out", "purchased")]
    assert stages == sorted(stages, reverse=True)
