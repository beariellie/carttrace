from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import uuid4

from investigator.analytics.contracts import OverviewResult, OverviewTotals, QueryBudget
from investigator.contracts import InvestigationRequest, WarningCode, Window
from investigator.domain import ComparisonWindows, Mode, Status
from investigator.fixture import HOLIDAY_DROP, SYNTHETIC_OVERVIEWS, FixturePlanner, FixtureWarehouse
from investigator.graph import Investigator


class CountingWarehouse:
    """Returns one canned overview, counts calls and books the bytes a live job would."""

    def __init__(self, result: OverviewResult, processed_bytes: int = 0) -> None:
        self.result = result
        self.processed_bytes = processed_bytes
        self.calls = 0

    def get_overview(self, windows: ComparisonWindows, budget: QueryBudget) -> OverviewResult:
        budget.reserve_job()
        budget.processed_bytes += self.processed_bytes
        self.calls += 1
        return self.result


def request(start: str | None = "2020-12-21", end: str = "2020-12-27", **extra: object):
    focus = (
        None
        if start is None
        else Window(start=date.fromisoformat(start), end=date.fromisoformat(end))
    )
    return InvestigationRequest(question="How did revenue change?", focus=focus, **extra)  # type: ignore[arg-type]


def run(investigator: Investigator, body: InvestigationRequest):
    return investigator.investigate(body, uuid4())


def fixture_investigator() -> Investigator:
    return Investigator(FixturePlanner(), FixtureWarehouse(), Mode.FIXTURE)


def holiday_with(focus: OverviewTotals) -> CountingWarehouse:
    base = SYNTHETIC_OVERVIEWS[HOLIDAY_DROP]
    return CountingWarehouse(replace(base, focus=focus))


def test_holiday_preset_is_complete_with_cited_claims() -> None:
    response = run(fixture_investigator(), request())
    assert response.status is Status.COMPLETE
    assert response.baseline == Window(start=date(2020, 12, 14), end=date(2020, 12, 20))
    assert [claim.refs[0].row_key for claim in response.claims] == [
        "purchase_revenue_usd",
        "purchase_events",
        "sessions",
    ]
    assert response.claims[0].text == (
        "Purchase revenue fell by $32,739.50 (68.0%), from $48,120.00 to $15,380.50."
    )
    assert response.execution.tool_calls == 1


def test_fixture_responses_are_labelled_synthetic() -> None:
    response = run(fixture_investigator(), request())
    assert response.warnings[0].code is WarningCode.SYNTHETIC_FIXTURE


def test_duplicate_transaction_rows_raise_a_warning_but_keep_event_grain() -> None:
    response = run(fixture_investigator(), request())
    codes = [warning.code for warning in response.warnings]
    assert WarningCode.DUPLICATE_TRANSACTION_ROWS in codes
    assert response.evidence[0].rows[1].focus == 260  # every purchase row still counted


def test_missing_amounts_make_revenue_partial() -> None:
    focus = OverviewTotals(
        purchase_events=260,
        recorded_revenue_usd=Decimal("15000.00"),
        missing_revenue_rows=12,
        duplicate_transaction_rows=0,
        sessions=22_100,
        invalid_key_starts=0,
    )
    response = run(Investigator(FixturePlanner(), holiday_with(focus), Mode.LIVE), request())
    assert response.status is Status.PARTIAL
    assert WarningCode.PARTIAL_REVENUE_COVERAGE in [warning.code for warning in response.warnings]
    assert "recorded amounts only" in response.claims[0].text
    assert response.warnings[0].code is not WarningCode.SYNTHETIC_FIXTURE


def test_revenue_is_not_compared_when_every_focus_amount_is_missing() -> None:
    focus = OverviewTotals(
        purchase_events=3,
        recorded_revenue_usd=Decimal("0"),
        missing_revenue_rows=3,
        duplicate_transaction_rows=0,
        sessions=10,
        invalid_key_starts=0,
    )
    response = run(Investigator(FixturePlanner(), holiday_with(focus), Mode.LIVE), request())
    revenue = response.evidence[0].rows[0]
    assert revenue.focus is None and revenue.delta is None and revenue.relative_change_pct is None
    assert response.claims[0].refs[0].field is None
    assert response.status is Status.PARTIAL


def test_question_without_dates_asks_for_a_period_and_runs_no_tools() -> None:
    warehouse = CountingWarehouse(SYNTHETIC_OVERVIEWS[HOLIDAY_DROP])
    response = run(Investigator(FixturePlanner(), warehouse, Mode.FIXTURE), request(start=None))
    assert response.status is Status.NEEDS_CLARIFICATION
    assert warehouse.calls == 0
    assert response.execution.tool_calls == 0
    assert response.claims == [] and response.evidence == []


def test_period_outside_the_sample_is_clarified_with_an_example() -> None:
    warehouse = CountingWarehouse(SYNTHETIC_OVERVIEWS[HOLIDAY_DROP])
    response = run(
        Investigator(FixturePlanner(), warehouse, Mode.FIXTURE), request("2020-11-01", "2020-11-07")
    )
    assert response.status is Status.NEEDS_CLARIFICATION
    assert "2020-12-21 to 2020-12-27" in response.answer
    assert warehouse.calls == 0


def test_fixture_miss_is_insufficient_data() -> None:
    response = run(fixture_investigator(), request("2021-01-08", "2021-01-14"))
    assert response.status is Status.INSUFFICIENT_DATA
    assert response.execution.tool_calls == 1
    assert response.evidence == [] and response.sources == []


def test_requested_breakdown_is_reported_as_unavailable() -> None:
    response = run(fixture_investigator(), request(breakdown="device"))
    assert response.status is Status.PARTIAL
    assert response.warnings[-1].code is WarningCode.BREAKDOWN_UNAVAILABLE


def test_every_stage_is_reported() -> None:
    response = run(fixture_investigator(), request())
    assert [stage.name for stage in response.execution.stages] == ["plan", "execute", "render"]


def test_live_responses_report_jobs_and_processed_bytes_from_the_request_budget() -> None:
    warehouse = CountingWarehouse(SYNTHETIC_OVERVIEWS[HOLIDAY_DROP], processed_bytes=1_234)
    response = run(Investigator(FixturePlanner(), warehouse, Mode.LIVE), request())
    assert response.execution.tool_calls == 1
    assert response.execution.processed_bytes == 1_234


def test_fixture_responses_do_not_claim_measured_bytes() -> None:
    response = run(fixture_investigator(), request())
    assert response.execution.processed_bytes is None


def test_each_request_gets_a_fresh_budget() -> None:
    investigator = fixture_investigator()
    for _ in range(4):  # more requests than one budget's job cap
        assert run(investigator, request()).execution.tool_calls == 1
