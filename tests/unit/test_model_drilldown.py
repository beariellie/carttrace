import json

from model_doubles import ScriptedModel

from investigator.analytics.contracts import QueryBudget
from investigator.domain import Breakdown, DrillDownChoice, DrillDownReason
from investigator.drilldown import DrillDownContext, ModelDrillDown, decision_prompt
from investigator.evidence import breakdown_evidence, overview_evidence
from investigator.fixture import HOLIDAY_DROP, FixtureWarehouse
from investigator.models import ModelUnavailableError

WAREHOUSE = FixtureWarehouse()
OVERVIEW = overview_evidence(
    WAREHOUSE.get_overview(HOLIDAY_DROP, QueryBudget.starting_now(60.0)), "E1"
)
DEVICE = breakdown_evidence(
    WAREHOUSE.get_breakdown(HOLIDAY_DROP, Breakdown.DEVICE, QueryBudget.starting_now(60.0)), "E2"
)
FIRST = DrillDownContext(OVERVIEW, (), (Breakdown.DEVICE, Breakdown.FIRST_USER_MEDIUM))
SECOND = DrillDownContext(OVERVIEW, (DEVICE,), (Breakdown.FIRST_USER_MEDIUM,))


def reply(choice: str, reason: str) -> str:
    return json.dumps({"choice": choice, "reason": reason})


def test_the_model_choice_is_used() -> None:
    model = ScriptedModel(reply("first_user_medium", "material_change"))
    decision, trace = ModelDrillDown(model).decide_with_trace(FIRST)
    assert decision.choice is DrillDownChoice.FIRST_USER_MEDIUM and not decision.fallback
    assert trace.attempts == 1


def test_the_schema_offers_only_remaining_dimensions_and_done() -> None:
    model = ScriptedModel(reply("done", "enough_evidence"))
    ModelDrillDown(model).decide(SECOND)
    assert model.calls[0]["schema"]["properties"]["choice"]["enum"] == [
        "first_user_medium",
        "done",
    ]


def test_a_repeated_dimension_is_repaired_once() -> None:
    model = ScriptedModel(
        reply("device", "material_change"), reply("first_user_medium", "remaining_dimension")
    )
    decision, trace = ModelDrillDown(model).decide_with_trace(SECOND)
    assert decision.choice is DrillDownChoice.FIRST_USER_MEDIUM and trace.repaired


def test_two_bad_replies_fall_back_to_the_rule_decider() -> None:
    model = ScriptedModel("nope", reply("device", "material_change"))
    decision, _ = ModelDrillDown(model).decide_with_trace(SECOND)
    assert decision.fallback
    assert (decision.choice, decision.reason) == (
        DrillDownChoice.FIRST_USER_MEDIUM,
        DrillDownReason.REMAINING_DIMENSION,
    )


def test_an_unreachable_model_falls_back_to_the_rule_decider() -> None:
    decision = ModelDrillDown(ScriptedModel(ModelUnavailableError("down"))).decide(FIRST)
    assert decision.fallback and decision.choice is DrillDownChoice.DEVICE


def test_the_prompt_holds_only_verified_aggregates() -> None:
    facts = json.loads(decision_prompt(SECOND))
    assert set(facts) == {"overview", "breakdowns_run", "remaining"}
    assert facts["remaining"] == ["first_user_medium"]
    assert facts["breakdowns_run"][0]["buckets"][0] == {
        "bucket": "desktop",
        "revenue_change_usd": "-20459.75",
        "purchase_events_change": -270,
    }
