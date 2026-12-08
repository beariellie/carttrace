from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from investigator.api import MAX_BODY_BYTES, create_app
from investigator.config import DEFAULT_KB_DIR
from investigator.contracts import InvestigationRequest
from investigator.domain import Mode, Plan
from investigator.drilldown import RuleDrillDown
from investigator.fixture import FixtureWarehouse
from investigator.graph import Investigator
from investigator.retrieval import KeywordRetriever, canonical_cards, load_corpus

CHUNKS = load_corpus(DEFAULT_KB_DIR)

HOLIDAY = {"start": "2020-12-21", "end": "2020-12-27"}


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def post(client: TestClient, body: object):
    return client.post("/v1/investigations", json=body)


def assert_error(response, status_code: int, code: str) -> None:
    assert response.status_code == status_code
    error = response.json()["error"]
    assert error["code"] == code
    UUID(error["request_id"])


def test_holiday_preset_returns_a_cited_answer(client: TestClient) -> None:
    response = post(client, {"question": "How did revenue change?", "focus": HOLIDAY})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "complete"
    assert body["mode"] == "fixture"
    revenue = body["evidence"][0]["rows"][0]
    assert revenue["focus"] == "15380.50"  # USD amounts are decimal strings
    assert body["evidence"][0]["rows"][1]["focus"] == 260  # counts are integers
    assert body["claims"][0]["refs"] == [
        {"source_id": "E1", "row_key": "purchase_revenue_usd", "field": "delta"}
    ]
    UUID(body["request_id"])


def test_empty_collections_are_arrays(client: TestClient) -> None:
    body = post(client, {"question": "How did we do?"}).json()
    assert body["status"] == "needs_clarification"
    assert body["claims"] == [] and body["evidence"] == [] and body["sources"] == []
    assert body["focus"] is None and body["baseline"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"question": "x", "focus": HOLIDAY, "sql": "DROP TABLE"},  # unknown field
        {"question": "x", "focus": {"start": "2020-12-21", "end": "2020-12-27", "tz": "UTC"}},
        {"question": "x", "focus": {"start": "2020-12-1", "end": "2020-12-27"}},
        {"question": "x", "focus": {"start": "20201221", "end": "20201227"}},
        {"question": "x", "focus": {"start": 1608508800, "end": 1609027200}},
        {"question": "x", "focus": {"start": "2020-12-27", "end": "2020-12-21"}},
        {"question": "x", "breakdown": "country"},
        {"question": ""},
        {"question": "x" * 601},
        {"focus": HOLIDAY},
    ],
)
def test_malformed_requests_are_422_with_the_error_envelope(
    client: TestClient, body: object
) -> None:
    assert_error(post(client, body), 422, "invalid_request")


def test_invalid_json_is_422(client: TestClient) -> None:
    response = client.post(
        "/v1/investigations", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert_error(response, 422, "invalid_request")


def test_body_over_8_kib_is_413(client: TestClient) -> None:
    body = b'{"question": "' + b"x" * MAX_BODY_BYTES + b'"}'
    response = client.post(
        "/v1/investigations", content=body, headers={"content-type": "application/json"}
    )
    assert_error(response, 413, "body_too_large")


def test_unknown_route_uses_the_error_envelope(client: TestClient) -> None:
    assert_error(client.get("/v1/nope"), 404, "not_found")


class ExplodingPlanner:
    def plan(self, request: InvestigationRequest) -> Plan:
        raise RuntimeError("secret internal detail")


def test_unexpected_errors_are_redacted() -> None:
    investigator = Investigator(
        ExplodingPlanner(),
        FixtureWarehouse(),
        RuleDrillDown(),
        KeywordRetriever(CHUNKS),
        canonical_cards(CHUNKS),
        Mode.FIXTURE,
    )
    client = TestClient(create_app(investigator), raise_server_exceptions=False)
    response = post(client, {"question": "x", "focus": HOLIDAY})
    assert_error(response, 500, "internal_error")
    assert "secret" not in response.text
