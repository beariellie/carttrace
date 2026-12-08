import json

from model_doubles import ScriptedModel

from eval import planners
from eval.planners import load_cases, run_model
from eval.runner import read_jsonl
from investigator.models import ModelUnavailableError


def test_both_case_sets_load_with_their_split() -> None:
    cases = load_cases(read_jsonl)
    splits = [case.split for case in cases]
    assert splits.count("tuning") == 24 and splits.count("held_out") == 24
    by_id = {case.id: case for case in cases}
    # The drill-down loop, not the planner, picks these breakdowns.
    assert by_id["drilldown-revenue"].expect == {"intent": "compare", "breakdown": None}
    assert by_id["compare-device-text"].expect["breakdown"] == "device"


def compare_reply() -> str:
    return json.dumps(
        {
            "intent": "compare",
            "focus_start": None,
            "focus_end": None,
            "breakdown": None,
            "topic": None,
            "limit": None,
            "clarify": None,
        }
    )


def test_plans_are_graded_field_by_field(monkeypatch) -> None:
    decisions = [
        json.dumps({"choice": "device", "reason": "material_change"}),
        json.dumps({"choice": "done", "reason": "enough_evidence"}),
    ]
    model = ScriptedModel(*[compare_reply()] * 3, *decisions)  # warm-up, two cases, decisions
    monkeypatch.setattr(planners, "build_model", lambda spec, url: model)
    by_id = {case.id: case for case in load_cases(read_jsonl)}
    cases = [by_id["compare-device-form"], by_id["compare-medium-text"]]
    run = run_model("ollama:test", cases)
    form, text = run.cases
    assert form["plan_ok"]  # the form supplies the device breakdown
    assert text["intent_ok"] and not text["plan_ok"]
    assert text["mismatches"] == ["breakdown: expected 'first_user_medium', got None"]
    assert [d["agrees"] for d in run.decisions] == [True, False]  # the rules pick medium next


def test_a_failed_warm_up_marks_every_case_unavailable(monkeypatch) -> None:
    model = ScriptedModel(ModelUnavailableError("ollama x: connection failed"))
    monkeypatch.setattr(planners, "build_model", lambda spec, url: model)
    run = run_model("ollama:x", load_cases(read_jsonl)[:3])
    assert all("connection failed" in case["outage"] for case in run.cases)
