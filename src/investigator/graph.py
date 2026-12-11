"""LangGraph orchestration of one investigation (spec §5).

The graph only routes. Planning, analytics, evidence and rendering live in their own modules
and are reached through ports, so fixture and live adapters share this exact code path.

Routes: clarify and unsupported stop after planning. Every other route first retrieves
curated methodology. Definition then answers from the canonical card with no warehouse job.
Funnel runs the overview and the funnel. Compare runs the overview, then the named breakdown
or a bounded drill-down loop. The loop asks a decider for the next dimension and stops when
it says done, both dimensions have run, or the request reaches its decision, job or time
limit. Every route ends at END.
"""

import logging
import operator
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Annotated, Protocol, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph

from investigator.analytics.contracts import (
    BreakdownResult,
    DataUnavailableError,
    FunnelResult,
    OverviewResult,
    QueryBudget,
    QueryBudgetError,
    QueryTimeoutError,
    Warehouse,
    WarehouseError,
)
from investigator.asked import Asked, asked_for
from investigator.catalog import (
    CLARIFY_MESSAGES,
    DIMENSION_LABELS,
    EXAMPLE_HINT,
    FIXTURE_DATA,
    GA4_SAMPLE,
    LIMIT_MESSAGES,
    SUGGESTION,
)
from investigator.contracts import (
    BreakdownEvidence,
    Claim,
    Evidence,
    Execution,
    FunnelEvidence,
    InvestigationRequest,
    InvestigationResponse,
    OverviewEvidence,
    ResponseWarning,
    Scope,
    Source,
    Stage,
    StageStatus,
    WarningCode,
    Window,
)
from investigator.domain import (
    Breakdown,
    ClarifyReason,
    ComparisonWindows,
    DefinitionTopic,
    DrillDownChoice,
    DrillDownDecision,
    Intent,
    Limit,
    MetricId,
    Mode,
    Plan,
    Status,
    WindowError,
)
from investigator.drilldown import DrillDownContext
from investigator.evidence import (
    VerificationError,
    breakdown_evidence,
    funnel_evidence,
    overview_evidence,
    verify_breakdown,
    verify_citations,
    verify_funnel,
)
from investigator.render import (
    answer_text,
    breakdown_claims,
    breakdown_unavailable,
    breakdown_warnings,
    chunk_sources,
    definition_chunks,
    definition_claims,
    drill_down_deadline,
    funnel_claims,
    funnel_unavailable,
    funnel_warnings,
    number_claims,
    overview_claims,
    overview_warnings,
    retrieval_degraded,
    sessions_by_segment_unavailable,
)
from investigator.request_context import BREAKDOWN_RESERVE_S, request_scope
from investigator.retrieval import Chunk, RetrievalQuery, Retrieved, Retriever

logger = logging.getLogger(__name__)
DEADLINE_STOP = "deadline reached"

RECURSION_LIMIT = 12
# Spec §8: external operations must finish by second 57 of the 60-second request deadline.
WAREHOUSE_DEADLINE_S = 57.0
# Spec §5: the drill-down loop makes at most 2 decision calls.
MAX_DECISION_CALLS = 2
SYNTHETIC_WARNING = ResponseWarning(
    code=WarningCode.SYNTHETIC_FIXTURE,
    message="Synthetic demo: these figures are made up to show the flow, not real results.",
)


class Planner(Protocol):
    def plan(self, request: InvestigationRequest) -> Plan: ...


class DrillDownDecider(Protocol):
    def decide(self, context: DrillDownContext) -> DrillDownDecision: ...


class InvestigationState(TypedDict, total=False):
    request: InvestigationRequest
    budget: QueryBudget
    plan: Plan
    asked: Asked
    unanswerable: bool  # the question asks for a grain no template provides
    retrieved: Retrieved
    windows: ComparisonWindows
    overview: OverviewResult
    breakdowns: Annotated[list[BreakdownResult], operator.add]
    attempted: Annotated[list[Breakdown], operator.add]
    pending: Breakdown | None
    decisions: int
    loop_done: bool
    funnel: FunnelResult
    funnel_failed: bool
    deadline_stopped: bool
    status: Status
    answer: str
    claims: list[Claim]
    evidence: list[Evidence]
    sources: list[Source]
    warnings: Annotated[list[ResponseWarning], operator.add]
    stages: Annotated[list[Stage], operator.add]


def _stop(stage: str, status: Status, answer: str) -> InvestigationState:
    return {
        "status": status,
        "answer": answer,
        "stages": [Stage(name=stage, status=StageStatus.STOPPED)],
    }


def _clarify(reason: ClarifyReason) -> InvestigationState:
    return _stop("plan", Status.NEEDS_CLARIFICATION, CLARIFY_MESSAGES[reason])


def _ok(stage: str, detail: str | None = None) -> list[Stage]:
    return [Stage(name=stage, status=StageStatus.OK, detail=detail)]


def _failure_reason(error: Exception) -> str:
    """Public wording for why a secondary result is missing. Internals stay in the logs."""
    match error:
        case QueryBudgetError():
            return "the request reached its query budget."
        case QueryTimeoutError():
            return "it did not finish before the deadline."
        case VerificationError():
            return "its totals did not reconcile with the overview."
        case DataUnavailableError():
            return "data is unavailable for this period."
        case _:
            return "the query failed."


class Investigator:
    """Runs the investigation graph and shapes its final state into the HTTP response."""

    def __init__(
        self,
        planner: Planner,
        warehouse: Warehouse,
        decider: DrillDownDecider,
        retriever: Retriever,
        cards: dict[DefinitionTopic, Chunk],
        mode: Mode,
        clock: Callable[[], float] = time.monotonic,
        backends: dict[str, str] | None = None,
    ) -> None:
        self.backends = backends or {}  # what serves each port, for /readyz
        self._planner = planner
        self._warehouse = warehouse
        self._decider = decider
        self._retriever = retriever
        self._cards = cards
        self.mode = mode
        self._clock = clock
        self._graph = self._build()

    def investigate(
        self,
        request: InvestigationRequest,
        request_id: UUID,
        byte_allowance: int | None = None,
    ) -> InvestigationResponse:
        budget = QueryBudget.starting_now(WAREHOUSE_DEADLINE_S, self._clock)
        budget.byte_allowance = byte_allowance
        initial: InvestigationState = {
            "request": request,
            "budget": budget,
            "warnings": [],
            "stages": [],
        }
        with request_scope(str(request_id), initial["budget"].remaining_s):
            started = self._clock()
            state = self._graph.invoke(initial, config={"recursion_limit": RECURSION_LIMIT})
            response = self._response(state, request_id)
            logger.info(
                "investigation finished",
                extra={
                    "status": response.status.value,
                    "intent": response.intent.value if response.intent else None,
                    "stages": [f"{stage.name}:{stage.status.value}" for stage in state["stages"]],
                    "query_slots_used": response.execution.tool_calls,
                    "processed_bytes": response.execution.processed_bytes,
                    "elapsed_s": round(self._clock() - started, 3),
                },
            )
            return response

    def _build(self):
        builder = StateGraph(InvestigationState)
        for name, node in [
            ("plan", self._plan),
            ("retrieve", self._retrieve),
            ("define", self._define),
            ("overview", self._overview),
            ("decide", self._decide),
            ("breakdown", self._breakdown),
            ("funnel", self._funnel),
            ("render", self._render),
        ]:
            builder.add_node(name, node)
        builder.add_edge(START, "plan")
        builder.add_conditional_edges("plan", _after_plan, ["retrieve", END])
        builder.add_conditional_edges("retrieve", _after_retrieve, ["define", "overview"])
        builder.add_edge("define", END)
        builder.add_conditional_edges(
            "overview", _after_overview, ["funnel", "breakdown", "decide", "render", END]
        )
        builder.add_conditional_edges("decide", _after_decide, ["breakdown", "render"])
        builder.add_conditional_edges("breakdown", _after_breakdown, ["decide", "render"])
        builder.add_conditional_edges("funnel", _after_funnel, ["render", END])
        builder.add_edge("render", END)
        return builder.compile()

    def _plan(self, state: InvestigationState) -> InvestigationState:
        request = state["request"]
        plan = self._planner.plan(request)
        asked = asked_for(request.question)
        # A named segment ("tablet sales") implies its dimension when nothing else chose one.
        if plan.intent is Intent.COMPARE and plan.breakdown is None and asked.dimension():
            plan = replace(plan, breakdown=asked.dimension())
        return {"plan": plan, "asked": asked, **_validate(plan)}

    def _retrieve(self, state: InvestigationState) -> InvestigationState:
        query = RetrievalQuery(state["request"].question, _retrieval_topics(state["plan"]))
        retrieved = self._retriever.search(query)
        detail = f"{len(retrieved.chunks)} documents" + (
            " (fallback)" if retrieved.degraded else ""
        )
        warnings = [retrieval_degraded()] if retrieved.degraded else []
        return {"retrieved": retrieved, "warnings": warnings, "stages": _ok("retrieve", detail)}

    def _define(self, state: InvestigationState) -> InvestigationState:
        topic = state["plan"].topic
        assert topic is not None  # _validate guarantees it
        card = self._cards[topic]
        retrieved = state["retrieved"]
        sources = chunk_sources(definition_chunks(topic, card, retrieved.chunks))
        claims = number_claims(definition_claims(card, sources))
        verify_citations(claims, [], sources)
        return {
            "status": Status.PARTIAL if retrieved.degraded else Status.COMPLETE,
            "answer": answer_text(None, claims),
            "claims": claims,
            "sources": sources,
            "stages": _ok("define", topic),
        }

    def _overview(self, state: InvestigationState) -> InvestigationState:
        try:
            overview = self._warehouse.get_overview(state["windows"], state["budget"])
        except DataUnavailableError as error:
            return _stop("overview", Status.INSUFFICIENT_DATA, str(error))
        if _sessions_by_segment(state):
            dimension = state["plan"].breakdown
            assert dimension is not None
            return {
                "overview": overview,
                "unanswerable": True,
                "warnings": [sessions_by_segment_unavailable(DIMENSION_LABELS[dimension])],
                "stages": _ok("overview"),
            }
        return {"overview": overview, "stages": _ok("overview")}

    def _decide(self, state: InvestigationState) -> InvestigationState:
        attempted = state.get("attempted", [])
        remaining = tuple(dimension for dimension in Breakdown if dimension not in attempted)
        decisions = state.get("decisions", 0)
        stop = _loop_limit(remaining, decisions, state["budget"])
        if stop == DEADLINE_STOP:
            # The analyst asked what drove the change and the clock ended the search: say so.
            return {
                "loop_done": True,
                "deadline_stopped": True,
                "warnings": [drill_down_deadline()],
                "stages": [Stage(name="decide", status=StageStatus.STOPPED, detail=stop)],
            }
        if stop:
            return {"loop_done": True, "stages": _ok("decide", f"stopped: {stop}")}
        gathered = _gather(state)
        context = DrillDownContext(gathered.overview, tuple(gathered.breakdowns), remaining)
        decision = self._decider.decide(context)
        detail = f"{decision.choice} ({decision.reason})" + (
            " (rule fallback)" if decision.fallback else ""
        )
        if decision.choice is DrillDownChoice.DONE:
            return {"decisions": decisions + 1, "loop_done": True, "stages": _ok("decide", detail)}
        choice = Breakdown(decision.choice.value)
        if choice not in remaining:
            return {
                "decisions": decisions + 1,
                "loop_done": True,
                "warnings": [_rejected(choice)],
                "stages": [Stage(name="decide", status=StageStatus.STOPPED, detail=detail)],
            }
        return {"decisions": decisions + 1, "pending": choice, "stages": _ok("decide", detail)}

    def _breakdown(self, state: InvestigationState) -> InvestigationState:
        dimension = state.get("pending") or state["plan"].breakdown
        assert dimension is not None  # routed here only with a dimension to run
        try:
            result = self._warehouse.get_breakdown(state["windows"], dimension, state["budget"])
            verify_breakdown(state["overview"], result)
        except (WarehouseError, VerificationError) as error:
            warning = breakdown_unavailable(DIMENSION_LABELS[dimension], _failure_reason(error))
            return {
                "attempted": [dimension],
                "pending": None,
                "loop_done": True,
                "warnings": [warning],
                "stages": [Stage(name="breakdown", status=StageStatus.STOPPED, detail=dimension)],
            }
        return {
            "breakdowns": [result],
            "attempted": [dimension],
            "pending": None,
            "stages": _ok("breakdown", dimension),
        }

    def _funnel(self, state: InvestigationState) -> InvestigationState:
        try:
            funnel = self._warehouse.get_funnel(state["windows"], state["budget"])
            verify_funnel(state["overview"], funnel)
        except DataUnavailableError as error:
            return _stop("funnel", Status.INSUFFICIENT_DATA, str(error))
        except (WarehouseError, VerificationError) as error:
            # The overview is already verified and paid for: answer with it, say what is missing.
            return {
                "funnel_failed": True,
                "warnings": [funnel_unavailable(_failure_reason(error))],
                "stages": [Stage(name="funnel", status=StageStatus.STOPPED)],
            }
        if funnel.focus.started == 0 or funnel.baseline.started == 0:
            answer = (
                "No valid sessions started in one of the periods, so the funnel can't be compared."
            )
            return _stop("funnel", Status.INSUFFICIENT_DATA, answer)
        return {"funnel": funnel, "stages": _ok("funnel")}

    def _render(self, state: InvestigationState) -> InvestigationState:
        gathered = _gather(state)
        overview = state["overview"]
        warnings = overview_warnings(overview)
        if gathered.funnel is not None:
            drafts = funnel_claims(gathered.funnel, abandonment=state["asked"].abandonment)
            warnings += funnel_warnings(gathered.funnel)
            status = Status.COMPLETE
        else:
            revenue_complete = (
                overview.focus.revenue_complete and overview.baseline.revenue_complete
            )
            drafts = overview_claims(gathered.overview, revenue_complete)
            asked = state["asked"]
            for item in gathered.breakdowns:
                bucket = asked.buckets.get(item.dimension)
                drafts += breakdown_claims(item, gathered.overview, asked.metric, bucket)
                warnings += breakdown_warnings(item)
            failed = len(state.get("attempted", [])) > len(state.get("breakdowns", []))
            failed = failed or any(
                state.get(flag, False)
                for flag in ("funnel_failed", "unanswerable", "deadline_stopped")
            )
            status = Status.COMPLETE if revenue_complete and not failed else Status.PARTIAL
        if state["retrieved"].degraded:
            status = Status.PARTIAL
        claims = number_claims(drafts)
        data = [GA4_SAMPLE] if self.mode is Mode.LIVE else [FIXTURE_DATA, GA4_SAMPLE]
        sources = [*data, *chunk_sources(state["retrieved"].chunks)]
        evidence = gathered.items()
        verify_citations(claims, evidence, sources)
        return {
            "status": status,
            "answer": answer_text(state["windows"], claims),
            "claims": claims,
            "evidence": evidence,
            "sources": sources,
            "warnings": warnings,
            "stages": _ok("render"),
        }

    def _response(self, state: InvestigationState, request_id: UUID) -> InvestigationResponse:
        windows = state.get("windows")
        plan = state.get("plan")
        budget = state["budget"]
        live = self.mode is Mode.LIVE
        synthetic = [] if live else [SYNTHETIC_WARNING]
        return InvestigationResponse(
            request_id=request_id,
            mode=self.mode,
            status=state["status"],
            intent=plan.intent if plan else None,
            focus=Window.of(windows.focus) if windows else None,
            baseline=Window.of(windows.baseline) if windows else None,
            answer=state["answer"],
            claims=state.get("claims", []),
            evidence=state.get("evidence", []),
            sources=state.get("sources", []),
            warnings=synthetic + state["warnings"],
            scope=_reusable_scope(state),
            execution=Execution(
                stages=state["stages"],
                tool_calls=budget.jobs_used,
                processed_bytes=budget.processed_bytes if live else None,
            ),
        )


def _reusable_scope(state: InvestigationState) -> Scope | None:
    """Only a period the warehouse actually answered for can be offered for a follow-up."""
    if "overview" not in state or state["status"] is Status.INSUFFICIENT_DATA:
        return None
    plan = state["plan"]
    return Scope(focus=Window.of(state["windows"].focus), breakdown=plan.breakdown)


def _validate(plan: Plan) -> InvestigationState:
    """Server-side checks on the planner's output (spec §5, step 2)."""
    match plan.intent:
        case Intent.CLARIFY:
            return _clarify(plan.clarify or ClarifyReason.NO_PERIOD)
        case Intent.UNSUPPORTED:
            answer = f"{LIMIT_MESSAGES[plan.limit or Limit.OUT_OF_SCOPE]} {SUGGESTION}"
            return _stop("plan", Status.UNSUPPORTED, answer)
        case Intent.DEFINITION if plan.breakdown is not None:
            return _clarify(ClarifyReason.BREAKDOWN_NOT_ALLOWED)
        case Intent.DEFINITION if plan.topic is None:
            return _clarify(ClarifyReason.NO_TOPIC)
        case Intent.DEFINITION:
            return {"stages": _ok("plan", plan.intent)}
        case Intent.FUNNEL if plan.breakdown is not None:
            return _clarify(ClarifyReason.BREAKDOWN_NOT_ALLOWED)
    if plan.focus is None:
        return _clarify(ClarifyReason.NO_PERIOD)
    try:
        windows = ComparisonWindows.for_focus(plan.focus)
    except WindowError as error:
        answer = f"{error} {EXAMPLE_HINT}"
        return _stop("plan", Status.NEEDS_CLARIFICATION, answer)
    return {"windows": windows, "stages": _ok("plan", plan.intent)}


def _loop_limit(remaining: tuple[Breakdown, ...], decisions: int, budget: QueryBudget) -> str:
    """Why the drill-down loop must stop now, or an empty string to continue."""
    if not remaining:
        return "both dimensions run"
    if decisions >= MAX_DECISION_CALLS:
        return "decision limit reached"
    if budget.jobs_used >= budget.max_jobs:
        return "query limit reached"
    if budget.remaining_s() <= BREAKDOWN_RESERVE_S:
        return DEADLINE_STOP
    return ""


def _rejected(choice: Breakdown) -> ResponseWarning:
    return ResponseWarning(
        code=WarningCode.DRILL_DOWN_REJECTED,
        message=f"The drill-down asked to repeat the {choice} breakdown, so the loop stopped.",
    )


@dataclass(frozen=True)
class _Gathered:
    """This request's evidence in run order: E1 is the overview, then breakdowns or funnel."""

    overview: OverviewEvidence
    breakdowns: list[BreakdownEvidence]
    funnel: FunnelEvidence | None

    def items(self) -> list[Evidence]:
        return [self.overview, *self.breakdowns, *([self.funnel] if self.funnel else [])]


def _gather(state: InvestigationState) -> _Gathered:
    breakdowns = [
        breakdown_evidence(result, f"E{number}")
        for number, result in enumerate(state.get("breakdowns", []), start=2)
    ]
    funnel = None
    if "funnel" in state:
        funnel = funnel_evidence(state["funnel"], f"E{len(breakdowns) + 2}")
    return _Gathered(overview_evidence(state["overview"], "E1"), breakdowns, funnel)


def _retrieval_topics(plan: Plan) -> tuple[DefinitionTopic, ...]:
    """Topics from the validated plan: the definition asked for, or the metrics in play."""
    if plan.intent is Intent.DEFINITION:
        assert plan.topic is not None
        return (plan.topic,)
    if plan.intent is Intent.FUNNEL:
        return (DefinitionTopic.FUNNEL, DefinitionTopic.SESSIONS)
    metrics = (DefinitionTopic.PURCHASE_REVENUE, DefinitionTopic.PURCHASE_EVENTS)
    if plan.breakdown is None:
        return (*metrics, DefinitionTopic.SESSIONS)
    return (*metrics, DefinitionTopic(plan.breakdown.value))


def _after_plan(state: InvestigationState) -> str:
    return END if "status" in state else "retrieve"


def _after_retrieve(state: InvestigationState) -> str:
    return "define" if state["plan"].intent is Intent.DEFINITION else "overview"


def _after_overview(state: InvestigationState) -> str:
    plan = state["plan"]
    if "status" in state:
        return END
    if plan.intent is Intent.FUNNEL:
        return "funnel"
    if state["asked"].metric is MetricId.SESSIONS:
        # Breakdowns count purchase rows, so they cannot explain sessions; the overview does.
        return "render"
    return "breakdown" if plan.breakdown is not None else "decide"


def _sessions_by_segment(state: InvestigationState) -> bool:
    plan = state["plan"]
    return (
        plan.intent is Intent.COMPARE
        and plan.breakdown is not None
        and state["asked"].metric is MetricId.SESSIONS
    )


def _after_decide(state: InvestigationState) -> str:
    return "render" if state.get("loop_done") else "breakdown"


def _after_breakdown(state: InvestigationState) -> str:
    named = state["plan"].breakdown is not None
    return "render" if named or state.get("loop_done") else "decide"


def _after_funnel(state: InvestigationState) -> str:
    return END if "status" in state else "render"
