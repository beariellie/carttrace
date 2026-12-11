"""The preset questions and every analytical outcome through the real API, fully offline."""

import socket
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from investigator.analytics.contracts import (
    QueryBudget,
    QueryBudgetError,
    QueryFailedError,
    QueryTimeoutError,
)
from investigator.api import RequestGate, create_app
from investigator.catalog import EXAMPLES
from investigator.config import DEFAULT_KB_DIR
from investigator.domain import ComparisonWindows, Mode
from investigator.drilldown import RuleDrillDown
from investigator.fixture import FixturePlanner, FixtureWarehouse
from investigator.graph import Investigator
from investigator.retrieval import KeywordRetriever, canonical_cards, load_corpus

CHUNKS = load_corpus(DEFAULT_KB_DIR)

HOLIDAY = {"start": "2020-12-21", "end": "2020-12-27"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any attempt to open a socket fails the test: fixture mode must stay offline."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("fixture mode tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def investigate(client: TestClient, body: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/v1/investigations", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def assert_citations_resolve(body: dict[str, Any]) -> None:
    """What a client can check: every reference points at evidence or a source it received."""
    rows = {
        (item["id"], row.get("metric") or row.get("bucket") or row.get("stage")): row
        for item in body["evidence"]
        for row in item["rows"]
    }
    known = {item["id"] for item in body["evidence"]} | {source["id"] for source in body["sources"]}
    for claim in body["claims"]:
        for ref in claim["refs"]:
            assert ref["source_id"] in known
            if ref.get("row_key"):
                row = rows[(ref["source_id"], ref["row_key"])]
                if ref.get("field"):
                    assert row[ref["field"]] is not None


EXPECTED_EXAMPLES = {
    "holiday_drop": ("complete", "compare", ["overview", "breakdown", "breakdown"], 3),
    "holiday_funnel": ("complete", "funnel", ["overview", "funnel"], 2),
    "session_definition": ("complete", "definition", [], 0),
}


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda example: example.id)
def test_every_preset_question_is_answered_offline(client: TestClient, example) -> None:
    body = investigate(client, example.model_dump(mode="json", exclude={"id"}))
    status, intent, kinds, tool_calls = EXPECTED_EXAMPLES[example.id]
    assert (body["status"], body["intent"]) == (status, intent)
    assert [item["kind"] for item in body["evidence"]] == kinds
    assert body["execution"]["tool_calls"] == tool_calls
    assert body["mode"] == "fixture"
    assert body["warnings"][0]["code"] == "synthetic_fixture"
    assert body["claims"] and body["answer"]
    assert_citations_resolve(body)
    UUID(body["request_id"])


def test_holiday_drill_down_serialises_amounts_as_decimal_strings(client: TestClient) -> None:
    body = investigate(client, {"question": EXAMPLES[0].question, "focus": HOLIDAY})
    desktop = body["evidence"][1]["rows"][0]
    assert desktop["bucket"] == "desktop"
    assert desktop["revenue_usd_delta"] == "-20459.75"
    assert desktop["purchase_events_delta"] == -270
    stages = [(stage["name"], stage["detail"]) for stage in body["execution"]["stages"]]
    assert ("decide", "stopped: both dimensions run") in stages


def test_funnel_rows_carry_rates_and_quality(client: TestClient) -> None:
    body = investigate(client, {"question": EXAMPLES[1].question, "focus": HOLIDAY})
    funnel = body["evidence"][1]
    assert [row["stage"] for row in funnel["rows"]] == [
        "started",
        "viewed",
        "carted",
        "checked_out",
        "purchased",
    ]
    assert funnel["rows"][3]["step_rate_change_pp"] == "-5.58"
    assert funnel["quality"]["purchase_sessions_skipping_stage"] == {"focus": 95, "baseline": 230}


def test_named_device_breakdown(client: TestClient) -> None:
    body = investigate(
        client, {"question": "How did revenue change?", "focus": HOLIDAY, "breakdown": "device"}
    )
    assert [item["kind"] for item in body["evidence"]] == ["overview", "breakdown"]
    assert body["evidence"][1]["dimension"] == "device"
    assert_citations_resolve(body)


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"question": "List the customer IDs who bought"}, "unsupported"),
        ({"question": "Prove the campaign caused the drop", "focus": HOLIDAY}, "unsupported"),
        ({"question": "How did revenue change yesterday?"}, "needs_clarification"),
        (
            {
                "question": "How did revenue change?",
                "focus": {"start": "2021-01-30", "end": "2021-02-05"},
            },
            "needs_clarification",
        ),
        (
            {
                "question": "How did revenue change?",
                "focus": {"start": "2021-01-08", "end": "2021-01-14"},
            },
            "insufficient_data",
        ),
    ],
)
def test_other_outcomes_run_no_analysis(client: TestClient, body: dict, status: str) -> None:
    result = investigate(client, body)
    assert result["status"] == status
    assert result["claims"] == [] and result["evidence"] == []


def test_catalog_lists_coverage_metrics_dimensions_and_examples(client: TestClient) -> None:
    response = client.get("/v1/catalog")
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "fixture"
    assert body["coverage"] == {"start": "2020-11-01", "end": "2021-01-31"}
    assert body["max_focus_days"] == 31
    assert [metric["id"] for metric in body["metrics"]] == [
        "purchase_revenue_usd",
        "purchase_events",
        "sessions",
    ]
    medium = body["dimensions"][1]
    assert medium["label"] == "First-user acquisition medium"
    assert medium["buckets"][-2:] == ["unknown", "other"]
    assert [example["id"] for example in body["examples"]] == [e.id for e in EXAMPLES]
    assert "sessions" in body["definition_topics"]


def test_readiness_reports_the_mode(client: TestClient) -> None:
    ready = client.get("/readyz").json()
    assert (ready["status"], ready["mode"]) == ("ready", "fixture")


def test_starts_beyond_the_rate_limit_are_429() -> None:
    client = TestClient(create_app(gate=RequestGate(max_starts_per_minute=1)))
    body = {"question": "What counts as a session?"}
    assert client.post("/v1/investigations", json=body).status_code == 200
    response = client.post("/v1/investigations", json=body)
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"


def test_gate_admits_two_concurrent_investigations() -> None:
    gate = RequestGate()
    with gate.admit(), gate.admit(), pytest.raises(Exception) as refused, gate.admit():
        pass
    assert getattr(refused.value, "status_code", None) == 429
    with gate.admit():  # slots free again after the first two finish
        pass


def test_rate_window_slides() -> None:
    now = [0.0]
    gate = RequestGate(max_starts_per_minute=1, clock=lambda: now[0])
    with gate.admit():
        pass
    now[0] = 60.0
    with gate.admit():
        pass


class FailingWarehouse(FixtureWarehouse):
    def __init__(self, error: Exception) -> None:
        self.error = error

    def get_overview(self, windows: ComparisonWindows, budget: QueryBudget):
        raise self.error


@pytest.mark.parametrize(
    ("error", "status_code", "code"),
    [
        (QueryBudgetError("estimate 9 GiB"), 503, "budget_exhausted"),
        (QueryFailedError("backend 500 at host x"), 503, "warehouse_unavailable"),
        (QueryTimeoutError("job abc timed out"), 504, "deadline_exceeded"),
    ],
)
def test_primary_warehouse_failures_map_to_redacted_errors(
    error: Exception, status_code: int, code: str
) -> None:
    investigator = Investigator(
        FixturePlanner(),
        FailingWarehouse(error),
        RuleDrillDown(),
        KeywordRetriever(CHUNKS),
        canonical_cards(CHUNKS),
        Mode.FIXTURE,
    )
    client = TestClient(create_app(investigator))
    body = {"question": "How did revenue change?", "focus": HOLIDAY}
    response = client.post("/v1/investigations", json=body)
    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code
    assert str(error) not in response.text
