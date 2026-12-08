"""Domain types for an investigation: date windows, intents, statuses and plans.

Pure values only. This module imports nothing from outer layers or SDKs.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

MAX_FOCUS_DAYS = 31


class Mode(StrEnum):
    FIXTURE = "fixture"
    LIVE = "live"


class Intent(StrEnum):
    COMPARE = "compare"
    FUNNEL = "funnel"
    DEFINITION = "definition"
    UNSUPPORTED = "unsupported"
    CLARIFY = "clarify"


class Status(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    INSUFFICIENT_DATA = "insufficient_data"
    NEEDS_CLARIFICATION = "needs_clarification"
    UNSUPPORTED = "unsupported"


class Breakdown(StrEnum):
    DEVICE = "device"
    FIRST_USER_MEDIUM = "first_user_medium"


class DefinitionTopic(StrEnum):
    SESSIONS = "sessions"
    PURCHASE_EVENTS = "purchase_events"
    PURCHASE_REVENUE = "purchase_revenue"
    FUNNEL = "funnel"
    DEVICE = "device"
    FIRST_USER_MEDIUM = "first_user_medium"
    EXPORT_DATES = "export_dates"


class Limit(StrEnum):
    """Why a request is outside what the project can answer (spec §1)."""

    IDENTIFIERS = "identifiers"
    CAUSATION = "causation"
    FORECAST = "forecast"
    AD_SPEND = "ad_spend"
    RAW_SQL = "raw_sql"
    OUT_OF_SCOPE = "out_of_scope"


class ClarifyReason(StrEnum):
    NO_PERIOD = "no_period"
    ROLLING_DATE = "rolling_date"
    NO_TOPIC = "no_topic"
    BREAKDOWN_NOT_ALLOWED = "breakdown_not_allowed"
    CONFLICTING_DATES = "conflicting_dates"
    UNREADABLE = "unreadable"


class DrillDownChoice(StrEnum):
    DEVICE = Breakdown.DEVICE.value
    FIRST_USER_MEDIUM = Breakdown.FIRST_USER_MEDIUM.value
    DONE = "done"


class DrillDownReason(StrEnum):
    MATERIAL_CHANGE = "material_change"
    REMAINING_DIMENSION = "remaining_dimension"
    NO_MATERIAL_CHANGE = "no_material_change"
    ENOUGH_EVIDENCE = "enough_evidence"


class FunnelStage(StrEnum):
    STARTED = "started"
    VIEWED = "viewed"
    CARTED = "carted"
    CHECKED_OUT = "checked_out"
    PURCHASED = "purchased"


class MetricId(StrEnum):
    PURCHASE_EVENTS = "purchase_events"
    PURCHASE_REVENUE_USD = "purchase_revenue_usd"
    SESSIONS = "sessions"


class WindowError(ValueError):
    """A requested window cannot be compared within the sample's coverage."""


@dataclass(frozen=True)
class DateWindow:
    """An inclusive range of GA4 export dates."""

    start: date
    end: date

    def __post_init__(self) -> None:
        if self.start > self.end:
            raise ValueError(f"window starts after it ends: {self.start} > {self.end}")

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def preceding(self) -> "DateWindow":
        """The equal-length window that ends the day before this one starts."""
        end = self.start - timedelta(days=1)
        return DateWindow(end - timedelta(days=self.days - 1), end)

    def contains(self, other: "DateWindow") -> bool:
        return self.start <= other.start and other.end <= self.end


COVERAGE = DateWindow(date(2020, 11, 1), date(2021, 1, 31))
EXAMPLE_FOCUS = DateWindow(date(2020, 12, 21), date(2020, 12, 27))


@dataclass(frozen=True)
class ComparisonWindows:
    """A focus window and its server-derived baseline."""

    focus: DateWindow
    baseline: DateWindow

    @classmethod
    def for_focus(cls, focus: DateWindow) -> "ComparisonWindows":
        """Derive the baseline and check both windows fit the sample."""
        if focus.days > MAX_FOCUS_DAYS:
            raise WindowError(f"The focus period is {focus.days} days; the limit is 31.")
        baseline = focus.preceding()
        if not (COVERAGE.contains(baseline) and COVERAGE.contains(focus)):
            raise WindowError(
                "The focus period and the equal-length period before it must both fall "
                f"between {COVERAGE.start} and {COVERAGE.end}."
            )
        return cls(focus=focus, baseline=baseline)


@dataclass(frozen=True)
class Plan:
    """What the planner decided to analyse. The server validates it before use."""

    intent: Intent
    focus: DateWindow | None = None
    breakdown: Breakdown | None = None
    topic: DefinitionTopic | None = None
    limit: Limit | None = None
    clarify: ClarifyReason | None = None


@dataclass(frozen=True)
class DrillDownDecision:
    """One drill-down step chosen from verified aggregates (spec §5)."""

    choice: DrillDownChoice
    reason: DrillDownReason
    fallback: bool = False  # the rule decider stood in because the model failed
