"""HTTP request and response contracts (spec §7). Unknown fields are always rejected."""

import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from investigator.domain import (
    Breakdown,
    DateWindow,
    DefinitionTopic,
    FunnelStage,
    Intent,
    MetricId,
    Mode,
    Status,
)

MAX_QUESTION_CHARS = 600

ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _parse_iso_date(value: object) -> object:
    """Accept only "YYYY-MM-DD" text, never timestamps or other date spellings."""
    if isinstance(value, date):
        return value
    if not (isinstance(value, str) and ISO_DATE.fullmatch(value)):
        raise ValueError("dates must be YYYY-MM-DD strings")
    return date.fromisoformat(value)


IsoDate = Annotated[date, BeforeValidator(_parse_iso_date)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Window(StrictModel):
    start: IsoDate
    end: IsoDate

    @model_validator(mode="after")
    def _start_not_after_end(self) -> Self:
        if self.start > self.end:
            raise ValueError("start must not be after end")
        return self

    @classmethod
    def of(cls, window: DateWindow) -> "Window":
        return cls(start=window.start, end=window.end)

    def to_domain(self) -> DateWindow:
        return DateWindow(self.start, self.end)


class Scope(StrictModel):
    focus: Window
    breakdown: Breakdown | None = None


class InvestigationRequest(StrictModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    focus: Window | None = None
    breakdown: Breakdown | None = None
    previous_scope: Scope | None = None


class Unit(StrEnum):
    USD = "USD"
    COUNT = "count"


class RowField(StrEnum):
    """Fields of an evidence row that a claim may cite."""

    FOCUS = "focus"
    BASELINE = "baseline"
    DELTA = "delta"
    RELATIVE_CHANGE_PCT = "relative_change_pct"
    PURCHASE_EVENTS_FOCUS = "purchase_events_focus"
    PURCHASE_EVENTS_BASELINE = "purchase_events_baseline"
    PURCHASE_EVENTS_DELTA = "purchase_events_delta"
    REVENUE_USD_FOCUS = "revenue_usd_focus"
    REVENUE_USD_BASELINE = "revenue_usd_baseline"
    REVENUE_USD_DELTA = "revenue_usd_delta"
    FOCUS_STEP_RATE_PCT = "focus_step_rate_pct"
    BASELINE_STEP_RATE_PCT = "baseline_step_rate_pct"
    STEP_RATE_CHANGE_PP = "step_rate_change_pp"
    FOCUS_CUMULATIVE_RATE_PCT = "focus_cumulative_rate_pct"
    BASELINE_CUMULATIVE_RATE_PCT = "baseline_cumulative_rate_pct"
    CUMULATIVE_RATE_CHANGE_PP = "cumulative_rate_change_pp"


class Ref(StrictModel):
    source_id: str
    row_key: str | None = None
    field: RowField | None = None


class Claim(StrictModel):
    claim_id: str
    text: str
    refs: list[Ref] = Field(min_length=1)


class OverviewRow(StrictModel):
    """One metric for both periods. Counts are integers, USD amounts are decimal strings."""

    metric: MetricId
    unit: Unit
    focus: int | Decimal | None
    baseline: int | Decimal | None
    delta: int | Decimal | None
    relative_change_pct: Decimal | None


class PeriodCounts(StrictModel):
    focus: int
    baseline: int


class OverviewQuality(StrictModel):
    missing_revenue_rows: PeriodCounts
    duplicate_transaction_rows: PeriodCounts
    invalid_key_starts: PeriodCounts


class OverviewEvidence(StrictModel):
    id: str
    kind: Literal["overview"] = "overview"
    template_version: str
    rows: list[OverviewRow]
    quality: OverviewQuality


class BreakdownRow(StrictModel):
    """One controlled bucket for both periods. Revenue is null when every amount is missing."""

    bucket: str
    purchase_events_focus: int
    purchase_events_baseline: int
    purchase_events_delta: int
    revenue_usd_focus: Decimal | None
    revenue_usd_baseline: Decimal | None
    revenue_usd_delta: Decimal | None


class BreakdownQuality(StrictModel):
    missing_revenue_rows: PeriodCounts


class BreakdownEvidence(StrictModel):
    id: str
    kind: Literal["breakdown"] = "breakdown"
    template_version: str
    dimension: Breakdown
    label: str
    rows: list[BreakdownRow]
    quality: BreakdownQuality


class FunnelRow(StrictModel):
    """One stage: session counts, and rates as percentages (null when undefined)."""

    stage: FunnelStage
    focus: int
    baseline: int
    delta: int
    focus_step_rate_pct: Decimal | None
    baseline_step_rate_pct: Decimal | None
    step_rate_change_pp: Decimal | None
    focus_cumulative_rate_pct: Decimal | None
    baseline_cumulative_rate_pct: Decimal | None
    cumulative_rate_change_pp: Decimal | None


class FunnelQuality(StrictModel):
    purchase_sessions_skipping_stage: PeriodCounts
    invalid_key_events: PeriodCounts


class FunnelEvidence(StrictModel):
    id: str
    kind: Literal["funnel"] = "funnel"
    template_version: str
    rows: list[FunnelRow]
    quality: FunnelQuality


Evidence = Annotated[
    OverviewEvidence | BreakdownEvidence | FunnelEvidence, Field(discriminator="kind")
]


class Source(StrictModel):
    """A dataset, or a curated document chunk (with its ID and review date)."""

    id: str
    kind: Literal["dataset", "document"]
    title: str
    url: str
    chunk_id: str | None = None
    reviewed: date | None = None


class WarningCode(StrEnum):
    SYNTHETIC_FIXTURE = "synthetic_fixture"
    PARTIAL_REVENUE_COVERAGE = "partial_revenue_coverage"
    DUPLICATE_TRANSACTION_ROWS = "duplicate_transaction_rows"
    BREAKDOWN_UNAVAILABLE = "breakdown_unavailable"
    FUNNEL_UNAVAILABLE = "funnel_unavailable"
    BREAKDOWN_METRIC_UNAVAILABLE = "breakdown_metric_unavailable"
    DEADLINE_REACHED = "deadline_reached"
    DRILL_DOWN_REJECTED = "drill_down_rejected"
    FUNNEL_RULES = "funnel_rules"
    PURCHASE_SESSIONS_SKIPPING_STAGE = "purchase_sessions_skipping_stage"
    LOW_VOLUME_FUNNEL = "low_volume_funnel"
    RETRIEVAL_DEGRADED = "retrieval_degraded"
    ATTRIBUTION_SCOPE = "attribution_scope"


class ResponseWarning(StrictModel):
    code: WarningCode
    message: str


class StageStatus(StrEnum):
    OK = "ok"
    STOPPED = "stopped"


class Stage(StrictModel):
    name: str
    status: StageStatus
    detail: str | None = None


class Execution(StrictModel):
    stages: list[Stage]
    tool_calls: int
    processed_bytes: int | None = None


class InvestigationResponse(StrictModel):
    request_id: UUID
    mode: Mode
    status: Status
    intent: Intent | None
    focus: Window | None
    baseline: Window | None
    answer: str
    claims: list[Claim]
    evidence: list[Evidence]
    sources: list[Source]
    warnings: list[ResponseWarning]
    execution: Execution
    # What a follow-up may reuse: this answer's focus, and a breakdown only if the question or
    # form named one. Dimensions the drill-down loop chose itself are not carried forward.
    scope: Scope | None = None


class Example(StrictModel):
    id: str
    question: str
    focus: Window | None = None
    breakdown: Breakdown | None = None


class MetricInfo(StrictModel):
    id: MetricId
    label: str
    unit: Unit


class DimensionInfo(StrictModel):
    id: Breakdown
    label: str
    buckets: list[str]


class Catalog(StrictModel):
    mode: Mode
    coverage: Window
    # Fixture mode has synthetic data for this one focus window only; null in live mode.
    fixture_focus: Window | None = None
    max_focus_days: int
    metrics: list[MetricInfo]
    dimensions: list[DimensionInfo]
    definition_topics: list[DefinitionTopic]
    examples: list[Example]


class ErrorBody(StrictModel):
    code: str
    message: str
    request_id: UUID


class ErrorResponse(StrictModel):
    error: ErrorBody
