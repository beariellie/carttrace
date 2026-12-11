import copy
from collections import Counter
from uuid import uuid4

from eval.runner import (
    ROUTE_CASES,
    check_route,
    citation_failures,
    read_jsonl,
    run_retrieval,
    run_routes,
)
from investigator.config import Settings, build_investigator
from investigator.contracts import InvestigationRequest, Ref

CASES = {case["id"]: case for case in read_jsonl(ROUTE_CASES)}


def respond(case: dict):
    investigator = build_investigator(Settings())
    return investigator.investigate(InvestigationRequest(**case["request"]), uuid4())


def test_the_case_file_has_the_specified_mix() -> None:
    assert Counter(case["category"] for case in CASES.values()) == {
        "compare": 6,
        "drilldown": 4,
        "funnel": 4,
        "definition": 4,
        "clarify": 3,
        "unsupported": 3,
    }


def test_the_fixture_route_suite_passes() -> None:
    report = run_routes()
    assert report["passed"], report["summary_markdown"]


def test_a_wrong_expected_value_is_caught() -> None:
    case = copy.deepcopy(CASES["compare-device-form"])
    case["expect"]["reference"][2]["value"] = "-32739.40"  # off by ten cents
    result = check_route(case, respond(case))
    assert not result.passed
    assert any("purchase_revenue_usd/delta" in failure for failure in result.failures)


def test_extra_warehouse_jobs_are_a_policy_failure() -> None:
    case = copy.deepcopy(CASES["drilldown-revenue"])
    case["expect"]["calls"] = ["overview"]
    result = check_route(case, respond(case))
    assert any(failure.startswith("policy") for failure in result.failures)


def test_a_broken_citation_is_caught() -> None:
    response = respond(CASES["compare-device-form"])
    claim = response.claims[0].model_copy(
        update={"refs": [Ref(source_id="E1", row_key="no_such_metric", field="delta")]}
    )
    broken = response.model_copy(update={"claims": [claim, *response.claims[1:]]})
    assert citation_failures(response) == []
    assert citation_failures(broken) == [
        "C1: E1/no_such_metric does not resolve",
        "C1: numeric claim without a row citation",
    ]


def test_the_keyword_retrieval_report_lists_every_case() -> None:
    report = run_retrieval("keyword", "hashing")
    assert len(report["cases"]) == 10
    assert report["backend"] == "keyword/tag search"


def with_claim(response, index: int, text: str):
    claims = list(response.claims)
    claims[index] = claims[index].model_copy(update={"text": text})
    return response.model_copy(update={"claims": claims})


def test_a_claim_with_the_wrong_sign_fails_even_with_a_valid_reference() -> None:
    response = respond(CASES["compare-device-form"])
    events = response.claims[1]  # cites E1 / purchase_events / delta (-440)
    assert events.refs[0].row_key == "purchase_events"
    wrong = with_claim(response, 1, "Purchase events rose by 440 (62.9%), from 700 to 260.")
    assert citation_failures(wrong) == ["C2: says 'rose' but cites -440"]


def test_a_claim_showing_another_value_fails() -> None:
    response = respond(CASES["compare-device-form"])
    wrong = with_claim(response, 1, "Purchase events rose by 900,000.")
    assert citation_failures(wrong) == [
        "C2: does not show its cited value -440",
        "C2: says 'rose' but cites -440",
    ]


def test_a_whole_row_citation_for_all_missing_revenue_passes() -> None:
    response = respond(CASES["compare-device-form"])
    claim = response.claims[0].model_copy(
        update={
            "text": "Purchase revenue cannot be compared because every amount is missing.",
            "refs": [Ref(source_id="E1", row_key="purchase_revenue_usd")],
        }
    )
    assert citation_failures(response.model_copy(update={"claims": [claim]})) == []


def test_the_documented_step_threshold_is_not_an_uncited_metric() -> None:
    response = respond(CASES["funnel-abandonment"])
    claim = response.claims[0].model_copy(
        update={
            "text": "No step rate declined among steps with at least 20 sessions at the "
            "previous step in both periods.",
            "refs": [Ref(source_id=response.evidence[-1].id)],
        }
    )
    assert citation_failures(response.model_copy(update={"claims": [claim]})) == []
