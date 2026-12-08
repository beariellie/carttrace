"""Turn verified analytics results into evidence rows, and check results and citations.

Evidence rows hold exact values. Rounding happens only where a row stores a percentage,
and those are always computed from unrounded counts and amounts first.
"""

from decimal import Decimal

from investigator.analytics.contracts import (
    BreakdownResult,
    BucketTotals,
    FunnelResult,
    OverviewResult,
    Period,
)
from investigator.analytics.metrics import Amount, delta, relative_change_pct
from investigator.catalog import DIMENSION_LABELS
from investigator.contracts import (
    BreakdownEvidence,
    BreakdownQuality,
    BreakdownRow,
    Claim,
    Evidence,
    FunnelEvidence,
    FunnelQuality,
    FunnelRow,
    OverviewEvidence,
    OverviewQuality,
    OverviewRow,
    PeriodCounts,
    Source,
    Unit,
)
from investigator.domain import FunnelStage, MetricId

# Percentages are serialised to 0.01; they are computed unrounded first.
PCT_PLACES = Decimal("0.01")
HUNDRED = Decimal(100)

type Row = OverviewRow | BreakdownRow | FunnelRow


class CitationError(ValueError):
    """A claim points at evidence that this request did not produce."""


class VerificationError(ValueError):
    """A result disagrees with the rest of this request's verified evidence."""


def overview_evidence(result: OverviewResult, evidence_id: str) -> OverviewEvidence:
    focus, baseline = result.focus, result.baseline
    rows = [
        _overview_row(
            MetricId.PURCHASE_REVENUE_USD,
            Unit.USD,
            focus.purchase_revenue_usd,
            baseline.purchase_revenue_usd,
        ),
        _overview_row(
            MetricId.PURCHASE_EVENTS, Unit.COUNT, focus.purchase_events, baseline.purchase_events
        ),
        _overview_row(MetricId.SESSIONS, Unit.COUNT, focus.sessions, baseline.sessions),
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


def _overview_row(
    metric: MetricId, unit: Unit, focus: Amount | None, baseline: Amount | None
) -> OverviewRow:
    return OverviewRow(
        metric=metric,
        unit=unit,
        focus=focus,
        baseline=baseline,
        delta=delta(focus, baseline),
        relative_change_pct=_rounded(relative_change_pct(focus, baseline)),
    )


def breakdown_evidence(result: BreakdownResult, evidence_id: str) -> BreakdownEvidence:
    pairs = list(zip(result.focus, result.baseline, strict=True))
    quality = BreakdownQuality(
        missing_revenue_rows=PeriodCounts(
            focus=sum(bucket.missing_revenue_rows for bucket in result.focus),
            baseline=sum(bucket.missing_revenue_rows for bucket in result.baseline),
        )
    )
    return BreakdownEvidence(
        id=evidence_id,
        template_version=result.template_version,
        dimension=result.dimension,
        label=DIMENSION_LABELS[result.dimension],
        rows=[_bucket_row(focus, baseline) for focus, baseline in pairs],
        quality=quality,
    )


def _bucket_row(focus: BucketTotals, baseline: BucketTotals) -> BreakdownRow:
    revenue_delta = delta(focus.purchase_revenue_usd, baseline.purchase_revenue_usd)
    return BreakdownRow(
        bucket=focus.bucket,
        purchase_events_focus=focus.purchase_events,
        purchase_events_baseline=baseline.purchase_events,
        purchase_events_delta=focus.purchase_events - baseline.purchase_events,
        revenue_usd_focus=focus.purchase_revenue_usd,
        revenue_usd_baseline=baseline.purchase_revenue_usd,
        revenue_usd_delta=None if revenue_delta is None else Decimal(revenue_delta),
    )


def funnel_evidence(result: FunnelResult, evidence_id: str) -> FunnelEvidence:
    focus, baseline = result.focus, result.baseline
    rows = [
        _stage_row(stage, index, focus.stages, baseline.stages)
        for index, stage in enumerate(FunnelStage)
    ]
    quality = FunnelQuality(
        purchase_sessions_skipping_stage=PeriodCounts(
            focus=focus.purchase_sessions_skipping_stage,
            baseline=baseline.purchase_sessions_skipping_stage,
        ),
        invalid_key_events=PeriodCounts(
            focus=focus.invalid_key_events, baseline=baseline.invalid_key_events
        ),
    )
    return FunnelEvidence(
        id=evidence_id, template_version=result.template_version, rows=rows, quality=quality
    )


def step_rate_pct(stages: tuple[int, ...], index: int) -> Decimal | None:
    """Unrounded share of the previous stage that reached this one; None for the first stage."""
    return None if index == 0 else _rate(stages[index], stages[index - 1])


def _stage_row(
    stage: FunnelStage, index: int, focus: tuple[int, ...], baseline: tuple[int, ...]
) -> FunnelRow:
    focus_step, baseline_step = step_rate_pct(focus, index), step_rate_pct(baseline, index)
    focus_total, baseline_total = _rate(focus[index], focus[0]), _rate(baseline[index], baseline[0])
    return FunnelRow(
        stage=stage,
        focus=focus[index],
        baseline=baseline[index],
        delta=focus[index] - baseline[index],
        focus_step_rate_pct=_rounded(focus_step),
        baseline_step_rate_pct=_rounded(baseline_step),
        step_rate_change_pp=_rounded(_difference(focus_step, baseline_step)),
        focus_cumulative_rate_pct=_rounded(focus_total),
        baseline_cumulative_rate_pct=_rounded(baseline_total),
        cumulative_rate_change_pp=_rounded(_difference(focus_total, baseline_total)),
    )


def _rate(count: int, denominator: int) -> Decimal | None:
    return None if denominator == 0 else HUNDRED * count / denominator


def _difference(focus: Decimal | None, baseline: Decimal | None) -> Decimal | None:
    return None if focus is None or baseline is None else focus - baseline


def _rounded(value: Decimal | None) -> Decimal | None:
    return None if value is None else value.quantize(PCT_PLACES)


def verify_breakdown(overview: OverviewResult, breakdown: BreakdownResult) -> None:
    """Buckets must cover the same periods and add up to the overview's totals exactly."""
    if breakdown.windows != overview.windows:
        raise VerificationError("the breakdown covers different periods than the overview")
    for period in Period:
        buckets: tuple[BucketTotals, ...] = getattr(breakdown, period)
        totals = getattr(overview, period)
        sums = (
            sum(bucket.purchase_events for bucket in buckets),
            sum((bucket.recorded_revenue_usd for bucket in buckets), Decimal(0)),
            sum(bucket.missing_revenue_rows for bucket in buckets),
        )
        expected = (
            totals.purchase_events,
            totals.recorded_revenue_usd,
            totals.missing_revenue_rows,
        )
        if sums != expected:
            raise VerificationError(f"the {period} buckets do not add up to the overview")


def verify_funnel(overview: OverviewResult, funnel: FunnelResult) -> None:
    """The funnel must cover the same periods and start from the overview's sessions."""
    if funnel.windows != overview.windows:
        raise VerificationError("the funnel covers different periods than the overview")
    for period in Period:
        if getattr(funnel, period).started != getattr(overview, period).sessions:
            raise VerificationError(f"{period} funnel starts differ from the overview sessions")


def verify_citations(claims: list[Claim], evidence: list[Evidence], sources: list[Source]) -> None:
    """Every reference must resolve to this request's evidence or sources, down to a value."""
    rows = {(item.id, row_key(row)): row for item in evidence for row in item.rows}
    known = {item.id for item in evidence} | {source.id for source in sources}
    claim_ids = [claim.claim_id for claim in claims]
    if len(set(claim_ids)) != len(claim_ids):
        raise CitationError("claim IDs must be unique")
    for claim in claims:
        for ref in claim.refs:
            if ref.source_id not in known:
                raise CitationError(f"{claim.claim_id} cites unknown source {ref.source_id}")
            if ref.row_key is None:
                if ref.field is not None:
                    raise CitationError(f"{claim.claim_id} cites a field without a row")
                continue
            row = rows.get((ref.source_id, ref.row_key))
            if row is None:
                raise CitationError(f"{claim.claim_id} cites unknown row {ref.row_key}")
            if ref.field is None:
                continue
            if ref.field.value not in type(row).model_fields:
                raise CitationError(f"{claim.claim_id} cites {ref.field.value}, not in its row")
            if getattr(row, ref.field.value) is None:
                raise CitationError(f"{claim.claim_id} cites an empty {ref.field.value}")


def row_key(row: Row) -> str:
    match row:
        case OverviewRow():
            return row.metric.value
        case BreakdownRow():
            return row.bucket
        case FunnelRow():
            return row.stage.value
