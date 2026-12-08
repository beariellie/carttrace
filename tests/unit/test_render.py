"""Sentence choices that depend on the evidence: which bucket, which metric, which stage."""

from dataclasses import replace
from decimal import Decimal

from investigator.analytics.contracts import BucketTotals
from investigator.domain import Breakdown
from investigator.evidence import breakdown_evidence, overview_evidence
from investigator.fixture import HOLIDAY_DROP, SYNTHETIC_BREAKDOWNS, SYNTHETIC_OVERVIEWS
from investigator.render import breakdown_claims

OVERVIEW = SYNTHETIC_OVERVIEWS[HOLIDAY_DROP]
DEVICE = SYNTHETIC_BREAKDOWNS[(HOLIDAY_DROP, Breakdown.DEVICE)]


def buckets(*values: tuple[str, int, str, int]) -> tuple[BucketTotals, ...]:
    labels = {label for label, *_ in values}
    filled = [
        BucketTotals(label, events, Decimal(revenue), missing)
        for label, events, revenue, missing in values
    ]
    filled += [
        BucketTotals(label, 0, Decimal(0), 0)
        for label in ("desktop", "mobile", "tablet", "unknown", "other")
        if label not in labels
    ]
    order = ["desktop", "mobile", "tablet", "unknown", "other"]
    return tuple(sorted(filled, key=lambda bucket: order.index(bucket.bucket)))


def claim_for(focus, baseline, overview=OVERVIEW):
    result = replace(DEVICE, focus=focus, baseline=baseline)
    drafts = breakdown_claims(breakdown_evidence(result, "E2"), overview_evidence(overview, "E1"))
    assert len(drafts) == 1
    return drafts[0]


def test_ties_fall_back_to_the_fixed_bucket_order() -> None:
    draft = claim_for(
        buckets(("desktop", 1, "10.00", 0), ("mobile", 1, "10.00", 0)),
        buckets(("desktop", 2, "20.00", 0), ("mobile", 2, "20.00", 0)),
    )
    assert draft.refs[0].row_key == "desktop"


def test_only_buckets_moving_with_the_overall_change_are_highlighted() -> None:
    # Overall revenue fell; mobile rose the most in absolute terms but against the trend.
    draft = claim_for(
        buckets(("desktop", 1, "5.00", 0), ("mobile", 5, "500.00", 0)),
        buckets(("desktop", 2, "50.00", 0), ("mobile", 1, "10.00", 0)),
    )
    assert draft.refs[0].row_key == "desktop"


def test_no_bucket_moving_with_the_overall_change_is_said_plainly() -> None:
    draft = claim_for(buckets(("mobile", 5, "500.00", 0)), buckets(("mobile", 1, "10.00", 0)))
    assert draft.text == "No device category moved in the same direction as the overall change."
    assert draft.refs[0].row_key is None


def test_incomplete_revenue_ranks_buckets_by_purchase_events() -> None:
    draft = claim_for(
        buckets(("desktop", 100, "10.00", 1), ("mobile", 1, "10.00", 0)),
        buckets(("desktop", 101, "5000.00", 0), ("mobile", 50, "20.00", 0)),
    )
    assert draft.refs[0].row_key == "mobile"
    assert draft.refs[0].field == "purchase_events_delta"
    assert "purchase events fell by 49" in draft.text


def test_no_overall_change_highlights_no_bucket() -> None:
    steady = replace(OVERVIEW, focus=OVERVIEW.baseline)
    draft = claim_for(DEVICE.baseline, DEVICE.baseline, overview=steady)
    assert draft.text.startswith("Purchase revenue did not change overall")
