# carttrace

An e-commerce investigation agent over Google's public, obfuscated GA4 BigQuery sample (the Google Merchandise Store, 2020-11-01 to 2021-01-31). An analyst asks a question such as "How did purchase revenue change week over week, and which devices drove it?" The agent plans the analysis, runs reviewed SQL templates, drills down within a strict budget, and returns an answer where every number links to the evidence row it came from.

> **Status:** milestone 1. Fixture mode answers one example comparison end to end through the API with cited, synthetic evidence. Live BigQuery, the model planner, breakdowns, funnels, retrieval and the UI come next. Milestones are in [TECH_SPEC.md §11](TECH_SPEC.md#11-milestones-and-definition-of-done).

## Quickstart (development)

```bash
uv sync --locked --group dev
uv run ruff check .
uv run ruff format --check .
uv run pytest -m "not live"
uv run uvicorn --factory investigator.api:create_app --reload   # http://127.0.0.1:8000/docs
```

Try the fixture example (all figures are synthetic and labelled so):

```bash
curl -s http://127.0.0.1:8000/v1/investigations \
  -H 'content-type: application/json' \
  -d '{"question": "How did revenue change?", "focus": {"start": "2020-12-21", "end": "2020-12-27"}}'
```

Fixture mode (`docker compose up --build`), live mode, the evaluation runner and measured results will be documented here as each milestone lands.

## Docs

- [TECH_SPEC.md](TECH_SPEC.md): product behaviour, metric contracts, architecture, safety limits, evaluation and milestones.
- [docs/dataset-validation.md](docs/dataset-validation.md): what the aggregate EDA found in the sample and the data decisions it led to. Raw probe output is in [docs/eda-results.md](docs/eda-results.md).

## Data

Uses only `bigquery-public-data.ga4_obfuscated_sample_ecommerce`. The data is obfuscated and partly inconsistent by design, so results describe this historical sample only. No raw events or identifiers are stored or published.
