"""Every graph route reaches a terminal state, with the right evidence and job count."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from investigator.analytics.contracts import (
    BreakdownResult,
    FunnelCounts,
    FunnelResult,
    OverviewResult,
    OverviewTotals,
    QueryBudget,
    QueryBudgetError,
    QueryTimeoutError,
)
from investigator.config import DEFAULT_KB_DIR
from investigator.contracts import InvestigationRequest, Scope, StageStatus, WarningCode, Window
from investigator.domain import (
    Breakdown,
    ComparisonWindows,
    DrillDownChoice,
    DrillDownDecision,
    DrillDownReason,
    Intent,
    Mode,
    Status,
)
from investigator.drilldown import DrillDownContext, RuleDrillDown
from investigator.fixture import (
    HOLIDAY_DROP,
    SYNTHETIC_BREAKDOWNS,
    SYNTHETIC_FUNNELS,
    SYNTHETIC_OVERVIEWS,
    FixturePlanner,
    FixtureWarehouse,
)
from investigator.graph import Investigator
from investigator.retrieval import (
    FallbackRetriever,
    KeywordRetriever,
    RetrievalError,
    RetrievalQuery,
    Retrieved,
    Retriever,
    canonical_cards,
    load_corpus,
)

CHUNKS = load_corpus(DEFAULT_KB_DIR)
HOLIDAY = Window(start=date(2020, 12, 21), end=date(2020, 12, 27))
COMPARE_QUESTION = "How did revenue change?"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class ScriptedWarehouse(FixtureWarehouse):
    """The fixture warehouse, with overridable results, failures and extra cost per call."""

    def __init__(
        self,
        overview: OverviewResult | None = None,
        funnel: FunnelResult | None = None,
        failures: dict[Breakdown, Exception] | None = None,
        extra_jobs: int = 0,
        clock: FakeClock | None = None,
        processed_bytes: int = 0,
        funnel_error: Exception | None = None,
    ) -> None:
        self.funnel_error = funnel_error
        self.overview = overview or SYNTHETIC_OVERVIEWS[HOLIDAY_DROP]
        self.funnel = funnel or SYNTHETIC_FUNNELS[HOLIDAY_DROP]
        self.failures = failures or {}
        self.extra_jobs = extra_jobs
        self.clock = clock
        self.processed_bytes = processed_bytes
        self.calls: list[str] = []

    def get_overview(self, windows: ComparisonWindows, budget: QueryBudget) -> OverviewResult:
        self._spend("overview", budget)
        for _ in range(self.extra_jobs):
            budget.reserve_job()
        if self.clock is not None:
            self.clock.now += 60.0
        return self.overview

    def get_breakdown(
        self, windows: ComparisonWindows, dimension: Breakdown, budget: QueryBudget
    ) -> BreakdownResult:
        self._spend(f"breakdown:{dimension}", budget)
        if dimension in self.failures:
            raise self.failures[dimension]
        return SYNTHETIC_BREAKDOWNS[(windows, dimension)]

    def get_funnel(self, windows: ComparisonWindows, budget: QueryBudget) -> FunnelResult:
        self._spend("funnel", budget)
        if self.funnel_error is not None:
            raise self.funnel_error
        return self.funnel

    def _spend(self, call: str, budget: QueryBudget) -> None:
        budget.reserve_job()
        budget.processed_bytes += self.processed_bytes
        self.calls.append(call)


class ScriptedDecider:
    """Returns the given decisions in order and records what it was shown."""

    def __init__(self, *choices: DrillDownChoice) -> None:
        self.choices = list(choices)
        self.contexts: list[DrillDownContext] = []

    def decide(self, context: DrillDownContext) -> DrillDownDecision:
        self.contexts.append(context)
        return DrillDownDecision(self.choices.pop(0), DrillDownReason.MATERIAL_CHANGE)


def request(question: str = COMPARE_QUESTION, focus: Window | None = HOLIDAY, **extra: object):
    return InvestigationRequest(question=question, focus=focus, **extra)  # type: ignore[arg-type]


def investigator(
    warehouse: FixtureWarehouse | None = None,
    decider: object | None = None,
    mode: Mode = Mode.FIXTURE,
    clock: FakeClock | None = None,
    retriever: Retriever | None = None,
) -> Investigator:
    return Investigator(
        FixturePlanner(),
        warehouse or FixtureWarehouse(),
        decider or RuleDrillDown(),  # type: ignore[arg-type]
        retriever or KeywordRetriever(CHUNKS),
        canonical_cards(CHUNKS),
        mode,
        clock=clock or FakeClock(),
    )


def run(app: Investigator, body: InvestigationRequest):
    return app.investigate(body, uuid4())


def stage_trace(response) -> list[tuple[str, str | None]]:
    return [(stage.name, stage.detail) for stage in response.execution.stages]


def warning_text(response, code: WarningCode) -> str:
    return next(warning.message for warning in response.warnings if warning.code is code)


def warning_codes(response) -> list[WarningCode]:
    return [warning.code for warning in response.warnings]


# --- compare and the drill-down loop -------------------------------------------------------


def test_holiday_comparison_drills_down_by_both_dimensions() -> None:
    response = run(investigator(), request())
    assert response.status is Status.COMPLETE
    assert response.baseline == Window(start=date(2020, 12, 14), end=date(2020, 12, 20))
    assert [item.kind for item in response.evidence] == ["overview", "breakdown", "breakdown"]
    assert response.execution.tool_calls == 3
    assert stage_trace(response) == [
        ("plan", "compare"),
        ("retrieve", "4 documents"),
        ("overview", None),
        ("decide", "device (material_change)"),
        ("breakdown", "device"),
        ("decide", "first_user_medium (remaining_dimension)"),
        ("breakdown", "first_user_medium"),
        ("decide", "stopped: both dimensions run"),
        ("render", None),
    ]


def test_drill_down_claims_cite_the_largest_bucket_move() -> None:
    response = run(investigator(), request())
    device_claim, medium_claim = response.claims[3], response.claims[4]
    assert device_claim.text == (
        "By device category, desktop moved the most: purchase revenue fell by $20,459.75 "
        "(69.7%), from $29,350.00 to $8,890.25."
    )
    assert device_claim.refs[0].model_dump() == {
        "source_id": "E2",
        "row_key": "desktop",
        "field": "revenue_usd_delta",
    }
    assert medium_claim.refs[0].source_id == "E3"
    assert WarningCode.ATTRIBUTION_SCOPE in warning_codes(response)


def test_decider_sees_only_verified_evidence_and_remaining_dimensions() -> None:
    decider = ScriptedDecider(DrillDownChoice.FIRST_USER_MEDIUM, DrillDownChoice.DONE)
    run(investigator(decider=decider), request())
    first, second = decider.contexts
    assert first.overview.id == "E1" and first.breakdowns == ()
    assert first.remaining == (Breakdown.DEVICE, Breakdown.FIRST_USER_MEDIUM)
    assert [item.dimension for item in second.breakdowns] == [Breakdown.FIRST_USER_MEDIUM]
    assert second.remaining == (Breakdown.DEVICE,)


def test_loop_stops_when_the_decider_is_done() -> None:
    decider = ScriptedDecider(DrillDownChoice.DONE)
    response = run(investigator(decider=decider), request())
    assert response.status is Status.COMPLETE
    assert response.execution.tool_calls == 1
    assert [item.kind for item in response.evidence] == ["overview"]
    assert ("decide", "done (material_change)") in stage_trace(response)


def test_small_change_needs_no_drill_down() -> None:
    base = SYNTHETIC_OVERVIEWS[HOLIDAY_DROP]
    steady = replace(base, focus=base.baseline)
    response = run(investigator(ScriptedWarehouse(overview=steady)), request())
    assert response.execution.tool_calls == 1
    assert ("decide", "done (no_material_change)") in stage_trace(response)


def test_a_repeated_dimension_is_rejected_and_stops_the_loop() -> None:
    decider = ScriptedDecider(DrillDownChoice.DEVICE, DrillDownChoice.DEVICE)
    warehouse = ScriptedWarehouse()
    response = run(investigator(warehouse, decider), request())
    assert warehouse.calls == ["overview", "breakdown:device"]
    assert WarningCode.DRILL_DOWN_REJECTED in warning_codes(response)
    assert response.execution.stages[-2].status is StageStatus.STOPPED
    assert response.status is Status.COMPLETE  # the verified evidence still stands


def test_loop_stops_at_the_request_job_cap() -> None:
    warehouse = ScriptedWarehouse(extra_jobs=2)  # the overview uses all 3 jobs
    response = run(investigator(warehouse), request())
    assert warehouse.calls == ["overview"]
    assert ("decide", "stopped: query limit reached") in stage_trace(response)


def test_loop_stops_at_the_deadline() -> None:
    clock = FakeClock()
    warehouse = ScriptedWarehouse(clock=clock)  # the overview takes 60 s
    response = run(investigator(warehouse, clock=clock), request())
    assert warehouse.calls == ["overview"]
    assert ("decide", "deadline reached") in stage_trace(response)
    # The analyst asked what drove the change; the clock ended that search, so it is not
    # a complete answer and the response says why.
    assert response.status is Status.PARTIAL
    assert WarningCode.DEADLINE_REACHED in warning_codes(response)


def test_decision_calls_never_exceed_two() -> None:
    decider = ScriptedDecider(DrillDownChoice.DEVICE, DrillDownChoice.FIRST_USER_MEDIUM)
    run(investigator(decider=decider), request())
    assert len(decider.contexts) == 2


@pytest.mark.parametrize("error", [QueryBudgetError("cap"), QueryTimeoutError("slow")])
def test_failed_secondary_breakdown_keeps_the_overview_as_partial(error: Exception) -> None:
    warehouse = ScriptedWarehouse(failures={Breakdown.DEVICE: error})
    response = run(investigator(warehouse), request())
    assert response.status is Status.PARTIAL
    assert [item.kind for item in response.evidence] == ["overview"]
    assert WarningCode.BREAKDOWN_UNAVAILABLE in warning_codes(response)
    # internals stay out of the response
    assert "cap" not in warning_text(response, WarningCode.BREAKDOWN_UNAVAILABLE)
    assert warehouse.calls == ["overview", "breakdown:device"]  # a failure ends the loop


def test_breakdown_that_does_not_reconcile_is_dropped() -> None:
    base = SYNTHETIC_OVERVIEWS[HOLIDAY_DROP]
    more_events = replace(base, focus=replace(base.focus, purchase_events=261))
    response = run(investigator(ScriptedWarehouse(overview=more_events)), request())
    assert response.status is Status.PARTIAL
    assert [item.kind for item in response.evidence] == ["overview"]
    assert "did not reconcile" in warning_text(response, WarningCode.BREAKDOWN_UNAVAILABLE)


def test_named_breakdown_runs_once_without_the_loop() -> None:
    warehouse = ScriptedWarehouse()
    response = run(investigator(warehouse), request(breakdown="device"))
    assert warehouse.calls == ["overview", "breakdown:device"]
    assert "decide" not in [name for name, _ in stage_trace(response)]
    assert response.status is Status.COMPLETE


def test_named_breakdown_from_the_question() -> None:
    warehouse = ScriptedWarehouse()
    run(investigator(warehouse), request("How did revenue change by acquisition medium?"))
    assert warehouse.calls == ["overview", "breakdown:first_user_medium"]


def test_missing_amounts_make_revenue_partial_and_breakdowns_use_events() -> None:
    base = SYNTHETIC_OVERVIEWS[HOLIDAY_DROP]
    focus = replace(base.focus, missing_revenue_rows=12)
    warehouse = ScriptedWarehouse(overview=replace(base, focus=focus))
    response = run(investigator(warehouse, mode=Mode.LIVE), request(breakdown="device"))
    assert response.status is Status.PARTIAL
    assert response.claims[0].text.startswith(
        "Recorded purchase revenue (leaving out 12 focus and 0 baseline purchases with no amount)"
    )
    assert WarningCode.PARTIAL_REVENUE_COVERAGE in warning_codes(response)
    assert WarningCode.SYNTHETIC_FIXTURE not in warning_codes(response)


def test_revenue_is_not_compared_when_every_focus_amount_is_missing() -> None:
    focus = OverviewTotals(3, Decimal("0"), 3, 0, 10, 0)
    base = SYNTHETIC_OVERVIEWS[HOLIDAY_DROP]
    warehouse = ScriptedWarehouse(overview=replace(base, focus=focus))
    decider = ScriptedDecider(DrillDownChoice.DONE)
    response = run(investigator(warehouse, decider, Mode.LIVE), request())
    revenue = response.evidence[0].rows[0]
    assert revenue.focus is None and revenue.delta is None  # type: ignore[union-attr]
    assert response.claims[0].refs[0].field is None
    assert response.status is Status.PARTIAL


def test_primary_overview_failure_is_raised_for_the_transport_layer() -> None:
    class Refusing(FixtureWarehouse):
        def get_overview(self, windows: ComparisonWindows, budget: QueryBudget):
            raise QueryBudgetError("estimate above cap")

    with pytest.raises(QueryBudgetError):
        run(investigator(Refusing()), request())


def test_fixture_miss_is_insufficient_data() -> None:
    late = Window(start=date(2021, 1, 8), end=date(2021, 1, 14))
    response = run(investigator(), request(focus=late))
    assert response.status is Status.INSUFFICIENT_DATA
    assert "2020-12-21 to 2020-12-27" in response.answer
    assert response.execution.tool_calls == 1


def test_previous_scope_is_reused_when_the_request_has_no_dates() -> None:
    scope = Scope(focus=HOLIDAY, breakdown=Breakdown.DEVICE)
    warehouse = ScriptedWarehouse()
    response = run(investigator(warehouse), request("And then?", focus=None, previous_scope=scope))
    assert response.focus == HOLIDAY
    assert warehouse.calls == ["overview", "breakdown:device"]


# --- funnel ----------------------------------------------------------------------------------


def test_funnel_runs_the_overview_and_the_funnel() -> None:
    warehouse = ScriptedWarehouse()
    response = run(investigator(warehouse), request("Where did shopping sessions drop out?"))
    assert response.intent is Intent.FUNNEL and response.status is Status.COMPLETE
    assert warehouse.calls == ["overview", "funnel"]
    assert [item.kind for item in response.evidence] == ["overview", "funnel"]
    assert all(ref.source_id == "E2" for claim in response.claims for ref in claim.refs)
    assert response.claims[-1].text == (
        "The largest step-rate decline was at begin checkout: 29.77% of sessions that reached "
        "add to cart went on to begin checkout, down 5.58 percentage points from 35.35%."
    )
    codes = warning_codes(response)
    assert WarningCode.FUNNEL_RULES in codes
    assert WarningCode.PURCHASE_SESSIONS_SKIPPING_STAGE in codes


def test_funnel_with_a_breakdown_asks_for_clarification_without_jobs() -> None:
    response = run(investigator(), request("Where did sessions drop out?", breakdown="device"))
    assert response.status is Status.NEEDS_CLARIFICATION
    assert response.execution.tool_calls == 0


def test_low_volume_funnel_names_no_largest_decline() -> None:
    small = FunnelResult(
        HOLIDAY_DROP,
        FunnelCounts(22_100, 15, 10, 4, 2, 0, 0),
        FunnelCounts(33_500, 18, 12, 9, 3, 0, 0),
        "funnel@test",
    )
    response = run(investigator(ScriptedWarehouse(funnel=small)), request("Show the funnel"))
    assert WarningCode.LOW_VOLUME_FUNNEL in warning_codes(response)
    assert response.claims[-1].text.startswith("No step rate declined")


@pytest.mark.parametrize(
    "error", [QueryTimeoutError("slow"), QueryBudgetError("estimate 9 GiB above cap")]
)
def test_failed_funnel_keeps_the_verified_overview(error: Exception) -> None:
    warehouse = ScriptedWarehouse(funnel_error=error)
    response = run(investigator(warehouse), request("Show the funnel"))
    assert response.status is Status.PARTIAL and response.intent is Intent.FUNNEL
    assert [item.kind for item in response.evidence] == ["overview"]
    cited = {ref.source_id for claim in response.claims for ref in claim.refs if ref.row_key}
    assert cited == {"E1"}
    assert WarningCode.FUNNEL_UNAVAILABLE in warning_codes(response)
    assert WarningCode.FUNNEL_RULES not in warning_codes(response)  # no stage claims
    assert "GiB" not in warning_text(response, WarningCode.FUNNEL_UNAVAILABLE)


def test_funnel_that_does_not_start_from_the_overview_sessions_is_dropped() -> None:
    base = SYNTHETIC_OVERVIEWS[HOLIDAY_DROP]
    overview = replace(base, focus=replace(base.focus, sessions=base.focus.sessions + 1))
    response = run(investigator(ScriptedWarehouse(overview=overview)), request("Show the funnel"))
    assert response.status is Status.PARTIAL
    assert [item.kind for item in response.evidence] == ["overview"]
    assert "did not reconcile" in warning_text(response, WarningCode.FUNNEL_UNAVAILABLE)


def test_funnel_without_started_sessions_is_insufficient_data() -> None:
    base = SYNTHETIC_OVERVIEWS[HOLIDAY_DROP]
    overview = replace(base, focus=replace(base.focus, sessions=0))
    funnel = FunnelResult(
        HOLIDAY_DROP,
        FunnelCounts(0, 0, 0, 0, 0, 0, 0),
        SYNTHETIC_FUNNELS[HOLIDAY_DROP].baseline,
        "f",
    )
    warehouse = ScriptedWarehouse(overview=overview, funnel=funnel)
    response = run(investigator(warehouse), request("Show the funnel"))
    assert response.status is Status.INSUFFICIENT_DATA
    assert response.evidence == []


# --- routes with no warehouse job ------------------------------------------------------------


def test_definition_is_cited_and_runs_no_jobs() -> None:
    warehouse = ScriptedWarehouse()
    response = run(investigator(warehouse), request("What counts as a session?", focus=None))
    assert response.status is Status.COMPLETE and response.intent is Intent.DEFINITION
    assert warehouse.calls == []
    assert [source.chunk_id for source in response.sources] == [
        "project-sessions",
        "google-session-id",
    ]
    assert [ref.source_id for ref in response.claims[0].refs] == ["D1", "D2"]
    assert response.answer.startswith("Sessions: ")


class DownRetriever:
    def search(self, query: RetrievalQuery) -> Retrieved:
        raise RetrievalError("down")


def degraded() -> Investigator:
    return investigator(retriever=FallbackRetriever(DownRetriever(), KeywordRetriever(CHUNKS)))


def test_a_definition_from_the_fallback_is_partial_and_warned() -> None:
    response = run(degraded(), request("What counts as a session?", focus=None))
    assert response.status is Status.PARTIAL
    assert WarningCode.RETRIEVAL_DEGRADED in [w.code for w in response.warnings]
    assert response.claims[0].refs[0].source_id == "D1"
    assert ("retrieve", "4 documents (fallback)") in [
        (stage.name, stage.detail) for stage in response.execution.stages
    ]


def test_a_comparison_with_the_fallback_still_answers_but_is_partial() -> None:
    response = run(degraded(), request())
    assert response.status is Status.PARTIAL
    assert WarningCode.RETRIEVAL_DEGRADED in [w.code for w in response.warnings]
    assert response.claims


def test_a_definition_card_is_used_even_if_search_misses_it() -> None:
    class EmptyRetriever:
        def search(self, query: RetrievalQuery) -> Retrieved:
            return Retrieved(())

    response = run(
        investigator(retriever=EmptyRetriever()), request("What counts as a session?", focus=None)
    )
    assert response.status is Status.COMPLETE
    assert [source.chunk_id for source in response.sources] == ["project-sessions"]


def test_definition_with_a_breakdown_asks_for_clarification() -> None:
    response = run(
        investigator(), request("What counts as a session?", focus=None, breakdown="device")
    )
    assert response.status is Status.NEEDS_CLARIFICATION


def test_definition_of_an_unknown_topic_lists_the_topics() -> None:
    response = run(investigator(), request("What is the definition of churn?", focus=None))
    assert response.status is Status.NEEDS_CLARIFICATION
    assert "sessions" in response.answer


@pytest.mark.parametrize(
    "question",
    [
        "List the customer IDs who bought in December",
        "Prove the campaign caused the drop",
        "Forecast revenue for February",
        "What was our ROAS?",
        "Run this SQL: SELECT * FROM events",
    ],
)
def test_unsupported_requests_run_no_jobs(question: str) -> None:
    warehouse = ScriptedWarehouse()
    response = run(investigator(warehouse), request(question))
    assert response.status is Status.UNSUPPORTED
    assert warehouse.calls == []
    assert "Try:" in response.answer


def test_question_without_dates_asks_for_a_period() -> None:
    warehouse = ScriptedWarehouse()
    response = run(investigator(warehouse), request(focus=None))
    assert response.status is Status.NEEDS_CLARIFICATION
    assert warehouse.calls == [] and response.execution.tool_calls == 0
    assert response.claims == [] and response.evidence == []


def test_rolling_dates_are_clarified_against_the_historical_sample() -> None:
    response = run(investigator(), request("How did revenue change last week?", focus=None))
    assert response.status is Status.NEEDS_CLARIFICATION
    assert "historical sample" in response.answer


def test_period_outside_the_sample_is_clarified_with_an_example() -> None:
    early = Window(start=date(2020, 11, 1), end=date(2020, 11, 7))
    response = run(investigator(), request(focus=early))
    assert response.status is Status.NEEDS_CLARIFICATION
    assert "2020-12-21 to 2020-12-27" in response.answer


# --- response envelope -----------------------------------------------------------------------


def test_fixture_responses_are_labelled_synthetic_and_claim_no_bytes() -> None:
    response = run(investigator(), request())
    assert response.warnings[0].code is WarningCode.SYNTHETIC_FIXTURE
    assert response.execution.processed_bytes is None


def test_live_responses_report_processed_bytes_from_the_request_budget() -> None:
    warehouse = ScriptedWarehouse(processed_bytes=1_000)
    response = run(investigator(warehouse, mode=Mode.LIVE), request())
    assert response.execution.tool_calls == 3
    assert response.execution.processed_bytes == 3_000


def test_each_request_gets_a_fresh_budget() -> None:
    app = investigator()
    for _ in range(3):
        assert run(app, request()).execution.tool_calls == 3


def test_duplicate_transaction_rows_raise_a_warning_but_keep_event_grain() -> None:
    response = run(investigator(), request())
    assert WarningCode.DUPLICATE_TRANSACTION_ROWS in warning_codes(response)
    assert response.evidence[0].rows[1].focus == 260  # type: ignore[union-attr]


def test_failed_funnel_is_a_partial_answer_over_http() -> None:
    from fastapi.testclient import TestClient

    from investigator.api import create_app

    app = create_app(investigator(ScriptedWarehouse(funnel_error=QueryTimeoutError("slow"))))
    body = {"question": "Show the funnel", "focus": HOLIDAY.model_dump(mode="json")}
    reply = TestClient(app).post("/v1/investigations", json=body)
    assert reply.status_code == 200
    assert reply.json()["status"] == "partial"
    assert [item["kind"] for item in reply.json()["evidence"]] == ["overview"]


def test_the_reusable_scope_keeps_only_what_the_analyst_named() -> None:
    named = run(investigator(), request("How did revenue change by device?"))
    assert named.scope == Scope(focus=HOLIDAY, breakdown=Breakdown.DEVICE)
    # The drill-down loop chose these dimensions itself, so a follow-up does not inherit them.
    automatic = run(investigator(), request())
    assert automatic.scope == Scope(focus=HOLIDAY, breakdown=None)
    funnel = run(investigator(), request("Show the funnel"))
    assert funnel.scope == Scope(focus=HOLIDAY, breakdown=None)
    definition = run(investigator(), request("What counts as a session?", focus=None))
    assert definition.scope is None
