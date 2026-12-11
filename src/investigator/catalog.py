"""Project-authored text and metadata: labels, metric definitions, presets and limits.

Everything a user reads that is not computed from evidence or taken from the curated corpus
in `kb/` lives here, so it can be reviewed in one place.
"""

from investigator.analytics.contracts import BUCKETS
from investigator.contracts import (
    Catalog,
    DimensionInfo,
    Example,
    MetricInfo,
    Source,
    Unit,
    Window,
)
from investigator.domain import (
    COVERAGE,
    EXAMPLE_FOCUS,
    MAX_FOCUS_DAYS,
    Breakdown,
    ClarifyReason,
    DefinitionTopic,
    FunnelStage,
    Limit,
    MetricId,
    Mode,
)

METRIC_LABELS = {
    MetricId.PURCHASE_REVENUE_USD: "Purchase revenue",
    MetricId.PURCHASE_EVENTS: "Purchase events",
    MetricId.SESSIONS: "Sessions",
}

DIMENSION_LABELS = {
    Breakdown.DEVICE: "Device category",
    Breakdown.FIRST_USER_MEDIUM: "First-user acquisition medium",
}

STAGE_LABELS = {
    FunnelStage.STARTED: "session start",
    FunnelStage.VIEWED: "view item",
    FunnelStage.CARTED: "add to cart",
    FunnelStage.CHECKED_OUT: "begin checkout",
    FunnelStage.PURCHASED: "purchase",
}

GA4_SAMPLE_GUIDE_URL = "https://developers.google.com/analytics/bigquery/web-ecommerce-demo-dataset"

GA4_SAMPLE = Source(
    id="ga4_sample",
    kind="dataset",
    title="Google Merchandise Store GA4 export (obfuscated public sample)",
    url=GA4_SAMPLE_GUIDE_URL,
)

# Fixture answers come from this module's made-up aggregates, not from the GA4 sample. The
# sample is still listed after it, as the methodology the fixture imitates.
FIXTURE_DATA = Source(
    id="synthetic_fixture",
    kind="dataset",
    title="Synthetic aggregate fixture: made-up figures for the demo, not GA4 results",
    url="src/investigator/fixture.py",
)


TOPIC_LABELS = {
    DefinitionTopic.SESSIONS: "sessions",
    DefinitionTopic.PURCHASE_EVENTS: "purchase events",
    DefinitionTopic.PURCHASE_REVENUE: "purchase revenue",
    DefinitionTopic.FUNNEL: "the ordered shopping funnel",
    DefinitionTopic.DEVICE: "device category",
    DefinitionTopic.FIRST_USER_MEDIUM: "first-user acquisition medium",
    DefinitionTopic.EXPORT_DATES: "dates and periods",
}

EXAMPLES = [
    Example(
        id="holiday_drop",
        question=(
            "How did purchase revenue, purchase events and sessions change, and what drove it?"
        ),
        focus=Window.of(EXAMPLE_FOCUS),
    ),
    Example(
        id="holiday_funnel",
        question="Where did shopping sessions drop out?",
        focus=Window.of(EXAMPLE_FOCUS),
    ),
    Example(id="session_definition", question="What counts as a session?"),
]

SUGGESTION = f"Try: “{EXAMPLES[0].question}” for {EXAMPLE_FOCUS.start} to {EXAMPLE_FOCUS.end}."

LIMIT_MESSAGES = {
    Limit.IDENTIFIERS: (
        "I can't list customers or other identifiers. Results are aggregate only, such as "
        "totals by device category or acquisition medium."
    ),
    Limit.CAUSATION: (
        "The sample supports describing what changed, not proving why. I can show which "
        "segments moved the most, but that does not establish a cause."
    ),
    Limit.FORECAST: "Forecasts are outside this project. I can compare historical periods.",
    Limit.AD_SPEND: (
        "The sample has no ad spend or cost data, so ROAS and cost metrics are not available."
    ),
    Limit.RAW_SQL: (
        "I don't run custom SQL or change data. Analyses use reviewed, read-only templates."
    ),
    Limit.OUT_OF_SCOPE: (
        "That is outside what this project covers: purchase revenue, purchase events, sessions, "
        "device and acquisition-medium breakdowns, the shopping funnel and metric definitions."
    ),
}

EXAMPLE_HINT = f"For example: {EXAMPLE_FOCUS.start} to {EXAMPLE_FOCUS.end}."

CLARIFY_MESSAGES = {
    ClarifyReason.NO_PERIOD: (
        f"Which period should I investigate? Pick a focus period of 1–31 days. {EXAMPLE_HINT}"
    ),
    ClarifyReason.ROLLING_DATE: (
        "This is a historical sample (2020-11-01 to 2021-01-31), so dates like “yesterday” or "
        f"“last week” don't resolve. Pick an explicit focus period. {EXAMPLE_HINT}"
    ),
    ClarifyReason.NO_TOPIC: (
        "Which definition do you need? I can explain: " + ", ".join(TOPIC_LABELS.values()) + "."
    ),
    ClarifyReason.BREAKDOWN_NOT_ALLOWED: (
        "Breakdowns apply to comparisons only. Ask again without a breakdown, or ask how a "
        "metric changed by device or acquisition medium."
    ),
    ClarifyReason.CONFLICTING_DATES: (
        "The dates in the question differ from the focus period in the form. Use one of them: "
        "clear the form dates, or remove the dates from the question."
    ),
    ClarifyReason.UNREADABLE: (
        "I couldn't turn that into a supported analysis. Ask how purchase revenue, purchase "
        "events or sessions changed in a period, about the funnel, or for a definition. "
        + SUGGESTION
    ),
}


METRIC_UNITS = {
    MetricId.PURCHASE_REVENUE_USD: Unit.USD,
    MetricId.PURCHASE_EVENTS: Unit.COUNT,
    MetricId.SESSIONS: Unit.COUNT,
}


def build_catalog(mode: Mode) -> Catalog:
    """What `GET /v1/catalog` serves: coverage, metrics, dimensions, topics and examples."""
    return Catalog(
        mode=mode,
        coverage=Window.of(COVERAGE),
        fixture_focus=Window.of(EXAMPLE_FOCUS) if mode is Mode.FIXTURE else None,
        max_focus_days=MAX_FOCUS_DAYS,
        metrics=[
            MetricInfo(id=metric, label=label, unit=METRIC_UNITS[metric])
            for metric, label in METRIC_LABELS.items()
        ],
        dimensions=[
            DimensionInfo(id=dimension, label=label, buckets=list(BUCKETS[dimension]))
            for dimension, label in DIMENSION_LABELS.items()
        ],
        definition_topics=list(TOPIC_LABELS),
        examples=EXAMPLES,
    )
