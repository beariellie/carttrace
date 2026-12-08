"""Compose smoke test (spec §10): the fixture API and UI are up, and every preset answers
with resolvable citations, both through the API and through the Streamlit page itself.

Usage, with the stack running (`docker compose up --build -d`):
    uv run python -m scripts.smoke

API_URL and UI_URL default to the loopback ports Compose publishes.
"""

import os
import sys
import time
from pathlib import Path

import httpx

from eval.runner import citation_failures
from investigator.contracts import InvestigationResponse

API_URL = os.environ.get("API_URL", "http://127.0.0.1:8000")
UI_URL = os.environ.get("UI_URL", "http://127.0.0.1:8501")
TIMEOUT_S = 75.0
RATE_WINDOW_S = 61.0  # the API allows six investigation starts per rolling minute
PAGE = Path(__file__).resolve().parents[1] / "ui" / "app.py"


def main() -> None:
    failures: list[str] = []
    with httpx.Client(base_url=API_URL, timeout=TIMEOUT_S) as api:
        check(failures, api.get("/healthz").json() == {"status": "ok"}, "API /healthz")
        ready = api.get("/readyz").json()
        check(failures, ready == {"status": "ready", "mode": "fixture"}, f"API /readyz {ready}")
        examples = api.get("/v1/catalog").json()["examples"]
        for example in examples:
            body = {
                key: example[key] for key in ("question", "focus", "breakdown") if example.get(key)
            }
            response = InvestigationResponse.model_validate(post(api, body).json())
            label = f"API preset {example['id']}"
            check(failures, response.status.value == "complete", f"{label}: {response.status}")
            check(failures, bool(response.claims), f"{label}: no claims")
            for problem in citation_failures(response):
                failures.append(f"{label}: {problem}")
            if response.intent and response.intent.value == "definition":
                cited = {ref.source_id for claim in response.claims for ref in claim.refs}
                documents = {s.id for s in response.sources if s.kind == "document"}
                check(failures, bool(cited & documents), f"{label}: no document citation")
    health = httpx.get(f"{UI_URL}/_stcore/health", timeout=10).text
    check(failures, health == "ok", f"UI health {health!r}")
    check_page(failures, examples)
    if failures:
        print("Smoke test failed:\n- " + "\n- ".join(failures))
        sys.exit(1)
    print(f"Smoke test passed: {len(examples)} presets through the API and the page.")


def post(api: httpx.Client, body: dict) -> httpx.Response:
    """The API admits six starts a minute; wait out the window once if it is used up."""
    response = api.post("/v1/investigations", json=body)
    if response.status_code == 429:
        time.sleep(RATE_WINDOW_S)
        response = api.post("/v1/investigations", json=body)
    response.raise_for_status()
    return response


def check_page(failures: list[str], examples: list[dict]) -> None:
    """Run the real page script against the API and press each preset button."""
    from streamlit.testing.v1 import AppTest

    os.environ["API_URL"] = API_URL
    page = AppTest.from_file(str(PAGE), default_timeout=TIMEOUT_S).run()
    check(failures, not page.exception, f"page error {page.exception}")
    for example in examples:
        page.button(key=f"preset_{example['id']}").click().run()
        if any("rate limit" in element.value for element in page.error):
            time.sleep(RATE_WINDOW_S)
            page.button(key=f"preset_{example['id']}").click().run()
        label = f"page preset {example['id']}"
        check(failures, not page.exception, f"{label}: {page.exception}")
        statuses = [element.value for element in page.success]
        check(failures, any("Complete" in value for value in statuses), f"{label}: not complete")
        claims = [m.value for m in page.markdown if m.value.startswith("- **C")]
        check(failures, bool(claims), f"{label}: no findings shown")
        check(failures, all("cites" in claim for claim in claims), f"{label}: uncited finding")
        if example.get("focus"):
            check(failures, len(page.table) >= 2, f"{label}: no evidence table")


def check(failures: list[str], condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


if __name__ == "__main__":
    main()
