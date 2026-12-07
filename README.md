# carttrace

An e-commerce investigation agent over Google's public, obfuscated GA4 BigQuery sample (the Google Merchandise Store, 2020-11-01 to 2021-01-31). An analyst asks a question such as "How did purchase revenue change week over week, and which devices drove it?" The agent plans the analysis, runs reviewed SQL templates, drills down within a strict budget, and returns an answer where every number links to the evidence row it came from.

> **Status:** project scaffold. Milestones are in [TECH_SPEC.md §11](TECH_SPEC.md#11-milestones-and-definition-of-done).

## Quickstart (development)

```bash
uv sync --locked --group dev
uv run ruff check .
uv run ruff format --check .
uv run pytest -m "not live"
uv run uvicorn investigator.api:app --reload   # GET http://127.0.0.1:8000/healthz
```

Fixture mode (`docker compose up --build`), live mode, the evaluation runner and measured results will be documented here as each milestone lands.

## Docs

- [TECH_SPEC.md](TECH_SPEC.md): product behaviour, metric contracts, architecture, safety limits, evaluation and milestones.

## Data

Uses only `bigquery-public-data.ga4_obfuscated_sample_ecommerce`. The data is obfuscated and partly inconsistent by design, so results describe this historical sample only. No raw events or identifiers are stored or published.
