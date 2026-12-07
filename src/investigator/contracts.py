"""HTTP request and response contracts (spec §7). Unknown fields are always rejected."""

import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from investigator.domain import Breakdown, DateWindow, Intent, MetricId, Mode, Status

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


class Source(StrictModel):
    id: str
    kind: Literal["dataset", "document"]
    title: str
    url: str


class WarningCode(StrEnum):
    SYNTHETIC_FIXTURE = "synthetic_fixture"
    PARTIAL_REVENUE_COVERAGE = "partial_revenue_coverage"
    DUPLICATE_TRANSACTION_ROWS = "duplicate_transaction_rows"
    BREAKDOWN_UNAVAILABLE = "breakdown_unavailable"


class ResponseWarning(StrictModel):
    code: WarningCode
    message: str


class StageStatus(StrEnum):
    OK = "ok"
    STOPPED = "stopped"


class Stage(StrictModel):
    name: str
    status: StageStatus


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
    evidence: list[OverviewEvidence]
    sources: list[Source]
    warnings: list[ResponseWarning]
    execution: Execution


class ErrorBody(StrictModel):
    code: str
    message: str
    request_id: UUID


class ErrorResponse(StrictModel):
    error: ErrorBody
