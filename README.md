# carttrace

An e-commerce investigation agent over Google's public, obfuscated GA4 BigQuery sample (the Google Merchandise Store, 2020-11-01 to 2021-01-31). An analyst asks a question such as "How did purchase revenue change week over week, and which devices drove it?" The agent plans the analysis, runs reviewed SQL templates, drills down within a strict budget, and returns an answer where every number links to the evidence row it came from.

> **Status:** milestone 5 (live validation). Live mode now works end to end:
>
> - a local Ollama model plans each question and makes the drill-down decisions;
> - BigQuery runs the reviewed templates under a byte cap;
> - four live gold cases match independent reference queries.
>
> Fixture mode is unchanged and still needs no credentials. The Compose live overlay has been run end to end on Docker (see [docs/deployment.md](docs/deployment.md)). Everything runs locally and free: no paid model APIs. Milestones are in [TECH_SPEC.md §11](TECH_SPEC.md#11-milestones-and-definition-of-done).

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

1. **Plan.** A planner turns the question into a typed plan: compare, funnel, definition, clarify or unsupported, plus optional dates and breakdown. The server re-checks the plan, derives the baseline (the equal-length period just before the focus) and stops with a concrete question when the period is missing, rolling ("last week") or outside the sample. Fixture mode uses a keyword planner that understands the presets and close phrasings. Live mode uses a local model (`qwen3:8b` on Ollama by default):
   - one JSON-schema-constrained call, plus at most one repair, inside 10 seconds;
   - the question is passed as delimited, untrusted data;
   - server rules decide the final plan: form values win, dates that conflict with the form ask for clarification, rolling dates ask for a period, and dates drawn from a question with no numbers are discarded as invented.
2. **Retrieve.** Curated methodology search returns up to four documents for the plan's topics (see [Retrieval](#retrieval)). If the search backend fails, the bundled keyword search takes over and the response is marked `partial` with a warning.
3. **Execute.** Definitions answer from the topic's canonical card, citing it and any matching Google reference, with no query. Funnels run the overview and the funnel. Comparisons run the overview, then either the breakdown the user named or a **drill-down loop**: a decider sees only the verified results so far and picks `device`, `first_user_medium` or `done`. The server rejects a repeated choice. In live mode the decider is the local model. If the model is unreachable or replies twice with something unusable, the deterministic rules decide instead, and the trace says "(rule fallback)".
4. **Verify and render.** Breakdown buckets must add up exactly to the overview, and the funnel must start from the overview's sessions. Sentences are written from evidence rows only, each claim cites its row and field, and a validator rejects any citation that does not resolve before the response leaves the server.

The drill-down loop is what makes this an agent rather than a fixed router, so it is bounded: at most 2 decisions and 3 queries per request, inside a 57-second query deadline and a per-query byte cap. Each extra breakdown costs a real BigQuery job and adds latency, and with only two dimensions more steps would add nothing. When a secondary breakdown fails or is refused by the budget, the verified overview is still returned, marked `partial`.

### Live mode (optional)

Live mode answers from the real sample. It needs:

- Google Application Default Credentials;
- a BigQuery billing project (the free sandbox is enough);
- Ollama with `qwen3:8b` and `nomic-embed-text` pulled.

```bash
gcloud auth application-default login
ollama pull qwen3:8b && ollama pull nomic-embed-text
cp .env.example .env            # set BQ_PROJECT_ID; .env is git-ignored
APP_MODE=live uv run --env-file .env uvicorn --factory investigator.api:create_app
```

Retrieval uses keyword search unless `DATABASE_URL` points at a seeded pgvector database. With Docker, `compose.live.yaml` adds that database, a one-shot seeding job and a read-only login for the API:

```bash
docker compose -f compose.yaml -f compose.live.yaml --env-file .env up --build
```

Every BigQuery job is dry-run first. It is refused if the estimate passes the per-job cap (5 GiB, lowered with `BQ_MAX_BYTES_PER_JOB`), and the same cap goes to BigQuery as `maximum_bytes_billed`. Results of wildcard-table queries are not cached, so each repeated question is billed again. A one-week comparison processes about 185 MiB and a funnel about 300 MiB. Setup, controls, measurements and known gaps are in [docs/deployment.md](docs/deployment.md).

### Live BigQuery checks (optional)

These need [Application Default Credentials](https://cloud.google.com/docs/authentication/set-up-adc-local-dev-environment) and a Google Cloud project with BigQuery enabled. The free BigQuery sandbox is enough. They run the templates over the synthetic events (0 bytes), dry-run every template on the real export, and run one real overview (about 150 MiB).

```bash
BQ_PROJECT_ID=your-project uv run pytest -m live
```

Results are recorded in [docs/dataset-validation.md §5](docs/dataset-validation.md#5-template-verification-milestone-2).

The live gold cases compare the app's overview, device breakdown, medium breakdown and funnel for the holiday week against four reference queries in [`eval/live_reference/`](eval/live_reference). Those queries were written by hand from the spec, without the app's templates. The reviewed aggregates are frozen in [`eval/live_gold.json`](eval/live_gold.json), and later runs compare against them too. A run processes about 670 MiB.

```bash
BQ_PROJECT_ID=your-project uv run python -m eval.live_gold
BQ_PROJECT_ID=your-project uv run python -m scripts.live_probe --only session_definition rolling_date
```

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
uv run python -m eval.runner planners --models ollama:qwen3:4b ollama:qwen3:8b
```

Each run writes JSON and a Markdown summary to `eval/results/` (git-ignored). Expected values in [`eval/cases.jsonl`](eval/cases.jsonl) were calculated by hand from the synthetic inputs, not by the application's metric code. The harness also checks citations itself, independently of the application's validator. The retrieval set is separate from the route cases and passes question text only, with no planner topic.

Fixture results, 2026-12-11 (Python 3.12, ARM laptop, in-process). The route suite also runs [`eval/question_grain_cases.jsonl`](eval/question_grain_cases.jsonl): two cases checking that an answer stays on the metric or segment the question names. They are kept apart from the 24 spec cases, which the planner comparison reuses as its tuning set.

| Measure | Result |
| --- | --- |
| Route cases passed | 26/26: the 24 spec cases (compare 6, drill-down 4, funnel 4, definition 4, clarify/coverage 3, unsupported 3) and 2 question-grain cases |
| Intent accuracy | 26/26 |
| Metric checks within tolerance | 160/160 (integers exact, dollars ±0.01, rates ±0.1 points) |
| Citation integrity | 26/26: every reference resolves, and every claim shows the value it cites with a direction word that matches its sign |
| Policy failures | 0; every definition, clarification and refusal ran 0 warehouse jobs |
| Latency p50 / p95 (n=26) | about 1 ms / 4 ms in-process, synthetic data, no model |
| Cost | $0 |
| Retrieval, keyword/tag search | 8/10 hits in the top four (target 9/10, not met). CI fails if it drops below this 8/10 baseline |
| Retrieval, embeddings (pgvector, `nomic-embed-text`) | 10/10 hits in the top four (target met); 22 ms p50, 94 ms p95 including the embedding call |

The keyword search misses two paraphrases that share no words with their cards ("phones and computers" for device category, "path from landing to buying" for the funnel). The corpus was not re-tagged to fit the held-out set. Embedding search closes the gap: both paraphrases rank their card first. It was measured on Postgres 18 with pgvector 0.8.7 (Homebrew) and Ollama on the same laptop; the Compose image uses Postgres 17 with the same pgvector. The `db` tests also pass against that server.

### Live results, 2026-12-08

Measured on an ARM laptop with Ollama local and BigQuery in `US`.

| Measure | Result |
| --- | --- |
| Live gold cases (overview, device, medium, funnel) | 4/4 match independent reference queries: integers exact, dollars within one cent |
| BigQuery processed by the gold run | 669.9 MiB over 8 jobs (4 reference, 4 app); every dry-run estimate matched the processed bytes |
| App query latency | 3.1–5.0 s per job, dry run included |
| End-to-end, live (n=5, sequential) | Drill-down preset 16.6 s (3 jobs, 184.5 MiB); funnel preset 11.7 s (2 jobs, 297.4 MiB); definition, clarification and refusal 3.0–4.0 s with 0 jobs |
| Out-of-policy jobs | 0 |

The drill-down preset returns `partial` in live mode, and that is correct: some purchase rows in the real sample carry no amount (finding F1), so the revenue comparison is flagged as incomplete. The 20-request latency probe in the spec was not run, because it would process about 5 GiB.

### Planner comparison, 2026-12-08

[`eval/planners.py`](eval/planners.py) runs every model on the same prompt, schema, repair rule and server rules, locally on Ollama at no cost. It uses two case sets:

- **Tuning:** the 24 route cases. The prompt wording was adjusted while looking at local results on these, so they flatter every model a little.
- **Held-out:** 24 planner cases written before the prompt was frozen and never used to change it.

A plan counts as right only when every expected field matches (intent, breakdown, clarification reason, limit, topic, dates). Drill-down agreement is measured against the deterministic rule decider on the fixture's two decision points, both from the same holiday decline: that shows agreement on one trajectory, not that the model chooses well in general. Each model gets one untimed warm-up call first.

These runs predate the stricter date rule added on 2026-12-11, which accepts a model's period only when the question names it. Both dated held-out questions use ISO dates, which the new rule accepts, so the scores above are unaffected; they were not re-run.

| Model | Held-out intent | Held-out plan | Tuning plan | Drill-down agreement | Repairs | Tokens in/out | Planning p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `qwen3:4b` (Ollama) | 23/24 | 19/24 | 23/24 | 0/2 | 0/48 | 27,266 / 2,708 | 1.6 s / 2.2 s |
| `qwen3:8b` (Ollama) | 23/24 | 23/24 | 23/24 | 2/2 | 0/48 | 27,572 / 2,810 | 4.0 s / 5.9 s |

`qwen3:8b` is the live default.
- **4B misses:** mostly wrong enum choices on held-out questions (for example, SQL deletion classed as an identifiers request), and it ended the drill-down at once, as "no material change", although revenue fell 68%.
- **Both models** answered "How is average order value defined?" as a definition, although it is not one of the topics.

## Docs

- [TECH_SPEC.md](TECH_SPEC.md): product behaviour, metric contracts, architecture, safety limits, evaluation and milestones.
- [kb/](kb): the curated methodology corpus the retrieval step searches.
- [docs/dataset-validation.md](docs/dataset-validation.md): what the aggregate EDA found in the sample and the data decisions it led to. Raw probe output is in [docs/eda-results.md](docs/eda-results.md).
- [docs/deployment.md](docs/deployment.md): running each mode, the cost, model, database and container controls, measured operation and known gaps.
- [docs/walkthrough.md](docs/walkthrough.md): a five-minute demo script.

## Data

Uses only `bigquery-public-data.ga4_obfuscated_sample_ecommerce`. The data is obfuscated and partly inconsistent by design, so results describe this historical sample only. No raw events or identifiers are stored or published.
