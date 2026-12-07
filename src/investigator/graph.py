"""LangGraph orchestration of one investigation (spec §5).

The graph only routes. Planning, analytics, evidence and rendering live in their own modules
and are reached through ports, so fixture and live adapters share this exact code path.
"""

import operator
import time
from collections.abc import Callable
from typing import Annotated, Protocol, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph

from investigator.analytics.contracts import (
    DataUnavailableError,
    OverviewResult,
    QueryBudget,
    Warehouse,
)
from investigator.contracts import (
    Claim,
    Execution,
    InvestigationRequest,
    InvestigationResponse,
    OverviewEvidence,
    ResponseWarning,
    Stage,
    StageStatus,
    WarningCode,
    Window,
)
from investigator.domain import (
    EXAMPLE_FOCUS,
    ComparisonWindows,
    Intent,
    Mode,
    Plan,
    Status,
    WindowError,
)
from investigator.evidence import (
    GA4_SAMPLE,
    describe_windows,
    overview_claims,
    overview_evidence,
    overview_warnings,
    verify_citations,
)

RECURSION_LIMIT = 12
# Spec §8: external operations must finish by second 57 of the 60-second request deadline.
WAREHOUSE_DEADLINE_S = 57.0
EXAMPLE_HINT = f"For example: {EXAMPLE_FOCUS.start} to {EXAMPLE_FOCUS.end}."
CLARIFY_MESSAGE = (
    f"Which period should I investigate? Pick a focus period of 1–31 days. {EXAMPLE_HINT}"
)
SYNTHETIC_WARNING = ResponseWarning(
    code=WarningCode.SYNTHETIC_FIXTURE,
    message="Synthetic demo: these figures are made up to show the flow, not real results.",
)
BREAKDOWN_WARNING = ResponseWarning(
    code=WarningCode.BREAKDOWN_UNAVAILABLE,
    message="Breakdowns are not available yet, so only the overview was run.",
)


class Planner(Protocol):
    def plan(self, request: InvestigationRequest) -> Plan: ...


class InvestigationState(TypedDict, total=False):
    request: InvestigationRequest
    budget: QueryBudget
    plan: Plan
    windows: ComparisonWindows
    overview: OverviewResult
    status: Status
    answer: str
    claims: list[Claim]
    evidence: list[OverviewEvidence]
    warnings: Annotated[list[ResponseWarning], operator.add]
    stages: Annotated[list[Stage], operator.add]


def _stop(stage: str, status: Status, answer: str) -> InvestigationState:
    return {
        "status": status,
        "answer": answer,
        "stages": [Stage(name=stage, status=StageStatus.STOPPED)],
    }


def _ok(stage: str) -> list[Stage]:
    return [Stage(name=stage, status=StageStatus.OK)]


def _end_if_stopped(next_node: str) -> Callable[[InvestigationState], str]:
    def route(state: InvestigationState) -> str:
        return END if "status" in state else next_node

    return route


class Investigator:
    """Runs the investigation graph and shapes its final state into the HTTP response."""

    def __init__(
        self,
        planner: Planner,
        warehouse: Warehouse,
        mode: Mode,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._planner = planner
        self._warehouse = warehouse
        self._mode = mode
        self._clock = clock
        self._graph = self._build()

    def investigate(self, request: InvestigationRequest, request_id: UUID) -> InvestigationResponse:
        budget = QueryBudget.starting_now(WAREHOUSE_DEADLINE_S, self._clock)
        initial: InvestigationState = {
            "request": request,
            "budget": budget,
            "warnings": [],
            "stages": [],
        }
        state = self._graph.invoke(initial, config={"recursion_limit": RECURSION_LIMIT})
        return self._response(state, request_id)

    def _build(self):
        builder = StateGraph(InvestigationState)
        builder.add_node("plan", self._plan)
        builder.add_node("execute", self._execute)
        builder.add_node("render", self._render)
        builder.add_edge(START, "plan")
        builder.add_conditional_edges("plan", _end_if_stopped("execute"), ["execute", END])
        builder.add_conditional_edges("execute", _end_if_stopped("render"), ["render", END])
        builder.add_edge("render", END)
        return builder.compile()

    def _plan(self, state: InvestigationState) -> InvestigationState:
        plan = self._planner.plan(state["request"])
        if plan.intent not in (Intent.COMPARE, Intent.CLARIFY):
            raise NotImplementedError(f"the {plan.intent} route is not built yet")
        if plan.intent is Intent.CLARIFY or plan.focus is None:
            return {"plan": plan, **_stop("plan", Status.NEEDS_CLARIFICATION, CLARIFY_MESSAGE)}
        try:
            windows = ComparisonWindows.for_focus(plan.focus)
        except WindowError as error:
            answer = f"{error} {EXAMPLE_HINT}"
            return {"plan": plan, **_stop("plan", Status.NEEDS_CLARIFICATION, answer)}
        return {"plan": plan, "windows": windows, "stages": _ok("plan")}

    def _execute(self, state: InvestigationState) -> InvestigationState:
        try:
            overview = self._warehouse.get_overview(state["windows"], state["budget"])
        except DataUnavailableError as error:
            return _stop("execute", Status.INSUFFICIENT_DATA, str(error))
        return {"overview": overview, "stages": _ok("execute")}

    def _render(self, state: InvestigationState) -> InvestigationState:
        overview = state["overview"]
        evidence = overview_evidence(overview, evidence_id="E1")
        revenue_complete = overview.focus.revenue_complete and overview.baseline.revenue_complete
        claims = overview_claims(evidence, revenue_complete)
        verify_citations(claims, [evidence])
        warnings = overview_warnings(overview)
        status = Status.COMPLETE if revenue_complete else Status.PARTIAL
        if state["plan"].breakdown is not None:
            warnings.append(BREAKDOWN_WARNING)
            status = Status.PARTIAL
        answer = " ".join([describe_windows(overview.windows), *(claim.text for claim in claims)])
        return {
            "status": status,
            "answer": answer,
            "claims": claims,
            "evidence": [evidence],
            "warnings": warnings,
            "stages": _ok("render"),
        }

    def _response(self, state: InvestigationState, request_id: UUID) -> InvestigationResponse:
        windows = state.get("windows")
        plan = state.get("plan")
        evidence = state.get("evidence", [])
        budget = state["budget"]
        live = self._mode is Mode.LIVE
        synthetic = [] if live else [SYNTHETIC_WARNING]
        return InvestigationResponse(
            request_id=request_id,
            mode=self._mode,
            status=state["status"],
            intent=plan.intent if plan else None,
            focus=Window.of(windows.focus) if windows else None,
            baseline=Window.of(windows.baseline) if windows else None,
            answer=state["answer"],
            claims=state.get("claims", []),
            evidence=evidence,
            sources=[GA4_SAMPLE] if evidence else [],
            warnings=synthetic + state["warnings"],
            execution=Execution(
                stages=state["stages"],
                tool_calls=budget.jobs_used,
                processed_bytes=budget.processed_bytes if live else None,
            ),
        )
