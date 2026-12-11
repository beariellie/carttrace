import pytest

from investigator.asked import asked_for
from investigator.domain import Breakdown, MetricId


@pytest.mark.parametrize(
    ("question", "metric"),
    [
        ("Which acquisition channels lost purchases?", MetricId.PURCHASE_EVENTS),
        ("How many orders did mobile lose?", MetricId.PURCHASE_EVENTS),
        ("How did revenue change by device?", MetricId.PURCHASE_REVENUE_USD),
        ("How did tablet sales change?", MetricId.PURCHASE_REVENUE_USD),
        ("How did sessions change by device?", MetricId.SESSIONS),
        ("How did traffic change?", MetricId.SESSIONS),
        # Several metrics, or none: no single metric was asked for.
        ("How did purchase revenue, purchase events and sessions change?", None),
        ("What happened in the week of 21 December?", None),
    ],
)
def test_the_metric_asked_about(question: str, metric: MetricId | None) -> None:
    assert asked_for(question).metric is metric


def test_a_named_segment_implies_its_dimension() -> None:
    asked = asked_for("How did tablet sales change?")
    assert asked.buckets == {Breakdown.DEVICE: "tablet"}
    assert asked.dimension() is Breakdown.DEVICE


def test_two_segments_of_one_dimension_name_neither() -> None:
    assert asked_for("Did desktop or mobile fall more?").buckets == {}


def test_catch_all_buckets_are_not_segments() -> None:
    assert asked_for("What about other channels and unknown devices?").buckets == {}


def test_checkout_abandonment() -> None:
    assert asked_for("Did checkout abandonment rise?").abandonment
    assert not asked_for("Where did shopping sessions drop out?").abandonment
