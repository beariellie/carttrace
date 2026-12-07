"""Turn verified analytics results into evidence rows, cited claims and warnings.

Every number in a sentence comes from an evidence row. The model never writes one.
"""

from decimal import Decimal

from investigator.analytics.contracts import OverviewResult, OverviewTotals
from investigator.analytics.metrics import Amount, delta, relative_change_pct
from investigator.contracts import (
    Claim,
    OverviewEvidence,
    OverviewQuality,
    OverviewRow,
    PeriodCounts,
    Ref,
    ResponseWarning,
    RowField,
    Source,
    Unit,
    WarningCode,
)
from investigator.domain import ComparisonWindows, MetricId

GA4_SAMPLE = Source(
    id="ga4_sample",
    kind="dataset",
    title="Google Merchandise Store GA4 export (obfuscated public sample)",
    url="https://developers.google.com/analytics/bigquery/web-ecommerce-demo-dataset",
)

# Relative changes are serialised to 0.01 pp: deltas are computed unrounded first.
PCT_PLACES = Decimal("0.01")

METRIC_LABELS = {
    MetricId.PURCHASE_REVENUE_USD: "Purchase revenue",
    MetricId.PURCHASE_EVENTS: "Purchase events",
    MetricId.SESSIONS: "Sessions",
}


class CitationError(ValueError):
    """A claim points at evidence that this request did not produce."""


def overview_evidence(result: OverviewResult, evidence_id: str) -> OverviewEvidence:
    focus, baseline = result.focus, result.baseline
    rows = [
        _row(
            MetricId.PURCHASE_REVENUE_USD,
            Unit.USD,
            focus.purchase_revenue_usd,
            baseline.purchase_revenue_usd,
        ),
        _row(MetricId.PURCHASE_EVENTS, Unit.COUNT, focus.purchase_events, baseline.purchase_events),
        _row(MetricId.SESSIONS, Unit.COUNT, focus.sessions, baseline.sessions),
    ]
    quality = OverviewQuality(
        missing_revenue_rows=PeriodCounts(
            focus=focus.missing_revenue_rows, baseline=baseline.missing_revenue_rows
        ),
        duplicate_transaction_rows=PeriodCounts(
            focus=focus.duplicate_transaction_rows, baseline=baseline.duplicate_transaction_rows
        ),
        invalid_key_starts=PeriodCounts(
            focus=focus.invalid_key_starts, baseline=baseline.invalid_key_starts
        ),
    )
    return OverviewEvidence(
        id=evidence_id, template_version=result.template_version, rows=rows, quality=quality
    )


def _row(
    metric: MetricId, unit: Unit, focus: Amount | None, baseline: Amount | None
) -> OverviewRow:
    pct = relative_change_pct(focus, baseline)
    return OverviewRow(
        metric=metric,
        unit=unit,
        focus=focus,
        baseline=baseline,
        delta=delta(focus, baseline),
        relative_change_pct=None if pct is None else pct.quantize(PCT_PLACES),
    )


def overview_claims(evidence: OverviewEvidence, revenue_complete: bool) -> list[Claim]:
    """One claim per metric, each citing the row and field its number comes from."""
    claims = []
    for number, row in enumerate(evidence.rows, start=1):
        text = _change_sentence(row)
        if row.metric is MetricId.PURCHASE_REVENUE_USD and not revenue_complete:
            text += " Some purchase amounts are missing, so this uses recorded amounts only."
        field = RowField.DELTA if row.delta is not None else None
        ref = Ref(source_id=evidence.id, row_key=row.metric, field=field)
        claims.append(Claim(claim_id=f"C{number}", text=text, refs=[ref]))
    return claims


def _change_sentence(row: OverviewRow) -> str:
    label = METRIC_LABELS[row.metric]
    if row.delta is None:
        return f"{label} cannot be compared because every amount is missing in a period."
    if row.delta == 0:
        return f"{label} stayed at {_format(row.focus, row.unit)}."
    direction = "rose" if row.delta > 0 else "fell"
    # Recompute from unrounded values: rounding the 0.01-rounded row value again could flip a digit.
    exact_pct = relative_change_pct(row.focus, row.baseline)
    pct = "" if exact_pct is None else f" ({abs(exact_pct):.1f}%)"
    return (
        f"{label} {direction} by {_format(abs(row.delta), row.unit)}{pct}, "
        f"from {_format(row.baseline, row.unit)} to {_format(row.focus, row.unit)}."
    )


def _format(value: Amount | None, unit: Unit) -> str:
    if value is None:
        return "n/a"
    return f"${value:,.2f}" if unit is Unit.USD else f"{value:,}"


def overview_warnings(result: OverviewResult) -> list[ResponseWarning]:
    warnings = []
    focus, baseline = result.focus, result.baseline
    if not (focus.revenue_complete and baseline.revenue_complete):
        warnings.append(_missing_revenue_warning(focus, baseline))
    duplicates = focus.duplicate_transaction_rows + baseline.duplicate_transaction_rows
    if duplicates:
        warnings.append(
            ResponseWarning(
                code=WarningCode.DUPLICATE_TRANSACTION_ROWS,
                message=(
                    f"{duplicates} purchase rows repeat a transaction ID already counted "
                    f"({focus.duplicate_transaction_rows} focus, "
                    f"{baseline.duplicate_transaction_rows} baseline). Purchase events and "
                    "revenue count every row, as GA4 reports do."
                ),
            )
        )
    return warnings


def _missing_revenue_warning(focus: OverviewTotals, baseline: OverviewTotals) -> ResponseWarning:
    return ResponseWarning(
        code=WarningCode.PARTIAL_REVENUE_COVERAGE,
        message=(
            f"Purchase rows without a revenue amount: {focus.missing_revenue_rows} in focus, "
            f"{baseline.missing_revenue_rows} in baseline. Revenue uses recorded amounts only."
        ),
    )


def describe_windows(windows: ComparisonWindows) -> str:
    focus, baseline = windows.focus, windows.baseline
    return (
        f"Focus {focus.start} to {focus.end} compared with baseline "
        f"{baseline.start} to {baseline.end} (GA4 export dates, UTC)."
    )


def verify_citations(claims: list[Claim], evidence: list[OverviewEvidence]) -> None:
    """Check that every reference resolves to a non-null value in this request's evidence."""
    rows = {(item.id, row.metric.value): row for item in evidence for row in item.rows}
    evidence_ids = {item.id for item in evidence}
    for claim in claims:
        for ref in claim.refs:
            if ref.source_id not in evidence_ids:
                raise CitationError(f"{claim.claim_id} cites unknown evidence {ref.source_id}")
            if ref.row_key is None:
                continue
            row = rows.get((ref.source_id, ref.row_key))
            if row is None:
                raise CitationError(f"{claim.claim_id} cites unknown row {ref.row_key}")
            if ref.field is not None and getattr(row, ref.field.value) is None:
                raise CitationError(f"{claim.claim_id} cites an empty {ref.field.value}")
