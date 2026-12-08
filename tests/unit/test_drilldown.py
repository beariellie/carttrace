from dataclasses import replace

from investigator.domain import Breakdown, DrillDownChoice, DrillDownReason
from investigator.drilldown import DrillDownContext, RuleDrillDown
from investigator.evidence import breakdown_evidence, overview_evidence
from investigator.fixture import HOLIDAY_DROP, SYNTHETIC_BREAKDOWNS, SYNTHETIC_OVERVIEWS

OVERVIEW = SYNTHETIC_OVERVIEWS[HOLIDAY_DROP]
ALL = (Breakdown.DEVICE, Breakdown.FIRST_USER_MEDIUM)


def decide(overview=OVERVIEW, breakdowns=(), remaining=ALL):
    context = DrillDownContext(overview_evidence(overview, "E1"), breakdowns, remaining)
    return RuleDrillDown().decide(context)


def test_material_change_starts_with_device() -> None:
    decision = decide()
    assert decision.choice is DrillDownChoice.DEVICE
    assert decision.reason is DrillDownReason.MATERIAL_CHANGE


def test_then_the_remaining_dimension() -> None:
    device = breakdown_evidence(SYNTHETIC_BREAKDOWNS[(HOLIDAY_DROP, Breakdown.DEVICE)], "E2")
    decision = decide(breakdowns=(device,), remaining=(Breakdown.FIRST_USER_MEDIUM,))
    assert decision.choice is DrillDownChoice.FIRST_USER_MEDIUM
    assert decision.reason is DrillDownReason.REMAINING_DIMENSION


def test_small_change_is_done() -> None:
    steady = replace(OVERVIEW, focus=OVERVIEW.baseline)
    assert decide(overview=steady).reason is DrillDownReason.NO_MATERIAL_CHANGE


def test_nothing_left_is_done() -> None:
    assert decide(remaining=()).choice is DrillDownChoice.DONE
