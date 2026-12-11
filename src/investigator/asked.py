"""What the question itself names: a metric, a segment, or checkout abandonment.

The planner chooses the route; these fixed rules then keep the answer on the analyst's
words. Both planners share them, so "Which channels lost purchases?" ranks channels by
purchase events, "tablet sales" reports the tablet row, and "checkout abandonment" is
answered about the checkout-to-purchase step, even when something else moved more.
"""

import re
from dataclasses import dataclass, field

from investigator.analytics.contracts import BUCKETS
from investigator.domain import Breakdown, MetricId

METRIC_PATTERNS = {
    MetricId.PURCHASE_REVENUE_USD: re.compile(r"\b(revenue|sales|sold|income)\b"),
    MetricId.PURCHASE_EVENTS: re.compile(
        r"\b(purchases|purchase (?:events?|counts?)|orders?|conversions?|transactions?)\b"
    ),
    MetricId.SESSIONS: re.compile(r"\b(sessions?|traffic|visits?)\b"),
}
# Buckets an analyst can name. "unknown" and "other" are catch-alls, not segments.
CATCH_ALLS = {"unknown", "other"}
NAMEABLE = {
    dimension: tuple(name for name in buckets if name.isalpha() and name not in CATCH_ALLS)
    for dimension, buckets in BUCKETS.items()
}
ABANDONMENT = re.compile(r"\babandon\w*")


@dataclass(frozen=True)
class Asked:
    metric: MetricId | None = None  # set only when the question names exactly one metric
    buckets: dict[Breakdown, str] = field(default_factory=dict)  # one named bucket per dimension
    abandonment: bool = False

    def dimension(self) -> Breakdown | None:
        """The dimension implied by a named segment, when exactly one is named."""
        return next(iter(self.buckets)) if len(self.buckets) == 1 else None


def asked_for(question: str) -> Asked:
    text = question.lower()
    metrics = [metric for metric, pattern in METRIC_PATTERNS.items() if pattern.search(text)]
    buckets = {}
    for dimension, names in NAMEABLE.items():
        named = [name for name in names if re.search(rf"\b{re.escape(name)}\b", text)]
        if len(named) == 1:
            buckets[dimension] = named[0]
    return Asked(
        metric=metrics[0] if len(metrics) == 1 else None,
        buckets=buckets,
        abandonment=bool(ABANDONMENT.search(text)),
    )
