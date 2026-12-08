from dataclasses import replace
from decimal import Decimal

import pytest

from investigator.catalog import GA4_SAMPLE
from investigator.config import DEFAULT_KB_DIR
from investigator.contracts import Claim, Ref, RowField
from investigator.domain import Breakdown
from investigator.evidence import (
    CitationError,
    VerificationError,
    breakdown_evidence,
    funnel_evidence,
    overview_evidence,
    verify_breakdown,
    verify_citations,
    verify_funnel,
)
from investigator.fixture import (
    HOLIDAY_DROP,
    SYNTHETIC_BREAKDOWNS,
    SYNTHETIC_FUNNELS,
    SYNTHETIC_OVERVIEWS,
)
from investigator.render import chunk_sources
from investigator.retrieval import load_corpus

OVERVIEW = SYNTHETIC_OVERVIEWS[HOLIDAY_DROP]
DEVICE = SYNTHETIC_BREAKDOWNS[(HOLIDAY_DROP, Breakdown.DEVICE)]
FUNNEL = SYNTHETIC_FUNNELS[HOLIDAY_DROP]


def all_evidence():
    return [
        overview_evidence(OVERVIEW, "E1"),
        breakdown_evidence(DEVICE, "E2"),
        funnel_evidence(FUNNEL, "E3"),
    ]


def claim(claim_id: str = "C1", **ref: object) -> Claim:
    return Claim(claim_id=claim_id, text="x", refs=[Ref(**ref)])  # type: ignore[arg-type]


def check(*claims: Claim) -> None:
    sources = [GA4_SAMPLE, *chunk_sources(load_corpus(DEFAULT_KB_DIR)[:2])]
    verify_citations(list(claims), all_evidence(), sources)


def test_overview_rows_hold_exact_values_and_rounded_relative_change() -> None:
    revenue = all_evidence()[0].rows[0]
    assert str(revenue.delta) == "-32739.50"
    # -32,739.50 / 48,120.00 = -68.0372...%, serialised to 0.01
    assert str(revenue.relative_change_pct) == "-68.04"


def test_breakdown_rows_cover_the_domain_with_signed_deltas() -> None:
    evidence = all_evidence()[1]
    assert [row.bucket for row in evidence.rows] == [
        "desktop",
        "mobile",
        "tablet",
        "unknown",
        "other",
    ]
    desktop = evidence.rows[0]
    assert desktop.revenue_usd_delta == Decimal("-20459.75")  # 8,890.25 - 29,350.00
    assert desktop.purchase_events_delta == -270  # 150 - 420
    assert evidence.label == "Device category"


def test_funnel_rows_hold_rates_from_unrounded_counts() -> None:
    rows = {row.stage: row for row in all_evidence()[2].rows}
    started, checked_out, purchased = rows["started"], rows["checked_out"], rows["purchased"]
    assert started.focus_step_rate_pct is None and started.step_rate_change_pp is None
    assert started.focus_cumulative_rate_pct == Decimal("100.00")
    # 640 / 2,150 = 29.767...%; 1,520 / 4,300 = 35.348...%; difference -5.581... pp
    assert checked_out.focus_step_rate_pct == Decimal("29.77")
    assert checked_out.baseline_step_rate_pct == Decimal("35.35")
    assert checked_out.step_rate_change_pp == Decimal("-5.58")
    # 150 / 22,100 = 0.6787%; 410 / 33,500 = 1.2239%; difference -0.5451 pp (not 0.68 - 1.22)
    assert purchased.cumulative_rate_change_pp == Decimal("-0.55")


def test_synthetic_breakdowns_and_funnel_reconcile_with_the_overview() -> None:
    for (windows, _), result in SYNTHETIC_BREAKDOWNS.items():
        verify_breakdown(SYNTHETIC_OVERVIEWS[windows], result)
    verify_funnel(OVERVIEW, FUNNEL)


def test_breakdown_that_does_not_add_up_is_rejected() -> None:
    shifted = replace(
        OVERVIEW, baseline=replace(OVERVIEW.baseline, recorded_revenue_usd=Decimal(1))
    )
    with pytest.raises(VerificationError):
        verify_breakdown(shifted, DEVICE)


def test_results_for_other_periods_are_rejected() -> None:
    other = replace(DEVICE, windows=replace(HOLIDAY_DROP, focus=HOLIDAY_DROP.baseline))
    with pytest.raises(VerificationError):
        verify_breakdown(OVERVIEW, other)


def test_funnel_must_start_from_the_overview_sessions() -> None:
    with pytest.raises(VerificationError):
        verify_funnel(replace(OVERVIEW, focus=replace(OVERVIEW.focus, sessions=1)), FUNNEL)


def test_valid_citations_pass() -> None:
    check(
        claim("C1", source_id="E1", row_key="sessions", field=RowField.DELTA),
        claim("C2", source_id="E2", row_key="desktop", field=RowField.REVENUE_USD_DELTA),
        claim("C3", source_id="E3", row_key="checked_out", field=RowField.STEP_RATE_CHANGE_PP),
        claim("C4", source_id="D1"),
        claim("C5", source_id="E2"),
    )


@pytest.mark.parametrize(
    "ref",
    [
        {"source_id": "E9"},
        {"source_id": "E1", "row_key": "orders"},
        {"source_id": "E2", "row_key": "smart tv"},
        {"source_id": "E1", "row_key": "sessions", "field": RowField.REVENUE_USD_DELTA},
        {"source_id": "E3", "row_key": "started", "field": RowField.STEP_RATE_CHANGE_PP},
        {"source_id": "D1", "row_key": "sessions"},
        {"source_id": "E1", "field": RowField.DELTA},
    ],
    ids=[
        "unknown-source",
        "unknown-metric",
        "unknown-bucket",
        "field-of-another-row-kind",
        "empty-field",
        "row-on-a-document",
        "field-without-row",
    ],
)
def test_unresolvable_citations_are_rejected(ref: dict[str, object]) -> None:
    with pytest.raises(CitationError):
        check(claim(**ref))


def test_duplicate_claim_ids_are_rejected() -> None:
    with pytest.raises(CitationError):
        check(claim("C1", source_id="E1"), claim("C1", source_id="E2"))
