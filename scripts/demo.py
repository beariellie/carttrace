"""Ask the preset questions through the HTTP API in fixture mode, with no network access.

The app runs in-process behind FastAPI's test client, so nothing listens on a port and no
outbound call is made. Every figure is synthetic.

Usage:
    uv run python -m scripts.demo
"""

from fastapi.testclient import TestClient

from investigator.api import create_app
from investigator.catalog import EXAMPLES
from investigator.config import DEFAULT_KB_DIR, Settings, build_investigator
from investigator.domain import Mode


def main() -> None:
    # Pinned to fixture mode: an operator's APP_MODE=live must not turn the demo into BigQuery jobs.
    fixture = build_investigator(Settings(mode=Mode.FIXTURE, kb_dir=DEFAULT_KB_DIR))
    client = TestClient(create_app(fixture))
    for example in EXAMPLES:
        body = example.model_dump(mode="json", exclude={"id"}, exclude_none=True)
        result = client.post("/v1/investigations", json=body).json()
        stages = " → ".join(
            stage["name"] + (f" [{stage['detail']}]" if stage["detail"] else "")
            for stage in result["execution"]["stages"]
        )
        print(f"Q: {example.question}")
        print(f"   status: {result['status']}, queries: {result['execution']['tool_calls']}")
        print(f"   stages: {stages}")
        print(f"A: {result['answer']}")
        for claim in result["claims"]:
            refs = ", ".join(
                ".".join(
                    part
                    for part in (ref["source_id"], ref.get("row_key"), ref.get("field"))
                    if part
                )
                for ref in claim["refs"]
            )
            print(f"   {claim['claim_id']} cites {refs}")
        print()


if __name__ == "__main__":
    main()
