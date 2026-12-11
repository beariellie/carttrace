"""Turn verified evidence into cited sentences, warnings and the answer text (spec §5.5).

Every number in a sentence comes from an evidence row, and every sentence cites that row.
The model never writes a number.
"""

from dataclasses import dataclass
from decimal import Decimal

from investigator.analytics.contracts import OverviewResult, OverviewTotals
from investigator.analytics.metrics import Amount, relative_change_pct
from investigator.catalog import METRIC_LABELS, STAGE_LABELS
from investigator.contracts import (
    BreakdownEvidence,
    BreakdownRow,
    Claim,
    FunnelEvidence,
    FunnelRow,
    OverviewEvidence,
    OverviewRow,
    Ref,
    ResponseWarning,
    RowField,
    Source,
    Unit,
    WarningCode,
)
from investigator.domain import (
    Breakdown,
    ComparisonWindows,
    DefinitionTopic,
    FunnelStage,
    MetricId,
)
from investigator.evidence import step_rate_pct
from investigator.retrieval import TOP_K, TOPIC_TAGS, Chunk, ChunkKind

# Spec §3: a step-rate comparison needs at least 20 sessions at the previous stage in both
# periods before it can be called the largest decline.
MIN_STEP_DENOMINATOR = 20
# Finding F3 in docs/dataset-validation.md.
SKIPPED_ADD_TO_CART_SHARE = "about 42%"


@dataclass(frozen=True)
class Draft:
    """A sentence and its citations, before claims are numbered."""

    text: str
    refs: tuple[Ref, ...]


def number_claims(drafts: list[Draft]) -> list[Claim]:
    return [
        Claim(claim_id=f"C{number}", text=draft.text, refs=list(draft.refs))
        for number, draft in enumerate(drafts, start=1)
    ]


def answer_text(windows: ComparisonWindows | None, claims: list[Claim]) -> str:
    parts = [describe_windows(windows)] if windows else []
    return " ".join([*parts, *(claim.text for claim in claims)])


def describe_windows(windows: ComparisonWindows) -> str:
    focus, baseline = windows.focus, windows.baseline
    return (
        f"Focus {focus.start} to {focus.end} compared with baseline "
        f"{baseline.start} to {baseline.end} (GA4 export dates, UTC)."
    )


def overview_claims(evidence: OverviewEvidence, revenue_complete: bool) -> list[Draft]:
    """One sentence per metric, each citing the row and field its number comes from."""
    drafts = []
    missing = evidence.quality.missing_revenue_rows
    for row in evidence.rows:
        label = METRIC_LABELS[row.metric]
        partial = row.metric is MetricId.PURCHASE_REVENUE_USD and not revenue_complete
        if partial:
            # Lead with what the figure is: recorded amounts, with the gaps beside it. The
            # missing dollars are unknown, so the sentence makes no claim about them.
            label = (
                f"Recorded purchase revenue (leaving out {missing.focus:,} focus and "
                f"{missing.baseline:,} baseline purchases with no amount)"
            )
        text = _change_sentence(label, row.focus, row.baseline, row.unit)
        field = RowField.DELTA if row.delta is not None else None
        drafts.append(Draft(text, (Ref(source_id=evidence.id, row_key=row.metric, field=field),)))
    return drafts


def breakdown_claims(
    evidence: BreakdownEvidence,
    overview: OverviewEvidence,
    asked_metric: MetricId | None = None,
    asked_bucket: str | None = None,
) -> list[Draft]:
    """Report the bucket the question named, then the bucket that moved the most.

    Buckets are ranked on the metric the question asked about: purchase events when it asked
    about purchases, otherwise revenue when every amount is present, otherwise events.
    """
    by_revenue = _revenue_comparable(evidence, overview) and (
        asked_metric is not MetricId.PURCHASE_EVENTS
    )
    metric = MetricId.PURCHASE_REVENUE_USD if by_revenue else MetricId.PURCHASE_EVENTS
    label = evidence.label[0].lower() + evidence.label[1:]
    drafts = []
    named = next((row for row in evidence.rows if row.bucket == asked_bucket), None)
    if named is not None:
        drafts.append(_bucket_claim(evidence, named, by_revenue, f"By {label}, {named.bucket}:"))
    overall = _overview_row(overview, metric).delta
    if not overall:
        text = f"{METRIC_LABELS[metric]} did not change overall, so no {label} is highlighted."
        return [*drafts, Draft(text, (Ref(source_id=evidence.id),))]
    movers = [row for row in evidence.rows if _same_sign(_bucket_delta(row, by_revenue), overall)]
    if not movers:
        text = f"No {label} moved in the same direction as the overall change."
        return [*drafts, Draft(text, (Ref(source_id=evidence.id),))]
    # max() keeps the first of equal values, so ties fall back to the fixed bucket order.
    top = max(movers, key=lambda row: abs(_bucket_delta(row, by_revenue)))
    if top is named:
        return drafts
    lead = f"By {label}, {top.bucket} moved the most:"
    return [*drafts, _bucket_claim(evidence, top, by_revenue, lead)]


def _bucket_claim(
    evidence: BreakdownEvidence, row: BreakdownRow, by_revenue: bool, lead: str
) -> Draft:
    metric = MetricId.PURCHASE_REVENUE_USD if by_revenue else MetricId.PURCHASE_EVENTS
    focus, baseline, unit, field = _bucket_values(row, by_revenue)
    change = _change_sentence(METRIC_LABELS[metric].lower(), focus, baseline, unit)
    return Draft(f"{lead} {change}", (Ref(source_id=evidence.id, row_key=row.bucket, field=field),))


def _revenue_comparable(evidence: BreakdownEvidence, overview: OverviewEvidence) -> bool:
    missing = evidence.quality.missing_revenue_rows
    return (
        _overview_row(overview, MetricId.PURCHASE_REVENUE_USD).delta is not None
        and missing.focus == 0
        and missing.baseline == 0
    )


def _overview_row(evidence: OverviewEvidence, metric: MetricId) -> OverviewRow:
    return next(row for row in evidence.rows if row.metric is metric)


def _bucket_delta(row: BreakdownRow, by_revenue: bool) -> Amount:
    if not by_revenue:
        return row.purchase_events_delta
    assert row.revenue_usd_delta is not None  # revenue is compared only with no missing amounts
    return row.revenue_usd_delta


def _bucket_values(
    row: BreakdownRow, by_revenue: bool
) -> tuple[Amount | None, Amount | None, Unit, RowField]:
    if by_revenue:
        return row.revenue_usd_focus, row.revenue_usd_baseline, Unit.USD, RowField.REVENUE_USD_DELTA
    return (
        row.purchase_events_focus,
        row.purchase_events_baseline,
        Unit.COUNT,
        RowField.PURCHASE_EVENTS_DELTA,
    )


def _same_sign(value: Amount, reference: Amount) -> bool:
    return value != 0 and (value > 0) == (reference > 0)


def funnel_claims(evidence: FunnelEvidence, abandonment: bool = False) -> list[Draft]:
    rows = {row.stage: row for row in evidence.rows}
    started, purchased = rows[FunnelStage.STARTED], rows[FunnelStage.PURCHASED]
    drafts = [
        Draft(
            _change_sentence("Sessions that started", started.focus, started.baseline, Unit.COUNT),
            (Ref(source_id=evidence.id, row_key=started.stage, field=RowField.DELTA),),
        )
    ]
    if abandonment:
        drafts.append(_abandonment_claim(evidence))
    if purchased.cumulative_rate_change_pp is not None:
        drafts.append(_completion_claim(evidence.id, purchased))
    drafts.append(_largest_decline_claim(evidence))
    return drafts


def _abandonment_claim(evidence: FunnelEvidence) -> Draft:
    """Checkout abandonment is the share of checkout sessions that did not go on to purchase."""
    index = len(evidence.rows) - 1  # the purchase stage; its step rate starts from checkout
    purchased = evidence.rows[index]
    if index not in comparable_steps(evidence) or purchased.step_rate_change_pp is None:
        text = (
            "Checkout abandonment is not compared: fewer than "
            f"{MIN_STEP_DENOMINATOR} sessions reached checkout in one of the periods."
        )
        return Draft(text, (Ref(source_id=evidence.id),))
    assert purchased.focus_step_rate_pct is not None
    assert purchased.baseline_step_rate_pct is not None
    change = purchased.step_rate_change_pp
    direction = "rose" if change < 0 else "fell" if change > 0 else "did not change"
    text = (
        f"Of sessions that reached checkout, {purchased.focus_step_rate_pct}% went on to "
        f"purchase, {_pp_change(change)} from {purchased.baseline_step_rate_pct}%. Checkout "
        f"abandonment therefore {direction}: {100 - purchased.focus_step_rate_pct}% of "
        f"checkout sessions did not purchase, against {100 - purchased.baseline_step_rate_pct}% "
        "before."
    )
    ref = Ref(source_id=evidence.id, row_key=purchased.stage, field=RowField.STEP_RATE_CHANGE_PP)
    return Draft(text, (ref,))


def _completion_claim(evidence_id: str, purchased: FunnelRow) -> Draft:
    change = purchased.cumulative_rate_change_pp
    assert change is not None
    text = (
        f"{purchased.focus_cumulative_rate_pct}% of started sessions completed the ordered "
        f"funnel, {_pp_change(change)} from {purchased.baseline_cumulative_rate_pct}%."
    )
    ref = Ref(
        source_id=evidence_id, row_key=purchased.stage, field=RowField.CUMULATIVE_RATE_CHANGE_PP
    )
    return Draft(text, (ref,))


def _largest_decline_claim(evidence: FunnelEvidence) -> Draft:
    focus = tuple(row.focus for row in evidence.rows)
    baseline = tuple(row.baseline for row in evidence.rows)
    declines = []
    for index in comparable_steps(evidence):
        focus_rate, baseline_rate = step_rate_pct(focus, index), step_rate_pct(baseline, index)
        if focus_rate is not None and baseline_rate is not None and focus_rate < baseline_rate:
            declines.append((focus_rate - baseline_rate, index))
    if not declines:
        text = (
            "No step rate declined among steps with at least "
            f"{MIN_STEP_DENOMINATOR} sessions at the previous step in both periods."
        )
        return Draft(text, (Ref(source_id=evidence.id),))
    _, index = min(declines)  # most negative; ties keep the earlier stage
    row, previous = evidence.rows[index], evidence.rows[index - 1]
    assert row.step_rate_change_pp is not None
    text = (
        f"The largest step-rate decline was at {STAGE_LABELS[row.stage]}: "
        f"{row.focus_step_rate_pct}% of sessions that reached {STAGE_LABELS[previous.stage]} "
        f"went on to {STAGE_LABELS[row.stage]}, {_pp_change(row.step_rate_change_pp)} from "
        f"{row.baseline_step_rate_pct}%."
    )
    ref = Ref(source_id=evidence.id, row_key=row.stage, field=RowField.STEP_RATE_CHANGE_PP)
    return Draft(text, (ref,))


def comparable_steps(evidence: FunnelEvidence) -> list[int]:
    """Stage indexes whose previous stage has enough sessions in both periods."""
    rows = evidence.rows
    return [
        index
        for index in range(1, len(rows))
        if min(rows[index - 1].focus, rows[index - 1].baseline) >= MIN_STEP_DENOMINATOR
    ]


def chunk_sources(chunks: tuple[Chunk, ...]) -> list[Source]:
    """Curated chunks as response sources D1, D2, … in retrieval order."""
    return [
        Source(
            id=f"D{number}",
            kind="document",
            title=_chunk_title(chunk),
            url=chunk.source_url,
            chunk_id=chunk.chunk_id,
            reviewed=chunk.reviewed,
        )
        for number, chunk in enumerate(chunks, start=1)
    ]


def _chunk_title(chunk: Chunk) -> str:
    if chunk.kind is ChunkKind.PROJECT_DEFINITION:
        return f"Project definition: {chunk.title}"
    return f"Google reference: {chunk.title}"


def definition_chunks(
    topic: DefinitionTopic, card: Chunk, chunks: tuple[Chunk, ...]
) -> tuple[Chunk, ...]:
    """The canonical card first, then the retrieved Google references on the same topic."""
    supporting = tuple(
        chunk
        for chunk in chunks
        if chunk.kind is ChunkKind.GOOGLE_REFERENCE and TOPIC_TAGS[topic] in chunk.tags
    )
    return (card, *supporting)[:TOP_K]


def definition_claims(card: Chunk, sources: list[Source]) -> list[Draft]:
    """The canonical card's text, citing every chosen definition source."""
    refs = tuple(Ref(source_id=source.id) for source in sources)
    return [Draft(f"{card.title}: {card.body}", refs)]


def retrieval_degraded() -> ResponseWarning:
    return ResponseWarning(
        code=WarningCode.RETRIEVAL_DEGRADED,
        message=(
            "The methodology search was unavailable, so documents come from the bundled "
            "keyword search."
        ),
    )


def _change_sentence(label: str, focus: Amount | None, baseline: Amount | None, unit: Unit) -> str:
    if focus is None or baseline is None:
        return f"{label} cannot be compared because every amount is missing in a period."
    change = focus - baseline
    if change == 0:
        return f"{label} stayed at {_format(focus, unit)}."
    direction = "rose" if change > 0 else "fell"
    pct = relative_change_pct(focus, baseline)  # unrounded, so display rounding happens once
    pct_text = "" if pct is None else f" ({abs(pct):.1f}%)"
    return (
        f"{label} {direction} by {_format(abs(change), unit)}{pct_text}, "
        f"from {_format(baseline, unit)} to {_format(focus, unit)}."
    )


def _pp_change(change: Decimal) -> str:
    if change == 0:
        return "unchanged"
    direction = "up" if change > 0 else "down"
    return f"{direction} {abs(change)} percentage points"


def _format(value: Amount, unit: Unit) -> str:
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


def breakdown_warnings(evidence: BreakdownEvidence) -> list[ResponseWarning]:
    if evidence.dimension is not Breakdown.FIRST_USER_MEDIUM:
        return []
    return [
        ResponseWarning(
            code=WarningCode.ATTRIBUTION_SCOPE,
            message=(
                "First-user acquisition medium describes how each purchaser was first "
                "acquired, not where the session or the last click came from."
            ),
        )
    ]


def breakdown_unavailable(label: str, reason: str) -> ResponseWarning:
    return ResponseWarning(
        code=WarningCode.BREAKDOWN_UNAVAILABLE,
        message=f"The {label.lower()} breakdown is not included: {reason}",
    )


def drill_down_deadline() -> ResponseWarning:
    return ResponseWarning(
        code=WarningCode.DEADLINE_REACHED,
        message=(
            "The request's time limit ended the search for what drove the change, so not "
            "every breakdown ran. The figures shown are complete for what did run."
        ),
    )


def sessions_by_segment_unavailable(label: str) -> ResponseWarning:
    return ResponseWarning(
        code=WarningCode.BREAKDOWN_METRIC_UNAVAILABLE,
        message=(
            f"Sessions by {label.lower()} are not available: breakdowns count purchase rows, "
            "so no breakdown query was run. The overall session change is reported above."
        ),
    )


def funnel_unavailable(reason: str) -> ResponseWarning:
    return ResponseWarning(
        code=WarningCode.FUNNEL_UNAVAILABLE,
        message=(
            "The funnel comparison you asked for could not be completed, so this answer gives "
            f"the overview only and makes no claim about funnel stages: {reason}"
        ),
    )


def funnel_warnings(evidence: FunnelEvidence) -> list[ResponseWarning]:
    skipping = evidence.quality.purchase_sessions_skipping_stage
    warnings = [
        ResponseWarning(
            code=WarningCode.FUNNEL_RULES,
            message=(
                "Strict ordered funnel: each step must come strictly after the previous one in "
                "the same session and period. Steps with the same timestamp, or outside the "
                "period, do not count."
            ),
        ),
        ResponseWarning(
            code=WarningCode.PURCHASE_SESSIONS_SKIPPING_STAGE,
            message=(
                f"{skipping.focus} focus and {skipping.baseline} baseline sessions bought "
                "without completing every earlier step, so the funnel undercounts purchasers. "
                f"In this sample {SKIPPED_ADD_TO_CART_SHARE} of purchasing sessions have no "
                "add-to-cart before the purchase."
            ),
        ),
    ]
    low_volume = [
        STAGE_LABELS[evidence.rows[index].stage]
        for index in range(1, len(evidence.rows))
        if index not in comparable_steps(evidence)
    ]
    if low_volume:
        warnings.append(
            ResponseWarning(
                code=WarningCode.LOW_VOLUME_FUNNEL,
                message=(
                    f"Too few sessions to compare step rates for: {', '.join(low_volume)} "
                    f"(fewer than {MIN_STEP_DENOMINATOR} at the previous step in a period)."
                ),
            )
        )
    return warnings
