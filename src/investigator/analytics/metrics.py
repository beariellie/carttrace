"""Period-over-period arithmetic on unrounded values (spec §3)."""

from decimal import Decimal

type Amount = int | Decimal


def delta(focus: Amount | None, baseline: Amount | None) -> Amount | None:
    """Focus minus baseline, or None when either side is missing."""
    if focus is None or baseline is None:
        return None
    return focus - baseline


def relative_change_pct(focus: Amount | None, baseline: Amount | None) -> Decimal | None:
    """100 × delta / baseline. None for a missing side or a baseline that is not positive."""
    if focus is None or baseline is None or baseline <= 0:
        return None
    return Decimal(100) * (Decimal(focus) - Decimal(baseline)) / Decimal(baseline)
