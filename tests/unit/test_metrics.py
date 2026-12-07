from decimal import Decimal

import pytest

from investigator.analytics.contracts import OverviewTotals
from investigator.analytics.metrics import delta, relative_change_pct


def test_delta_is_focus_minus_baseline() -> None:
    assert delta(Decimal("15380.50"), Decimal("48120.00")) == Decimal("-32739.50")
    assert delta(260, 700) == -440


def test_delta_is_none_when_a_side_is_missing() -> None:
    assert delta(None, Decimal("1.00")) is None
    assert delta(5, None) is None


def test_relative_change_uses_unrounded_values() -> None:
    # -440 / 700 = -0.628571428..., so -62.857142...%
    pct = relative_change_pct(260, 700)
    assert pct is not None
    assert pct.quantize(Decimal("0.000001")) == Decimal("-62.857143")


def test_money_math_is_exact() -> None:
    assert delta(Decimal("0.3"), Decimal("0.1")) == Decimal("0.2")


@pytest.mark.parametrize("baseline", [0, Decimal("0"), -5])
def test_relative_change_is_none_for_a_baseline_that_is_not_positive(baseline: int) -> None:
    assert relative_change_pct(500, baseline) is None


def test_relative_change_is_none_when_a_side_is_missing() -> None:
    assert relative_change_pct(None, 10) is None
    assert relative_change_pct(10, None) is None


def totals(**overrides: object) -> OverviewTotals:
    values: dict[str, object] = {
        "purchase_events": 4,
        "recorded_revenue_usd": Decimal("120.00"),
        "missing_revenue_rows": 0,
        "duplicate_transaction_rows": 0,
        "sessions": 5,
        "invalid_key_starts": 0,
    }
    values.update(overrides)
    return OverviewTotals(**values)  # type: ignore[arg-type]


def test_revenue_is_zero_with_no_purchases() -> None:
    result = totals(purchase_events=0, recorded_revenue_usd=Decimal("0"))
    assert result.purchase_revenue_usd == Decimal("0")
    assert result.revenue_complete


def test_revenue_is_none_when_every_amount_is_missing() -> None:
    result = totals(purchase_events=3, recorded_revenue_usd=Decimal("0"), missing_revenue_rows=3)
    assert result.purchase_revenue_usd is None


def test_partial_coverage_keeps_the_recorded_subtotal() -> None:
    result = totals(
        purchase_events=3, recorded_revenue_usd=Decimal("65.00"), missing_revenue_rows=1
    )
    assert result.purchase_revenue_usd == Decimal("65.00")
    assert not result.revenue_complete


def test_totals_reject_impossible_counts() -> None:
    with pytest.raises(ValueError):
        totals(sessions=-1)
    with pytest.raises(ValueError):
        totals(purchase_events=1, missing_revenue_rows=2)
    with pytest.raises(ValueError):
        totals(invalid_key_starts=-1)
