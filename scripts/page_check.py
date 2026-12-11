"""Press every preset on the Streamlit page and check each shows a cited, complete answer.

It needs only Streamlit and httpx, so it runs both from a checkout (inside the smoke test)
and inside the built UI container, where it checks the page that image actually ships:

    docker compose exec -T ui python -m scripts.page_check

API_URL says where the page finds the API; inside Compose that is the `api` service.
"""

import os
import sys
import time
from pathlib import Path

import httpx

API_URL = os.environ.get("API_URL", "http://127.0.0.1:8000")
PAGE = Path(__file__).resolve().parents[1] / "ui" / "app.py"
TIMEOUT_S = 75.0
RATE_WINDOW_S = 61.0  # the API allows six investigation starts per rolling minute


def check_page(failures: list[str], examples: list[dict], page_path: Path = PAGE) -> None:
    """Run the page script against the API and press each preset button."""
    from streamlit.testing.v1 import AppTest

    os.environ["API_URL"] = API_URL
    page = AppTest.from_file(str(page_path), default_timeout=TIMEOUT_S).run()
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


def main() -> None:
    examples = httpx.get(f"{API_URL}/v1/catalog", timeout=TIMEOUT_S).json()["examples"]
    failures: list[str] = []
    check_page(failures, examples)
    if failures:
        print("Page check failed:\n- " + "\n- ".join(failures))
        sys.exit(1)
    print(f"Page check passed: {len(examples)} presets on {PAGE}.")


if __name__ == "__main__":
    main()
