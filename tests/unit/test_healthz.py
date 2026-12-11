from fastapi.testclient import TestClient

from investigator.api import create_app


def test_healthz_reports_ok() -> None:
    client = TestClient(create_app())
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_says_what_serves_planning_and_retrieval() -> None:
    response = TestClient(create_app()).get("/readyz")
    assert response.json() == {
        "status": "ready",
        "mode": "fixture",
        "planner": "fixture rules",
        "retrieval": "keyword",
    }
