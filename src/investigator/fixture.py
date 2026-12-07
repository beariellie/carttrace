"""Zero-credential adapters for fixture mode. Every figure here is synthetic."""

from decimal import Decimal

from investigator.analytics.contracts import (
    DataUnavailableError,
    OverviewResult,
    OverviewTotals,
    QueryBudget,
)
from investigator.contracts import InvestigationRequest
from investigator.domain import EXAMPLE_FOCUS, ComparisonWindows, Intent, Plan

FIXTURE_TEMPLATE_VERSION = "overview@fixture-1"

HOLIDAY_DROP = ComparisonWindows.for_focus(EXAMPLE_FOCUS)


class FixturePlanner:
    """Canned planner: compares whatever focus window the request supplies."""

    def plan(self, request: InvestigationRequest) -> Plan:
        if request.focus is None:
            return Plan(intent=Intent.CLARIFY)
        return Plan(
            intent=Intent.COMPARE,
            focus=request.focus.to_domain(),
            breakdown=request.breakdown,
        )


SYNTHETIC_OVERVIEWS = {
    HOLIDAY_DROP: OverviewResult(
        windows=HOLIDAY_DROP,
        focus=OverviewTotals(
            purchase_events=260,
            recorded_revenue_usd=Decimal("15380.50"),
            missing_revenue_rows=0,
            duplicate_transaction_rows=2,
            sessions=22_100,
            invalid_key_starts=0,
        ),
        baseline=OverviewTotals(
            purchase_events=700,
            recorded_revenue_usd=Decimal("48120.00"),
            missing_revenue_rows=0,
            duplicate_transaction_rows=5,
            sessions=33_500,
            invalid_key_starts=0,
        ),
        template_version=FIXTURE_TEMPLATE_VERSION,
    ),
}


class FixtureWarehouse:
    """Serves synthetic overviews for the shipped example windows only."""

    def get_overview(self, windows: ComparisonWindows, budget: QueryBudget) -> OverviewResult:
        budget.reserve_job()
        try:
            return SYNTHETIC_OVERVIEWS[windows]
        except KeyError:
            raise DataUnavailableError(
                "Fixture mode only has data for the example period "
                f"{HOLIDAY_DROP.focus.start} to {HOLIDAY_DROP.focus.end}."
            ) from None
