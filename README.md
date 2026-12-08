# carttrace

An e-commerce investigation agent over Google's public, obfuscated GA4 BigQuery sample (the Google Merchandise Store, 2020-11-01 to 2021-01-31). An analyst asks a question such as "How did purchase revenue change week over week, and which devices drove it?" The agent plans the analysis, runs reviewed SQL templates, drills down within a strict budget, and returns an answer where every number links to the evidence row it came from.

> **Status:** milestone 3. The API answers comparisons (with a bounded drill-down), funnels, metric definitions, clarifications and out-of-scope requests end to end in fixture mode, with every number cited to an evidence row. The analytics layer (three reviewed GoogleSQL templates and a cost-controlled BigQuery adapter) is verified against the real sample. The live model planner, curated retrieval and the UI come next. Milestones are in [TECH_SPEC.md §11](TECH_SPEC.md#11-milestones-and-definition-of-done).

## Quickstart (development)

```bash
uv sync --locked --group dev
uv run ruff check .
uv run ruff format --check .
uv run pytest -m "not live"
uv run uvicorn --factory investigator.api:create_app --reload   # http://127.0.0.1:8000/docs
```

Ask the three preset questions through the API, fully offline (all figures are synthetic and labelled so):

```bash
uv run python -m scripts.demo
```

Or call the running server:

```bash
curl -s http://127.0.0.1:8000/v1/investigations \
  -H 'content-type: application/json' \
  -d '{"question": "How did revenue change?", "focus": {"start": "2020-12-21", "end": "2020-12-27"}}'
```

### API

| Route | What it does |
|---|---|
| `POST /v1/investigations` | Answers one question. Returns the status, both periods, the answer, cited claims, evidence rows, sources, warnings and an execution trace. |
| `GET /v1/catalog` | Coverage dates, mode, metrics, dimensions and their buckets, definition topics and the example questions. |
| `GET /healthz`, `GET /readyz` | Liveness and readiness. Neither starts a query or a model call. |

Interactive docs are at `/docs` while the server runs. Requests over 8 KiB get `413`, malformed requests `422`, and more than 2 concurrent or 6 per minute `429`. If the warehouse cannot produce the main result, the response is `503` or `504`, with internal details kept out of it.

### How an investigation runs

1. **Plan.** A planner turns the question into a typed plan: compare, funnel, definition, clarify or unsupported, plus optional dates and breakdown. The server re-checks the plan, derives the baseline (the equal-length period just before the focus) and stops with a concrete question when the period is missing, rolling ("last week") or outside the sample. Fixture mode uses a keyword planner that understands the presets and close phrasings. A local model planner comes next.
2. **Execute.** Definitions answer from the project's metric definitions, with no query. Funnels run the overview and the funnel. Comparisons run the overview, then either the breakdown the user named or a **drill-down loop**: a decider sees only the verified results so far and picks `device`, `first_user_medium` or `done`. The server rejects a repeated choice.
3. **Verify and render.** Breakdown buckets must add up exactly to the overview, and the funnel must start from the overview's sessions. Sentences are written from evidence rows only, each claim cites its row and field, and a validator rejects any citation that does not resolve before the response leaves the server.

The drill-down loop is what makes this an agent rather than a fixed router, so it is bounded: at most 2 decisions and 3 queries per request, inside a 57-second query deadline and a per-query byte cap. Each extra breakdown costs a real BigQuery job and adds latency, and with only two dimensions more steps would add nothing. When a secondary breakdown fails or is refused by the budget, the verified overview is still returned, marked `partial`.

### Live BigQuery checks (optional)

These need [Application Default Credentials](https://cloud.google.com/docs/authentication/set-up-adc-local-dev-environment) and a Google Cloud project with BigQuery enabled. The free BigQuery sandbox is enough. They run the templates over the synthetic events (0 bytes), dry-run every template on the real export, and run one real overview (about 150 MiB).

```bash
BQ_PROJECT_ID=your-project uv run pytest -m live
```

Results are recorded in [docs/dataset-validation.md §5](docs/dataset-validation.md#5-template-verification-milestone-2).

Fixture mode (`docker compose up --build`), live mode, the evaluation runner and measured results will be documented here as each milestone lands.

## Docs

- [TECH_SPEC.md](TECH_SPEC.md): product behaviour, metric contracts, architecture, safety limits, evaluation and milestones.
- [docs/dataset-validation.md](docs/dataset-validation.md): what the aggregate EDA found in the sample and the data decisions it led to. Raw probe output is in [docs/eda-results.md](docs/eda-results.md).

## Data

Uses only `bigquery-public-data.ga4_obfuscated_sample_ecommerce`. The data is obfuscated and partly inconsistent by design, so results describe this historical sample only. No raw events or identifiers are stored or published.
