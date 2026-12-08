from eval.live_gold import differences, frozen, reference_values


def test_funnel_rows_are_pivoted_with_missing_stages_as_zero() -> None:
    rows = [
        {"period": "focus", "stage": "started", "n": 10},
        {"period": "focus", "stage": "viewed", "n": 4},
    ]
    values = reference_values("funnel", rows)
    assert values["focus"]["started"] == 10 and values["focus"]["purchased"] == 0
    assert values["baseline"]["started"] == 0


def test_dollars_may_differ_by_a_cent_and_integers_not_at_all() -> None:
    want = {"focus": {"purchase_events": 5, "recorded_revenue_usd": "10.00"}, "baseline": {}}
    near = {"focus": {"purchase_events": 5, "recorded_revenue_usd": "10.01"}, "baseline": {}}
    off = {"focus": {"purchase_events": 6, "recorded_revenue_usd": "10.02"}, "baseline": {}}
    assert differences("overview", want, near) == []
    assert differences("overview", want, off) == [
        "focus.purchase_events: 5 vs 6",
        "focus.recorded_revenue_usd: 10.00 vs 10.02",
    ]


def test_a_bucket_missing_on_one_side_counts_as_zero() -> None:
    zero = {"purchase_events": 0, "recorded_revenue_usd": "0", "missing_revenue_rows": 0}
    one = {"purchase_events": 1, "recorded_revenue_usd": "5", "missing_revenue_rows": 0}
    want = {"baseline": {}, "focus": {"tablet": one}}
    assert (
        differences("device", want, {"baseline": {"other": zero}, "focus": {"tablet": one}}) == []
    )
    assert differences("device", want, {"baseline": {}, "focus": {}}) == [
        "focus.tablet.purchase_events: 1 vs 0",
        "focus.tablet.recorded_revenue_usd: 5 vs 0",
    ]


def test_the_frozen_file_keeps_only_aggregates_and_versions() -> None:
    report = {
        "run_at": "t",
        "location": "US",
        "windows": {},
        "template_versions": {"overview": 1},
        "corpus_version": "c",
        "cases": [{"id": "overview", "reference": {"focus": {}}, "app": {"x": 1}}],
    }
    gold = frozen(report)
    assert set(gold["cases"]["overview"]) == {"reference_query", "reference"}
