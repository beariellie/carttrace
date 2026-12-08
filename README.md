# carttrace

An e-commerce investigation agent over Google's public, obfuscated GA4 BigQuery sample (the Google Merchandise Store, 2020-11-01 to 2021-01-31). An analyst asks a question such as "How did purchase revenue change week over week, and which devices drove it?" The agent plans the analysis, runs reviewed SQL templates, drills down within a strict budget, and returns an answer where every number links to the evidence row it came from.

> **Status:** milestone 4. A one-page Streamlit UI, a curated methodology corpus with keyword and pgvector search, a Docker Compose fixture quickstart and an offline evaluation harness sit on top of the milestone 3 API. The analytics layer (three reviewed GoogleSQL templates and a cost-controlled BigQuery adapter) is verified against the real sample. The local model planner and the planner comparison come next, which is when live mode opens. Milestones are in [TECH_SPEC.md §11](TECH_SPEC.md#11-milestones-and-definition-of-done).

## Quickstart (fixture mode, Docker)

```bash
docker compose up --build
```

Then open http://127.0.0.1:8501. Fixture mode needs no credentials and makes no outbound calls. Every figure is synthetic and labelled "Synthetic demo". Both ports bind to loopback only. The API is on http://127.0.0.1:8000/docs. One locked, non-root image serves both the API and the UI.

## Quickstart (development)

```bash
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pytest -m "not live"
uv run uvicorn --factory investigator.api:create_app --reload   # http://127.0.0.1:8000/docs
uv run streamlit run ui/app.py                                  # http://127.0.0.1:8501
```

The UI calls the API over HTTP at `API_URL` (default `http://127.0.0.1:8000`), with a 75-second timeout so it can show the server's final status. It has a question box, focus dates, a breakdown selector, the three presets and a follow-up option that resends the last validated period. Answers show the status, both periods, cited findings, warnings and the evidence tables. An expander lists sources and execution stages. Text from the API is escaped before rendering.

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
2. **Retrieve.** Curated methodology search returns up to four documents for the plan's topics (see [Retrieval](#retrieval)). If the search backend fails, the bundled keyword search takes over and the response is marked `partial` with a warning.
3. **Execute.** Definitions answer from the topic's canonical card, citing it and any matching Google reference, with no query. Funnels run the overview and the funnel. Comparisons run the overview, then either the breakdown the user named or a **drill-down loop**: a decider sees only the verified results so far and picks `device`, `first_user_medium` or `done`. The server rejects a repeated choice.
4. **Verify and render.** Breakdown buckets must add up exactly to the overview, and the funnel must start from the overview's sessions. Sentences are written from evidence rows only, each claim cites its row and field, and a validator rejects any citation that does not resolve before the response leaves the server.

The drill-down loop is what makes this an agent rather than a fixed router, so it is bounded: at most 2 decisions and 3 queries per request, inside a 57-second query deadline and a per-query byte cap. Each extra breakdown costs a real BigQuery job and adds latency, and with only two dimensions more steps would add nothing. When a secondary breakdown fails or is refused by the budget, the verified overview is still returned, marked `partial`.

### Live BigQuery checks (optional)

These need [Application Default Credentials](https://cloud.google.com/docs/authentication/set-up-adc-local-dev-environment) and a Google Cloud project with BigQuery enabled. The free BigQuery sandbox is enough. They run the templates over the synthetic events (0 bytes), dry-run every template on the real export, and run one real overview (about 150 MiB).

```bash
BQ_PROJECT_ID=your-project uv run pytest -m live
```

Results are recorded in [docs/dataset-validation.md §5](docs/dataset-validation.md#5-template-verification-milestone-2).

### Retrieval

[`kb/`](kb) holds 15 short, original Markdown summaries, each 80–200 words with a front-matter header (`id`, `title`, `kind`, `topic`, `tags`, `source_url`, `reviewed`). `google_reference` cards summarize and link to Google's documentation. `project_definition` cards state this project's choices and link to the spec. Each definition topic has exactly one canonical card, so a definition can always be answered from bundled files. `load_corpus` rejects malformed headers, sizes outside the range, duplicate IDs, sources outside Google's documentation or the repository, and a missing or duplicate canonical card.

- **Fixture mode** uses deterministic keyword and tag search over the bundled files.
- **pgvector** stores the same chunks with 768-dimension embeddings from a local Ollama model (`nomic-embed-text`). Search puts on-topic chunks first and fills by exact cosine distance. The runtime reads through a `kb_reader` role that can only `SELECT`.
- Seeding runs in two phases. It embeds only chunks whose content or model changed, then replaces the active set in one transaction, so a failed seed leaves the previous corpus readable.

```bash
uv run python -m scripts.kb validate                      # corpus checks, no database
KB_ADMIN_DATABASE_URL=postgresql://... uv run python -m scripts.kb migrate
KB_ADMIN_DATABASE_URL=postgresql://... uv run python -m scripts.kb seed   # --embedder hashing for CI
```

The `db` tests run against a disposable Postgres with pgvector when `KB_TEST_DATABASE_URL` is set; CI starts one. They cover idempotent migrations, vector reuse on re-seed, recovery from a failed seed, on-topic ranking and the read-only role. CI uses a deterministic hashing embedder in place of a model, so its rankings are keyword-like and are not reported as embedding results.

## Evaluation

```bash
uv run python -m eval.runner routes      # 24 offline route, metric and citation cases
uv run python -m eval.runner retrieval   # 10 held-out definition paraphrases
uv run python -m eval.runner retrieval --backend pgvector --embedder ollama   # needs DATABASE_URL
```

Each run writes JSON and a Markdown summary to `eval/results/` (git-ignored). Expected values in [`eval/cases.jsonl`](eval/cases.jsonl) were calculated by hand from the synthetic inputs, not by the application's metric code. The harness also checks citations itself, independently of the application's validator. The retrieval set is separate from the route cases and passes question text only, with no planner topic.

Fixture results, 2026-12-08 (Python 3.12, ARM laptop, in-process):

| Measure | Result |
| --- | --- |
| Route cases passed | 24/24 (compare 6, drill-down 4, funnel 4, definition 4, clarify/coverage 3, unsupported 3) |
| Intent accuracy | 24/24 |
| Metric checks within tolerance | 140/140 (integers exact, dollars ±0.01, rates ±0.1 points) |
| Citation integrity | 24/24 |
| Policy failures | 0; every definition, clarification and refusal ran 0 warehouse jobs |
| Latency p50 / p95 (n=24) | about 1 ms / 4 ms in-process, synthetic data, no model |
| Cost | $0 |
| Retrieval, keyword/tag search | 8/10 hits in the top four (target 9/10, not met) |
| Retrieval, embeddings | not measured yet (needs a local Ollama model and Postgres) |

The keyword search misses two paraphrases that share no words with their cards ("phones and computers" for device category, "path from landing to buying" for the funnel). The corpus was not re-tagged to fit the held-out set. Embedding search is meant to close this gap and will be measured with the model planner. Live gold cases, the planner model comparison, token counts and schema-repair rates are not measured in fixture mode.

## Docs

- [TECH_SPEC.md](TECH_SPEC.md): product behaviour, metric contracts, architecture, safety limits, evaluation and milestones.
- [kb/](kb): the curated methodology corpus the retrieval step searches.
- [docs/dataset-validation.md](docs/dataset-validation.md): what the aggregate EDA found in the sample and the data decisions it led to. Raw probe output is in [docs/eda-results.md](docs/eda-results.md).

## Data

Uses only `bigquery-public-data.ga4_obfuscated_sample_ecommerce`. The data is obfuscated and partly inconsistent by design, so results describe this historical sample only. No raw events or identifiers are stored or published.
