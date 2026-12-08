"""What a drill-down decision sees, and the deterministic decider (spec §5, step 4).

A decider sees only verified aggregate evidence and the dimensions not yet run. The rule
decider serves fixture mode and is the fallback when no model is available.
"""

from dataclasses import dataclass
from decimal import Decimal

from investigator.contracts import BreakdownEvidence, OverviewEvidence
from investigator.domain import (
    Breakdown,
    DrillDownChoice,
    DrillDownDecision,
    DrillDownReason,
    MetricId,
)

# An overall move smaller than this, in percent, is not worth a breakdown.
MATERIAL_CHANGE_PCT = Decimal(10)


@dataclass(frozen=True)
class DrillDownContext:
    overview: OverviewEvidence
    breakdowns: tuple[BreakdownEvidence, ...]
    remaining: tuple[Breakdown, ...]


class RuleDrillDown:
    """Breaks a material change down by each remaining dimension in a fixed order."""

    def decide(self, context: DrillDownContext) -> DrillDownDecision:
        if not context.remaining:
            return DrillDownDecision(DrillDownChoice.DONE, DrillDownReason.ENOUGH_EVIDENCE)
        if not _material(context.overview):
            return DrillDownDecision(DrillDownChoice.DONE, DrillDownReason.NO_MATERIAL_CHANGE)
        reason = (
            DrillDownReason.REMAINING_DIMENSION
            if context.breakdowns
            else DrillDownReason.MATERIAL_CHANGE
        )
        return DrillDownDecision(DrillDownChoice(context.remaining[0]), reason)


def _material(overview: OverviewEvidence) -> bool:
    """Revenue decides when it is comparable, otherwise purchase events."""
    changes = {row.metric: row.relative_change_pct for row in overview.rows}
    change = changes[MetricId.PURCHASE_REVENUE_USD]
    if change is None:
        change = changes[MetricId.PURCHASE_EVENTS]
    return change is not None and abs(change) >= MATERIAL_CHANGE_PCT
