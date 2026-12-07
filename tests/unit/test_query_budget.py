from decimal import Decimal

import pytest

from investigator.analytics.contracts import (
    BucketTotals,
    FunnelCounts,
    QueryBudget,
    QueryBudgetError,
    QueryTimeoutError,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_budget_allows_three_jobs_per_request() -> None:
    budget = QueryBudget.starting_now(57.0, FakeClock())
    for _ in range(3):
        budget.reserve_job()
    with pytest.raises(QueryBudgetError):
        budget.reserve_job()
    assert budget.jobs_used == 3


def test_budget_counts_down_from_the_allowance() -> None:
    clock = FakeClock()
    budget = QueryBudget.starting_now(57.0, clock)
    clock.now += 50.0
    assert budget.remaining_s() == pytest.approx(7.0)


def test_no_job_starts_after_the_deadline() -> None:
    clock = FakeClock()
    budget = QueryBudget.starting_now(57.0, clock)
    clock.now += 57.0
    with pytest.raises(QueryTimeoutError):
        budget.reserve_job()
    assert budget.jobs_used == 0


def test_funnel_counts_must_not_increase_by_stage() -> None:
    with pytest.raises(ValueError):
        FunnelCounts(5, 4, 5, 1, 1, 0, 0)


def test_funnel_counts_reject_negative_quality_counters() -> None:
    with pytest.raises(ValueError):
        FunnelCounts(5, 4, 1, 1, 1, -1, 0)


def test_bucket_revenue_is_none_when_every_amount_is_missing() -> None:
    assert BucketTotals("mobile", 1, Decimal(0), 1).purchase_revenue_usd is None
    assert BucketTotals("desktop", 0, Decimal(0), 0).purchase_revenue_usd == Decimal(0)
