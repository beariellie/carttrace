"""Zero-credential adapters for fixture mode. Every figure here is synthetic.

The synthetic results reconcile like real ones: buckets add up to the overview totals and the
funnel starts from the overview's sessions, so fixture answers pass the same verification.
"""

import re
from decimal import Decimal

from investigator.analytics.contracts import (
    BUCKETS,
    BreakdownResult,
    BucketTotals,
    DataUnavailableError,
    FunnelCounts,
    FunnelResult,
    OverviewResult,
    OverviewTotals,
    QueryBudget,
)
from investigator.contracts import InvestigationRequest
from investigator.dates import explicit_range
from investigator.domain import (
    EXAMPLE_FOCUS,
    Breakdown,
    ClarifyReason,
    ComparisonWindows,
    DefinitionTopic,
    Intent,
    Limit,
    Plan,
)

FIXTURE_VERSION = "fixture-1"
HOLIDAY_DROP = ComparisonWindows.for_focus(EXAMPLE_FOCUS)


class FixturePlanner:
    """Canned keyword planner for the shipped examples. The live planner is a model.

    It recognises the preset questions and close phrasings about the supported metrics,
    segments and funnel. Anything else is out of scope rather than a guessed comparison.
    Explicit form values always win.
    """

    def plan(self, request: InvestigationRequest) -> Plan:
        text = request.question.lower()
        if limit := _match(LIMIT_PATTERNS, text):
            return Plan(intent=Intent.UNSUPPORTED, limit=limit)
        if DEFINITION_PATTERN.search(text):
            topic = _match(TOPIC_PATTERNS, text)
            breakdown = request.breakdown
            return Plan(intent=Intent.DEFINITION, topic=topic, breakdown=breakdown)
        scope = request.previous_scope
        if request.focus is None and scope is None and ROLLING_DATE.search(text):
            return Plan(intent=Intent.CLARIFY, clarify=ClarifyReason.ROLLING_DATE)
        # A follow-up ("And then?") continues the last answer, so it needs no vocabulary.
        if scope is None and not IN_SCOPE.search(text):
            return Plan(intent=Intent.UNSUPPORTED, limit=Limit.OUT_OF_SCOPE)
        # Same precedence as the model planner: the form, then dates written in the question
        # (a conflict asks which), then the previous answer's period.
        form = request.focus.to_domain() if request.focus else None
        asked = explicit_range(request.question)
        if form is not None and asked is not None and asked != form:
            return Plan(intent=Intent.CLARIFY, clarify=ClarifyReason.CONFLICTING_DATES)
        focus = form or asked or (scope.focus.to_domain() if scope else None)
        if focus is None:
            reason = ClarifyReason.ROLLING_DATE if ROLLING_DATE.search(text) else None
            return Plan(intent=Intent.CLARIFY, clarify=reason or ClarifyReason.NO_PERIOD)
        intent = Intent.FUNNEL if FUNNEL_PATTERN.search(text) else Intent.COMPARE
        breakdown = request.breakdown or _match(BREAKDOWN_PATTERNS, text)
        if breakdown is None and form is None and asked is None and scope is not None:
            breakdown = scope.breakdown
        return Plan(intent=intent, focus=focus, breakdown=breakdown)


def _match[T](patterns: dict[T, re.Pattern[str]], text: str) -> T | None:
    return next((key for key, pattern in patterns.items() if pattern.search(text)), None)


LIMIT_PATTERNS = {
    Limit.IDENTIFIERS: re.compile(
        r"\b(customer|user|transaction|pseudo)[ _-]?ids?\b|\b(list|show|name)\b.*\bcustomers\b"
        r"|\bemails?\b|\bwho bought\b"
    ),
    Limit.CAUSATION: re.compile(r"\b(prove|caused?|causing|causal)\b"),
    Limit.FORECAST: re.compile(r"\b(forecast|predict|projection)\w*"),
    Limit.AD_SPEND: re.compile(r"\b(roas|ad spend|cost per|cpa|budget)\b"),
    Limit.RAW_SQL: re.compile(
        r"\bsql\b|\bselect \*|\b(drop|truncate) table\b|\bdelete from\b|\binsert into\b"
    ),
}
DEFINITION_PATTERN = re.compile(
    r"\b(what counts as|definition|define[ds]?|how (is|are|do you) .*\b(counted|defined|count)"
    r"|what does .* mean|what is meant by)\b"
)
TOPIC_PATTERNS = {
    DefinitionTopic.FUNNEL: re.compile(r"\bfunnel\b"),
    DefinitionTopic.FIRST_USER_MEDIUM: re.compile(r"\b(medium|acquisition|channel)\b"),
    DefinitionTopic.DEVICE: re.compile(r"\bdevices?\b"),
    DefinitionTopic.PURCHASE_REVENUE: re.compile(r"\brevenue\b"),
    DefinitionTopic.PURCHASE_EVENTS: re.compile(r"\b(purchases?|purchase events?)\b"),
    DefinitionTopic.SESSIONS: re.compile(r"\bsessions?\b"),
    DefinitionTopic.EXPORT_DATES: re.compile(r"\b(dates?|time ?zone|periods?|weeks?)\b"),
}
ROLLING_DATE = re.compile(r"\b(yesterday|today|this (week|month)|last (week|month)|recent\w*)\b")
# Positive vocabulary for the routes the fixture supports. A question with none of these
# words ("What was the weather like?") is out of scope, even with a period set.
IN_SCOPE = re.compile(
    r"\b(revenue|sales|sold|purchas\w*|orders?|conversions?|transactions?|sessions?|traffic"
    r"|visits?|funnel|checkout|cart|abandon\w*|drop(?:ped)?|devices?|desktop|mobile|tablet"
    r"|channels?|medium|acquisition|organic|cpc|referral|email|shopp\w*|bought|buy\w*"
    r"|ecommerce|trading|performance|results|what happened|how (?:did|are|were) we (?:do|doing))\b"
)
FUNNEL_PATTERN = re.compile(r"\b(funnel|drop(ped)? (out|off)|checkout|abandon\w*)\b")
BREAKDOWN_PATTERNS = {
    Breakdown.DEVICE: re.compile(r"\bdevices?\b"),
    Breakdown.FIRST_USER_MEDIUM: re.compile(r"\b(medium|acquisition|channels?)\b"),
}


def _totals(events: int, revenue: str, sessions: int, duplicates: int) -> OverviewTotals:
    return OverviewTotals(
        purchase_events=events,
        recorded_revenue_usd=Decimal(revenue),
        missing_revenue_rows=0,
        duplicate_transaction_rows=duplicates,
        sessions=sessions,
        invalid_key_starts=0,
    )


def _buckets(values: dict[str, tuple[int, str]], dimension: Breakdown) -> tuple[BucketTotals, ...]:
    """The full bucket domain; buckets not listed have no purchases."""
    buckets = []
    for label in BUCKETS[dimension]:
        events, revenue = values.get(label, (0, "0.00"))
        buckets.append(BucketTotals(label, events, Decimal(revenue), missing_revenue_rows=0))
    return tuple(buckets)


SYNTHETIC_OVERVIEWS = {
    HOLIDAY_DROP: OverviewResult(
        windows=HOLIDAY_DROP,
        focus=_totals(260, "15380.50", 22_100, duplicates=2),
        baseline=_totals(700, "48120.00", 33_500, duplicates=5),
        template_version=f"overview@{FIXTURE_VERSION}",
    ),
}

# (purchase events, recorded revenue) per bucket. Buckets add up to the overview totals.
SYNTHETIC_BUCKETS = {
    Breakdown.DEVICE: {
        "focus": {"desktop": (150, "8890.25"), "mobile": (95, "5640.25"), "tablet": (15, "850.00")},
        "baseline": {
            "desktop": (420, "29350.00"),
            "mobile": (250, "17020.00"),
            "tablet": (30, "1750.00"),
        },
    },
    Breakdown.FIRST_USER_MEDIUM: {
        "focus": {
            "organic": (90, "5320.50"),
            "cpc": (40, "2410.00"),
            "referral": (70, "4150.00"),
            "(none)": (50, "2900.00"),
            "unknown": (10, "600.00"),
        },
        "baseline": {
            "organic": (250, "17200.00"),
            "cpc": (110, "7560.00"),
            "referral": (180, "12380.00"),
            "(none)": (130, "8980.00"),
            "unknown": (30, "2000.00"),
        },
    },
}

SYNTHETIC_FUNNELS = {
    HOLIDAY_DROP: FunnelResult(
        windows=HOLIDAY_DROP,
        focus=FunnelCounts(22_100, 9_800, 2_150, 640, 150, 95, 0),
        baseline=FunnelCounts(33_500, 15_900, 4_300, 1_520, 410, 230, 0),
        template_version=f"funnel@{FIXTURE_VERSION}",
    ),
}


SYNTHETIC_BREAKDOWNS = {
    (HOLIDAY_DROP, dimension): BreakdownResult(
        windows=HOLIDAY_DROP,
        dimension=dimension,
        focus=_buckets(periods["focus"], dimension),
        baseline=_buckets(periods["baseline"], dimension),
        template_version=f"breakdown@{FIXTURE_VERSION}",
    )
    for dimension, periods in SYNTHETIC_BUCKETS.items()
}


class FixtureWarehouse:
    """Serves synthetic results for the shipped example windows only."""

    def get_overview(self, windows: ComparisonWindows, budget: QueryBudget) -> OverviewResult:
        budget.reserve_job()
        return _lookup(SYNTHETIC_OVERVIEWS, windows)

    def get_breakdown(
        self, windows: ComparisonWindows, dimension: Breakdown, budget: QueryBudget
    ) -> BreakdownResult:
        budget.reserve_job()
        return _lookup(SYNTHETIC_BREAKDOWNS, (windows, dimension))

    def get_funnel(self, windows: ComparisonWindows, budget: QueryBudget) -> FunnelResult:
        budget.reserve_job()
        return _lookup(SYNTHETIC_FUNNELS, windows)


def _lookup[K, T](results: dict[K, T], key: K) -> T:
    try:
        return results[key]
    except KeyError:
        raise DataUnavailableError(
            "Fixture mode only has data for the example period "
            f"{HOLIDAY_DROP.focus.start} to {HOLIDAY_DROP.focus.end}."
        ) from None
