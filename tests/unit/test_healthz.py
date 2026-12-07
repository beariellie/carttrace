from fastapi.testclient import TestClient

from investigator.api import app


def test_healthz_is_ok_without_external_dependencies() -> None:
    response = TestClient(app).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
