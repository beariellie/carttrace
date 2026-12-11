"""Sentence choices that depend on the evidence: which bucket, which metric, which stage."""

from dataclasses import replace
from decimal import Decimal

from investigator.analytics.contracts import BucketTotals
from investigator.contracts import RowField
from investigator.domain import Breakdown, MetricId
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


# The revenue leader (desktop) and the purchase-count leader (mobile) differ here.
SPLIT_FOCUS = buckets(("desktop", 300, "10000.00", 0), ("mobile", 100, "5380.50", 0))
SPLIT_BASELINE = buckets(("desktop", 400, "40000.00", 0), ("mobile", 300, "8120.00", 0))


def split_claims(**asked):
    result = replace(DEVICE, focus=SPLIT_FOCUS, baseline=SPLIT_BASELINE)
    return breakdown_claims(
        breakdown_evidence(result, "E2"), overview_evidence(OVERVIEW, "E1"), **asked
    )


def test_a_purchase_question_ranks_buckets_by_purchase_events() -> None:
    [claim] = split_claims(asked_metric=MetricId.PURCHASE_EVENTS)
    assert claim.text.startswith("By device category, mobile moved the most: purchase events fell")
    assert "by 200 (66.7%)" in claim.text
    assert claim.refs[0].row_key == "mobile"
    assert claim.refs[0].field is RowField.PURCHASE_EVENTS_DELTA


def test_a_revenue_question_still_ranks_by_revenue() -> None:
    [claim] = split_claims(asked_metric=MetricId.PURCHASE_REVENUE_USD)
    assert "desktop moved the most: purchase revenue fell by $30,000.00" in claim.text
    assert claim.refs[0].field is RowField.REVENUE_USD_DELTA


def test_a_named_bucket_is_reported_even_when_another_moved_more() -> None:
    named, mover = split_claims(asked_bucket="mobile")
    assert named.text.startswith("By device category, mobile: purchase revenue fell by $2,739.50")
    assert named.refs[0].row_key == "mobile"
    assert "desktop moved the most" in mover.text


def test_a_named_bucket_that_also_moved_most_is_reported_once() -> None:
    [claim] = split_claims(asked_bucket="desktop")
    assert claim.text.startswith("By device category, desktop: purchase revenue fell")
