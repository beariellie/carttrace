"""Project-authored text and metadata: labels, metric definitions, presets and limits.

Everything a user reads that is not computed from evidence lives here, so it can be reviewed
in one place. Definitions are original summaries of the project contract in TECH_SPEC.md §3,
each paired with the Google page it builds on.
"""

from dataclasses import dataclass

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

PROJECT_DEFINITIONS_URL = "TECH_SPEC.md#3-metric-and-date-contracts"
GA4_SCHEMA_URL = "https://support.google.com/analytics/answer/7029846"
GA4_SAMPLE_GUIDE_URL = "https://developers.google.com/analytics/bigquery/web-ecommerce-demo-dataset"

GA4_SAMPLE = Source(
    id="ga4_sample",
    kind="dataset",
    title="Google Merchandise Store GA4 export (obfuscated public sample)",
    url=GA4_SAMPLE_GUIDE_URL,
)


@dataclass(frozen=True)
class Definition:
    title: str
    text: str
    reference_title: str
    reference_url: str


DEFINITIONS = {
    DefinitionTopic.SESSIONS: Definition(
        "Sessions",
        "A session is a distinct pair of pseudonymous user ID and ga_session_id that has a "
        "session_start event in the period. The session ID must be the only distinct positive "
        "integer among the event's ga_session_id values, and placeholder user IDs are rejected. "
        "Each period counts its own distinct sessions, so daily counts are never summed.",
        "GA4 BigQuery export schema",
        GA4_SCHEMA_URL,
    ),
    DefinitionTopic.PURCHASE_EVENTS: Definition(
        "Purchase events",
        "Purchase events count every purchase event row in the period, as GA4 reports do. A "
        "transaction can be logged more than once, so the project also reports how many rows "
        "repeat a transaction ID already counted and warns when there are any.",
        "GA4 BigQuery export schema",
        GA4_SCHEMA_URL,
    ),
    DefinitionTopic.PURCHASE_REVENUE: Definition(
        "Purchase revenue",
        "Purchase revenue sums the USD purchase amount on purchase event rows. A missing or "
        "unreadable amount is counted as missing, and so is an amount of exactly 0 with no "
        "local-currency revenue, because the sample writes 0 where the amount is absent. With "
        "missing amounts the project reports the recorded subtotal and flags the comparison as "
        "partial. It never substitutes item totals or local currency.",
        "Google Merchandise Store sample dataset guide",
        GA4_SAMPLE_GUIDE_URL,
    ),
    DefinitionTopic.FUNNEL: Definition(
        "Ordered shopping funnel",
        "For each period the funnel starts from each valid session's earliest session_start, then "
        "takes the earliest view_item strictly after it, then add_to_cart, begin_checkout and "
        "purchase, each strictly after the previous step and inside the same period. Events with "
        "the same timestamp do not advance a session. A purchase without the earlier steps still "
        "counts as a purchase event but does not complete the funnel.",
        "GA4 BigQuery export schema",
        GA4_SCHEMA_URL,
    ),
    DefinitionTopic.DEVICE: Definition(
        "Device category",
        "The device breakdown uses the device category on purchase rows, trimmed and lowercased. "
        "Desktop, mobile and tablet are kept, placeholders become unknown, and anything else "
        "becomes other.",
        "GA4 BigQuery export schema",
        GA4_SCHEMA_URL,
    ),
    DefinitionTopic.FIRST_USER_MEDIUM: Definition(
        "First-user acquisition medium",
        "This breakdown uses the medium that first acquired the purchasing user, read from the "
        "purchase row. It describes how the purchaser was first acquired, not where the session "
        "or the last click came from. Organic, cpc, referral, email and (none) are kept, "
        "placeholders become unknown, and anything else becomes other.",
        "GA4 BigQuery export schema",
        GA4_SCHEMA_URL,
    ),
    DefinitionTopic.EXPORT_DATES: Definition(
        "Dates and periods",
        "Dates are GA4 export dates, which are UTC calendar dates in this sample. The sample "
        "covers 2020-11-01 to 2021-01-31. A focus period of 1 to 31 days is compared with the "
        "equal-length period just before it, and both must fall inside the coverage.",
        "Google Merchandise Store sample dataset guide",
        GA4_SAMPLE_GUIDE_URL,
    ),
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
        "Which definition do you need? I can explain: "
        + ", ".join(definition.title.lower() for definition in DEFINITIONS.values())
        + "."
    ),
    ClarifyReason.BREAKDOWN_NOT_ALLOWED: (
        "Breakdowns apply to comparisons only. Ask again without a breakdown, or ask how a "
        "metric changed by device or acquisition medium."
    ),
}


def definition_sources(topic: DefinitionTopic) -> tuple[Source, Source]:
    """The project definition (D1) and the Google page it builds on (D2)."""
    definition = DEFINITIONS[topic]
    return (
        Source(
            id="D1",
            kind="document",
            title=f"Project definition: {definition.title}",
            url=PROJECT_DEFINITIONS_URL,
        ),
        Source(
            id="D2",
            kind="document",
            title=definition.reference_title,
            url=definition.reference_url,
        ),
    )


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
        max_focus_days=MAX_FOCUS_DAYS,
        metrics=[
            MetricInfo(id=metric, label=label, unit=METRIC_UNITS[metric])
            for metric, label in METRIC_LABELS.items()
        ],
        dimensions=[
            DimensionInfo(id=dimension, label=label, buckets=list(BUCKETS[dimension]))
            for dimension, label in DIMENSION_LABELS.items()
        ],
        definition_topics=list(DEFINITIONS),
        examples=EXAMPLES,
    )
