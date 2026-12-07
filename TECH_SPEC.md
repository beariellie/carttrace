# Technical specification · GA4 e-commerce investigation agent

**Cost:** The project runs locally at zero cost.  
**Data:** Google Merchandise Store’s public, obfuscated GA4 event export.  
**Deliverable:** A reproducible repository and a short demo of an analyst asking a question, the agent gathering evidence, and the UI showing how the answer was calculated.

## 1. Product behavior

An analyst can ask “How did purchase revenue change from January 8–14, 2021 versus the preceding week, and which device categories contributed?” The app resolves and displays both windows, runs a comparison and a device breakdown, and reports signed changes with links to individual evidence rows. An analyst can also compare the ordered shopping funnel between two weeks or ask how a metric is defined. Dates in demo questions are examples. Choose a featured live story only after validating its result.

| MVP question | Expected result |
| --- | --- |
| How did purchase revenue, purchase events, and sessions change this week? | Two historical periods, metric totals, absolute and relative changes, and coverage notes. |
| Which device or first-user acquisition medium contributed to the change? | Revenue and purchase-event breakdown with signed USD deltas, plus an explanation of the dimension’s scope. |
| Where did shopping sessions drop out? | Per-period ordered stages, stage-to-stage rates, and the largest comparable rate decline in percentage points. |
| What counts as a session? | A cited explanation of the project definition and the relevant Google documentation. No BigQuery job. |
| Can you show results for yesterday, list customer IDs, or prove a campaign caused the drop? | Coverage clarification, aggregate alternatives, or an explanation of the limits of the evidence, as applicable. |

The app will run locally in Docker Compose. Public material is limited to the repository, aggregate-only results and a zero-credential fixture mode. The historical sample supports descriptive investigation. Live monitoring, causal attribution, customer lookups, ad spend or ROAS, forecasts, arbitrary SQL, uploads, warehouse writes, and impersonation of a GA4 reporting UI are outside the MVP. Build in a new personal repository using public references and original code.

## 2. Source and schema verification

Google identifies `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*` as the public daily event export for the Google Merchandise Store sample. The documented coverage is **2020-11-01 through 2021-01-31 inclusive** (92 calendar days) and the dataset is in the BigQuery **US multi-region**. Google documents obfuscation, placeholders such as `<Other>`, nulls and blanks, and limited internal consistency. Treat the dataset as a historical sample with its own values. [Google dataset guide](https://developers.google.com/analytics/bigquery/web-ecommerce-demo-dataset) · [Google Cloud codelab confirming location](https://codelabs.developers.google.com/programmatic-dq?hl=en).

The documentation and official sample queries were checked on 2026-12-07. The general GA4 schema establishes definitions, while the sample queries confirm selected fields and usage. An authenticated aggregate EDA on 2026-12-07 verified field paths, types, all 92 shards and event presence. Its findings and decisions are in `docs/dataset-validation.md`, and the rules below include them. Google’s basic-query guide explicitly flags `batch_page_id`, `batch_ordering_id`, and `batch_event_index` as absent in the sample. Avoid depending on newer fields such as `session_traffic_source_last_click`, `collected_traffic_source`, or `items.item_params`. [GA4 export schema](https://support.google.com/analytics/answer/7029846?hl=en) · [Official basic sample queries](https://developers.google.com/analytics/bigquery/basic-queries) · [Official advanced sample queries](https://developers.google.com/analytics/bigquery/advanced-queries).

| Required path / event | Expected type and use |
| --- | --- |
| `event_date`, `event_name`, `event_timestamp` | `STRING` in `YYYYMMDD`, `STRING`, `INT64` in UTC microseconds respectively. Use date for reporting periods and timestamp for ordering. Identical timestamps can occur. |
| `user_pseudo_id`, `event_params.key`, `event_params.value.int_value` | Pseudonymous `STRING` and repeated key/value record. Extract integer `ga_session_id` at event grain. Use the pair with the pseudonymous ID internally. |
| `ecommerce.purchase_revenue_in_usd`, `ecommerce.transaction_id` | `FLOAT64` purchase-event value in USD and `STRING` transaction identifier. The latter is for private aggregate QA diagnostics only. |
| `device.category`, `traffic_source.medium` | `STRING` device and the medium that first acquired the user. The medium applies to first-user acquisition, distinct from a session’s source or last click. |
| `items`, `items.item_id`, `items.quantity` | Repeated record, `STRING`, `INT64`. Inspect in preflight and document the item grain. Core metrics operate at event and session grain. |
| `session_start`, `view_item`, `add_to_cart`, `begin_checkout`, `purchase` | Event names. Check counts by shard in the live preflight, including which event types carry session keys. |

**Preflight procedure.** Use the billing project supplied by the operator and location `US`. Query dataset-scoped `INFORMATION_SCHEMA.TABLES`, `COLUMNS`, and `COLUMN_FIELD_PATHS` across expected daily tables. These queries are operator tools, separate from the runtime query catalog. Compare paths across shards, verify repeated modes on representative first/middle/last tables with the table metadata API, and record the 92 expected dates and any gaps. Dry-run each runtime template twice, first with one shard per window and then with a representative paired range. Run a capped one-day aggregate probe grouped by `event_name` for counts and the rates of missing IDs, revenue, and dimensions. Compare revenue coverage and transaction-ID diagnostics across at least one featured range before choosing the live demo case. Record the date, observed fields and types, aggregate diagnostics, and dry-run estimates in `docs/dataset-validation.md`. Persist no raw events or IDs. Missing required fields block the affected template. A missing source shard yields insufficient data for a comparison that overlaps it. [BigQuery nested schema metadata](https://docs.cloud.google.com/bigquery/docs/information-schema-column-field-paths).

Have the verifier emit an aggregate-only shard and template compatibility manifest. Load it in live mode to check requested coverage before scheduling queries. Re-run verification before publishing or refreshing the live demo. If BigQuery later reports a missing table or field, surface a safe data-availability outcome and refresh the manifest as part of recovery.

## 3. Metric and date contracts

### Dates and windows

- Dates use the export’s `event_date` calendar, which is the UTC date of `event_timestamp` in this sample (verified for 100% of rows). Display “GA4 export date (UTC).” Keep it independent of the investigator’s timezone. Scan by daily shard suffix and apply an explicit in-window `event_date` predicate to each period branch. Do any timestamp ordering inside the corresponding date window.
- `focus` contains inclusive ISO dates `start` and `end` and spans 1–31 days. The comparison is always the immediately preceding equal-length window. Example: focus 2021-01-08–2021-01-14 gives baseline 2021-01-01–2021-01-07. Recompute these dates on the server.
- Both periods must fit the documented coverage, have all expected shards, and be disjoint by construction. Reject an incompatible comparison request with an explanation and an in-range example. A question with an unresolved date generally returns `needs_clarification`. A selected date card supplies an explicit request value. Treat conflicting question and form dates as a clarification. Handle “yesterday,” “last week,” and similar rolling dates as unresolved for this static sample unless an explicit historical window is supplied and taken as the requested window.
- Use exact distinct sessions per period. Each period is an independent cohort. Avoid summing daily distinct counts to get a period total.

### Overview and breakdown

| Metric | Definition and edge cases |
| --- | --- |
| `purchase_events` | Count every `event_name = 'purchase'` row in the period. Multiple rows can represent one transaction, and missing IDs are possible. In operator QA, count missing or placeholder IDs and duplicates among valid transaction IDs within each window. Keep the user-facing label “Purchase events.” Report `duplicate_transaction_rows` per window as a quality counter: purchase rows with a valid transaction ID minus the number of distinct valid IDs. When it is above zero, add a warning that some purchases appear to be logged more than once. Counts stay at event grain to match GA4 reports (decision D1). |
| `purchase_revenue_usd` | Sum finite, representable `ecommerce.purchase_revenue_in_usd` values over purchase rows at event grain. Convert with `SAFE_CAST(... AS NUMERIC)` before summing and count uncastable or null amounts as missing. Also count an amount of exactly `0` as missing when `ecommerce.purchase_revenue` is NULL: the sample writes 0 where the amount is absent (finding F1). With zero purchase events report 0. With purchase events and all amounts missing report null. With partial coverage report a recorded subtotal and missing count, and flag revenue comparisons as incomplete. Do not substitute local currency, item totals, or `event_value_in_usd`, or subtract refunds. Round for display only. |
| `sessions` | Count unique valid `(user_pseudo_id, ga_session_id)` pairs with a `session_start` in the period. Reject common placeholder pseudonymous IDs and invalid session IDs. A valid session ID is the sole distinct positive integer among the matching parameter values, with no contradictory non-null integer values. Repeated copies of the same ID count once. Track invalid-key starts and, for the funnel, tracked-stage events with invalid keys. |
| Device breakdown | Use the device category on purchase rows. Trim and lowercase, keep `desktop`, `mobile`, and `tablet`, map placeholders to `unknown`, and map other values to `other`. |
| Acquisition medium breakdown | Use `traffic_source.medium` on purchase rows. Trim and lowercase, keep `organic`, `cpc`, `referral`, `email`, and `(none)`, map placeholders to `unknown`, and map other values to `other`. Label it “First-user acquisition medium.” It describes how the purchaser was first acquired. |

Use `NULL`, blank, `<Other>`, `(not set)` and `(data deleted)` as the placeholder list for IDs and dimensions after case/whitespace normalization. Preserve case on valid IDs. Never expose raw dimension strings from BigQuery. A single query returns both windows and aggregate quality counts at its intended grain. Use a complete controlled bucket domain and fill a missing group’s window with zero purchase events and zero recorded revenue. A group with purchase rows but no valid dollar amounts has null revenue. Preserve totals in absolute terms. For reconciliation only, sum the per-group **recorded subtotals** with absent known amounts contributing zero, and show completeness counts independently.

Calculate `delta = focus - baseline` and `relative_change_pct = 100 * delta / baseline` in Python from unrounded values. Return null for a missing operand or a nonpositive baseline when computing relative change. Mark partial revenue deltas when either side has incomplete coverage. For segment results, rank by absolute USD delta with a stable bucket-order tie breaker, and show signed amounts. Highlight the largest segment moving in the overall direction when the revenue comparison is complete. Avoid implying that a contribution calculation identifies a business cause. For a complete comparison, verify the sum of bucket deltas exactly matches the unrounded overall recorded delta. Unknown is a real reporting bucket. A negative aggregate remains negative and gets no relative percentage if used as the baseline.

### Ordered shopping funnel

For each period, deduplicate valid session starts by key and use the earliest `session_start` timestamp in that window. Within the same window and key, find the earliest `view_item` strictly after the start, then the earliest `add_to_cart` strictly after the qualifying view, then `begin_checkout` strictly after that cart, then `purchase` strictly after that checkout. Compute this with sequential aggregate CTEs or an equivalent tested query that produces one row per session key before final aggregation. Count a session once per stage. A purchase without the preceding events remains in overview purchases but cannot complete this funnel. This is an ordered session funnel across any items, with strict ties excluded and boundary events outside each cohort’s date window excluded. Later dates inside the same window remain eligible.

Return session counts, step rates `count(stage) / count(previous_stage)`, cumulative rates `count(stage) / count(started)`, and focus-minus-baseline differences in percentage points. A zero denominator gives null. Stage counts must be nonincreasing within each period. Identify the largest negative step-rate difference only where both prior-stage denominators are at least 20. Flag other comparisons as low-volume or undefined. The floor is an interpretation rule, separate from the stored counts. Show invalid-session-key coverage and disclose the time-tie and period-boundary rules with the funnel. Report `purchase_sessions_skipping_stage` per period: valid session keys with at least one purchase event in the window that did not reach the funnel's purchase stage. Disclose with every funnel that many purchasing sessions in this sample have no `add_to_cart` before the purchase (about 42% overall, finding F3), so the strict funnel undercounts purchasers. The strict definition stays unchanged (decision D2).

## 4. Architecture and repository

```mermaid
flowchart LR
    UI[Streamlit] --> API[FastAPI]
    API --> G[LangGraph investigation]
    G --> P[Structured LLM planner]
    G --> R[Curated retrieval]
    R --> PG[(PostgreSQL + pgvector)]
    G --> T[Typed analytics tools]
    T --> BQ[BigQuery public GA4 export]
    G --> E[Evidence and response renderer]
    E --> API
```

Use Python 3.12, FastAPI and Pydantic v2 for IO contracts, LangGraph for request orchestration, `google-cloud-bigquery` for analytics, `psycopg` for retrieval, Streamlit for the one-page UI, Docker Compose for local deployment, and GitHub Actions for offline CI. Use one model provider behind a small typed adapter for structured planning and embeddings. Select a supported structured-output model at implementation, lock dependencies with `uv.lock`, and record the actual provider/model IDs in evaluation runs. The project runs at zero cost. The default adapter talks to a local [Ollama](https://github.com/ollama/ollama) server, using JSON-schema structured outputs with a small open-weight model (start with Qwen3 4B, and try 8B) and a local embedding model (start with `nomic-embed-text`, 768 dimensions). Both fit a 16 GB ARM laptop. A hosted model is optional and only on a free tier; check its current limits and data-use terms, and send it only questions about the public sample. Runtime settings own the model IDs. Keep the adapter provider-neutral so the planner comparison in §10 can swap models through configuration alone. Exact pgvector retrieval suffices for the small curated corpus. Use structured JSON logs and counters first. [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) · [pgvector](https://github.com/pgvector/pgvector) · [Ollama](https://github.com/ollama/ollama).

```text
TECH_SPEC.md
README.md                       pyproject.toml / uv.lock
.env.example                    Dockerfile / compose.yaml
src/investigator/
  api.py                        contracts.py / config.py
  graph.py                      prompts.py / models.py
  analytics/
    contracts.py                registry.py / bigquery.py
    metrics.py                  sql/{overview,breakdown,funnel}.sql
  retrieval.py                  evidence.py / fixture.py
ui/app.py
kb/                             migrations/001_pgvector.sql
scripts/                        docs/dataset-validation.md
tests/{unit,integration,fixtures}/
eval/{cases.jsonl,runner.py}      .github/workflows/ci.yml
```

Analytics and retrieval expose typed inputs and outputs to the graph. Keep LangGraph out of SQL compilation and metric math. Implement synchronous graph and clients with regular synchronous FastAPI handlers. Configure finite outbound timeouts, a bounded concurrency gate, and a single worker for the Compose MVP. Use dependency injection to swap provider, warehouse, and retrieval for deterministic fixtures. Use the same graph, API, evidence validation and UI in both modes.

The analytics tool registry exports three operations with explicit input and output types. `get_overview(windows)` returns per-window counts, revenue and quality counters. `get_breakdown(windows, dimension)` returns the per-window values in the controlled bucket domain. `get_funnel(windows)` returns ordered stage counts and denominator quality. All receive validated windows and a server-owned execution budget, and all return typed result objects or a typed availability, budget, timeout or validation issue. Each template emits one or more rows tagged `focus` or `baseline`. The adapter assembles evidence and calculates deltas from validated rows.

## 5. Agent orchestration and context

1. **Normalize.** Validate input length and payload shape, reject unsupported access requests when identifiable, and bound the request time. Attach the fixed coverage dates and a small tool and metric catalog.
2. **Plan.** One schema-constrained model call returns an intent (`compare`, `funnel`, `definition`, `unsupported`, or `clarify`), optional focus dates, optional breakdown (`device` or `first_user_medium`), and a definition topic from the known catalog where applicable. Funnel and definition do not accept breakdowns. Validate everything on the server, resolve explicit UI context against the planner, and derive the baseline. Missing, conflicting, or ambiguous selection halts or asks a concrete question. One schema repair may consume a second model call. Broader repairs and unbounded tool loops are outside scope.
3. **Retrieve.** Search curated methodology only, using the validated intent/topic and approved metric IDs. Attach a top-four result set and canonical metric cards. Definition queries terminate after retrieval and rendering. A runtime retrieval failure can yield `partial` when analytic evidence exists and canonical metric cards can cover the definitions.
4. **Execute.** Invoke the overview for `compare` and `funnel`, and the funnel tool for a funnel plan. For `compare`, run the breakdown the user named, if any. Otherwise run a bounded **drill-down loop** after the overview is verified. A schema-constrained decision call sees only verified aggregate rows. It returns `device`, `first_user_medium` or `done`, plus a reason from a fixed enum such as `largest_revenue_move` or `no_material_change`. The server checks the choice against the allowed set and never repeats a dimension. After each breakdown the decision repeats. The loop stops when the model chooses `done`, both dimensions have run, or the request reaches 3 warehouse jobs, 2 decision calls, its byte cap or its deadline. This loop makes the system an agent and not a fixed router, and the README explains why it is capped. Keep the overview authoritative for its grain. Use typed tool errors, no automatic re-execution of a submitted warehouse job, and no SQL from model output.
5. **Verify and render.** Validate dimension domains, stage monotonicity, amounts and counts, period identity, and USD reconciliation when applicable. Build deterministic claims from verified evidence. Each claim holds its label, evidence references, and exact values underneath. A renderer formats numbers and user-facing sentences. Project-authored next checks come from a small catalog and carry a hypothesis label. The model plans the analysis. Facts and conclusions flow through verified data structures.
6. **Finish.** Return the status, sources, evidence, and execution summary. Every route must reach an end node. Set a LangGraph recursion limit of 12 and use explicit node deadlines.

Per request, retain `request_id`, validated input/scope, plan, document snippets, typed results, warnings and budgets in memory. Streamlit keeps the last validated focus and selected analysis in its own browser session. When a follow-up asks to reuse them, the UI sends that bounded context explicitly in `previous_scope`. Treat it as untrusted and revalidate it like a fresh request. Unambiguous explicit choices take precedence, with dates requiring clarification if form and question conflict. Never replay transcripts or use cross-user checkpoints. Limit questions to 600 characters, model output to 500 tokens per planning call, retrieved text to four chunks and 900 tokens total, and planning context to 4,000 input tokens. Give the model only the validated scope, compact catalog and the text it needs to plan.

## 6. Retrieval and provenance

Keep 12–20 original Markdown summaries under `kb/`, roughly 80–200 words each, with stable chunk IDs, title, topic tags, source URL, reviewed date, and `kind` (`google_reference` or `project_definition`). Cover export dates and limitations, session keys, purchase revenue, acquisition attribution, ecommerce event/item grain, and the project’s funnel. Official sources seed the corpus. Summarize and link to Google’s originals. Keep project choices labeled as project definitions. The corpus is deliberately small. Treat retrieval as a supporting feature and keep it out of the project's headline.

- Create one `kb_chunks` table keyed by `chunk_id` with title, body, URL, tags, kind, review date, `content_sha256`, `corpus_version`, `embedding_model`, and `embedding vector(768)` (the pinned embedding model's width). The seed command validates source hosts, checks hashes, and re-embeds changed content in a separate load phase. Atomically activate a fully indexed corpus, using a transaction to replace the small active set. A failed seed leaves the previous set readable. Pin embedding model and width together.
- Query using parameterized cosine distance (`<=>`) on the active corpus with stable ties by ID. Prioritize validated topic tags, then rank matching chunks by distance, then fill from other chunks only if relevant to the defined scope. Cap results at four. A small keyword/tag fallback reads the same vetted Markdown if embeddings or the vector store are unavailable. In fixture CI a local deterministic embedding adapter exercises pgvector without a provider key.
- Treat documents, question text and data values as untrusted content. The agent never downloads arbitrary user URLs or performs live web search. Only cite URLs mapped from returned corpus IDs, plus the fixed source dataset URL. Project definition citations resolve to repository file paths or bundled UI content.
- Give analytical claims an `E1`-style source ID plus referenced row and field, and definitions a `D1`-style source ID tied to a chunk. Show source title, dataset or URL, period, query template ID/version, and units in the UI. A source pointer validates against the current request’s evidence. Derive takeaway text only from verified rows. Use curated neutral follow-up suggestions when no driver can be supported.

## 7. HTTP and UI contracts

| Route | Behavior |
| --- | --- |
| `POST /v1/investigations` | Synchronous request. Returns explicit analytical outcome, citations, and aggregate evidence. |
| `GET /v1/catalog` | Returns dataset coverage, execution mode, metrics, dimensions, and available example prompts. |
| `GET /healthz`, `GET /readyz` | Liveness and initialized-mode readiness. Use a cheap Postgres readiness probe when required by live configuration. Never start a query job or model call here. |
| `GET /docs` | OpenAPI UI for local development. Keep inside the private origin if deployed. |

Example request. The server derives the baseline and validates all versioned models with unknown fields forbidden.

```json
{
  "question": "How did purchase revenue change by device?",
  "focus": {"start": "2021-01-08", "end": "2021-01-14"},
  "breakdown": "device"
}
```

- `question` is required. `focus` and `breakdown` are optional. `previous_scope` is optional and contains just a `focus` and nullable `breakdown`. Periods outside the sample and valid JSON requests describing unsupported concepts produce analytical outcomes, with safe suggested questions. Bad JSON, malformed dates, unknown enum values, and extra fields are transport errors.
- **Success envelope** always returns `request_id` (UUID), `mode` (`fixture` or `live`), `status` (`complete`, `partial`, `insufficient_data`, `needs_clarification`, or `unsupported`), `intent`, nullable `focus` and `baseline`, `answer`, `claims`, `evidence`, `sources`, `warnings`, and `execution`. Empty collections are arrays. `answer` is display text assembled by the renderer. `claims[]` carry `claim_id`, `text`, and at least one `refs[]` entry with `source_id` and optional `row_key`/`field`; bound numerical claims reference their evidence row/field. `evidence[]` contains `id`, `kind` (`overview`, `breakdown`, or `funnel`), `template_version`, `rows` (discriminated Pydantic types by kind), and `quality` counters. Overview rows are keyed by metric ID, breakdown rows by controlled bucket, and funnel rows by stage ID. Rows include units and both period values, with deltas and relevant rates. Counts are integers. Exact USD and other fractional scalars are decimal strings. Undefined values use JSON null. `sources[]` carries typed dataset/document IDs and display metadata. `warnings[]` holds public code and message pairs. `execution` exposes stage names, timing, tool count and processed bytes when available. Each stage exposes only status and summary metadata.
- **Analytical 200 outcomes:** `complete` for the requested evidence or a cited definition, `partial` when sufficient primary evidence survives a failed secondary tool/retrieval or revenue coverage is incomplete, `insufficient_data` when valid primary evidence cannot support comparison (e.g. missing shard, or no valid funnel cohort support), `needs_clarification` for unresolved or invalid business scope, and `unsupported` for disabled actions. If all matching verified amounts are missing in either period, omit numeric revenue comparison and show usable counts if available. A fixture miss offers the shipped examples without switching to live.
- **Transport errors:** `413` for a body over 8 KiB, `422` for invalid request shape, `429` for concurrency/rate budget, `503` for unavailable dependencies or exhausted cost budget blocking primary evidence, `504` for an expired overall deadline without usable evidence, and `500` for unexpected failure. Normalize errors as `{"error":{"code":"…","message":"…","request_id":"…"}}`. Preserve a usable primary result as `partial` when a secondary query times out or is refused by budget. Keep internals out of public errors.
- **UI:** One question box, focus-date controls, optional breakdown selector, and three preset prompts. Display both periods, mode, concise findings, result table, and an evidence expander with claims, methodology and tool stages. Label fixture figures “Synthetic demo.” Serve static charts only if time allows. Accessible tables and explicit status/empty states are core.

## 8. Query safety, resource limits, and operations

Use an overall monotonic deadline. Limit planning and any repair to 10 seconds combined, retrieval to 3 seconds, and set external operations to finish by second 57 to leave time to validate and render. Compute each outbound timeout from its stage allowance and the remaining deadline. Check the deadline and any server cancellation signal before scheduling another job. Set the UI HTTP timeout above the server deadline so it can display the service’s final status.

- Use three checked-in, single-statement, read-only GoogleSQL templates. The model chooses a typed analysis, while the registry chooses SQL. Build dates strictly from parsed `date` objects as digits for literal `_TABLE_SUFFIX` bounds. Every wildcard scan must be pruned by constant suffix predicates. Bind scalar values with named BigQuery parameters where applicable. Select dimension expressions from two reviewed static fragments. Forbid raw SQL, identifiers, table paths, clauses, column mappings and unknown template keys from all request and model inputs. Validate rendered artifact structure in tests. SQLGlot can be an extra CI lint if it handles all templates. It is unnecessary to accept generated SQL in this project. [Wildcard pruning](https://docs.cloud.google.com/bigquery/docs/querying-wildcard-tables) · [BigQuery parameter rules](https://docs.cloud.google.com/bigquery/docs/parameterized-queries).
- Dry-run the exact SQL and parameters in `US` for each live submission. Start with a 5 GiB per-job ceiling. Pass it as `maximum_bytes_billed` and refuse any job whose dry-run estimate exceeds it. Cap each request at 3 jobs. Record measured byte counts in the repository and tighten the ceiling once pruning is verified. Use the BigQuery sandbox, which needs no billing account and includes 1 TiB of query processing per month (check current limits). The full EDA used about 9 GiB, so the sample fits easily. A per-request byte-reservation ledger is therefore unnecessary. Set a project custom query quota where supported and a billing alert as the backstop. Use 5 seconds for dry run and 18 seconds for execution, subject to a 60-second overall deadline with rendering headroom. Record the job ID server-side, cancel best effort on timeout, and log actual processed/billed bytes when available. Verify pruning and costs in the live smoke run before tuning. A result-row limit alone does not bound bytes scanned. [BigQuery cost controls](https://docs.cloud.google.com/bigquery/docs/best-practices-costs) · [Query permissions and dry runs](https://docs.cloud.google.com/bigquery/docs/running-queries).
- Bound the model planner to two attempts, the drill-down loop to two decision calls, and runtime retrieval to one embedding call per request. Use explicit timeouts, a two-request concurrency ceiling, and a global process-local limit of six starts per minute for the single-worker local app. Bound returned rows to 100 per request by schema/capped tool outputs. Reject new work when a limit is reached. These are per-process defaults. Keep the live MVP private.
- Generate a job ID before live submission and disable SDK job-level re-execution. On an ambiguous submit response, look up that same ID if the deadline permits, and do not submit under another ID. [BigQuery Python client](https://docs.cloud.google.com/python/docs/reference/bigquery/latest/google.cloud.bigquery.client.Client).
- Use a dedicated Google Cloud project with BigQuery enabled. Grant the runner `roles/bigquery.jobUser` on the billing project and rely on public read access for the Google sample. Use Application Default Credentials (ADC). Keep BigQuery data-write privileges, service-account keys, and unrelated project roles out of the runtime. PostgreSQL runtime role has SELECT over the active KB only. Migration/seeding use a separate role. [ADC for local development](https://docs.cloud.google.com/docs/authentication/set-up-adc-local-dev-environment) · [Public dataset access](https://docs.cloud.google.com/bigquery/public-data).
- Keep raw exports, pseudonymous and transaction IDs, page URLs, credentials, prompt text, and full model outputs out of public results, traces, and analytics fixtures. SQL can use IDs transiently for aggregate computation. Only controlled aggregate bucket labels, public metric names, verified amounts and diagnostics cross the data boundary. Rendering escapes user text and validates all hyperlinks against the source registry. Exclude `.env`, ADC files, dumps, and trace exports from Git and build contexts. Avoid wildcard CORS, public write endpoints, and third-party observability sinks by default.
- Log request ID, mode, intent, node status, duration, template/version, job ID, estimated/actual bytes, rows, token usage and final outcome. Redact exception details before passing them to the client. A query identifier in a public screenshot should refer to the template and version, with cloud job IDs kept server-side. Evidence traces expose tool calls and results at aggregate level. Do not store hidden model reasoning.

## 9. Build, deployment and recovery

| Mode | How it runs | What it proves |
| --- | --- | --- |
| Fixture (default) | `docker compose up --build` starts the loopback UI and API, with no external credentials or outbound API calls. Use a canned typed planner, synthetic aggregate results, and local curated retrieval. | Quickstart, graph routing, evidence and UI are reproducible. Clearly marked synthetic. |
| Live (private) | An explicit `compose.live.yaml` overlay starts pgvector and configures the API with live warehouse and model adapters. A one-shot task migrates and seeds the corpus before API startup. Use ADC from a host login as a read-only mount on the API in dev. Keep DB and internal service endpoints on the Compose network. | End-to-end planning, retrieval and BigQuery evidence using Google’s sample. |
| Public | Publish the repo and aggregate-only results for one verified investigation. A private remote Compose host can bind to loopback and be reached through SSH port forwarding with operator access, if needed. | A shareable demo with a bounded operational footprint. |

Expose only `127.0.0.1:8501` for Streamlit and optional `127.0.0.1:8000` for local API debugging. API and UI share a non-root, locked application image where practical. Give PostgreSQL a named volume and migration/init health gating. Pin base images and dependencies. Use runtime secrets or an ignored local environment file. Provide an example env file with placeholders for `APP_MODE`, `BQ_PROJECT_ID`, `DATABASE_URL`, `LLM_MODEL`, `EMBEDDING_MODEL`, `OLLAMA_BASE_URL`, an optional free-tier `LLM_API_KEY`, and byte ceilings. BigQuery location and source table are fixed in code. Keep health and readiness responses free of credential hints. Run migrations and seed explicitly before admitting live traffic. Verify the container can read only the intended credential mount and that no secret appears in image layers or public CI logs.

The README must document the fixture quickstart, live setup, the preflight command, separate migration/seed credentials, the golden-case check, and teardown. A failed seed preserves the previous corpus. Roll back to the prior compatible image and corpus version. Use normal Compose stop/down to preserve the database volume. Document volume deletion as an explicit optional reset.

## 10. Tests and evaluation

| Layer | Required evidence before release |
| --- | --- |
| Unit | Dates, year boundary, disjoint equal windows, zero baseline, nulls and partial USD coverage, duplicate purchase rows, invalid or duplicated session IDs, strict timestamp ties, item grain, attribution labels, and decimal-safe math. Test allowed and rejected tool inputs and exact rendered source/pruning clauses. |
| SQL and client integration | Dry-run all templates in `US` with an authorized operator. For small SQL semantic fixtures, run the same template bodies over an inline GoogleSQL `ARRAY<STRUCT>` with nested fields via a test-only renderer. Compare against hand-calculated results including multiple items, cross-midnight sessions, unknown buckets and missing values. Verify refusal above budget, exact dry-run/submission parity, timeout cancellation, the per-job byte cap and 3-job request cap, and absence of a second job after an ambiguous submission error with fake clients. |
| Graph and retrieval | Test definition with zero BigQuery jobs, comparison with and without breakdown, drill-down loop termination (`done`, both dimensions run, job cap, deadline), rejection of an out-of-set or repeated drill-down choice, ordered funnel, clarification with zero BigQuery jobs, unsupported actions, malformed model output, timeout/partial response, correct date reuse, prompt/document instruction isolation, stable citation resolution, and pgvector seed failure recovery. |
| HTTP and deploy | FastAPI tests for all public statuses and schema, including oversize body and error redaction. Compose smoke opens the fixture UI and verifies the preset questions plus result citations. Run a live smoke on known historical periods under cap. |
| CI | Install from lock, run Ruff formatting/lint, offline Pytest, fixture evaluations and a Docker build. Include a PostgreSQL/pgvector test service for DB integration. Separate live tests with an opt-in marker and no credentials in public CI. |

**Evaluation harness.** Put immutable IDs, prompts, expected routes, day windows, expected metric keys, source IDs, allowed calls, and reference rows/tolerances in `eval/cases.jsonl`. Start with 24 offline cases (6 comparisons/breakdowns, 4 drill-down decisions with expected dimension order or `done`, 4 funnels, 4 definitions, 3 clarification/coverage, 3 unsupported or adversarial inputs). Include deterministic fixtures with independently calculated expected values. Compare analytics side-by-side against the hand calculation, not a copy of the application metric code. Add at least four opt-in live gold cases across overview, device, medium, and funnel. Create an independent reference query for each live case and freeze only reviewed aggregate outputs with source/template/corpus versions. Add additional live paraphrases if time allows. Do not publish invented benchmark numbers.

| Measure | Release target |
| --- | --- |
| Fixture contracts, metric math and expected routes | 24/24 cases pass. Match integers exactly, dollars within one cent on displayed values, and displayed rate changes within 0.1 percentage points. Test unrounded intermediate math separately. |
| Fixture citations and guardrails | Every numerical claim resolves to its row/field. Every doc-only, unauthorized, or malformed tool case stays within its expected warehouse call count, which is zero for these cases. |
| Retrieval | At least 9/10 held-out definition paraphrases return at least one expected chunk in the top four. Report deterministic keyword/tag and live embedding results separately when both are available. |
| Live accuracy and feasibility | Four live gold aggregates within the same tolerances. Zero out-of-policy jobs. Report measured process bytes, model identifiers, and tool latencies with the actual sample size. |
| Planner model comparison | Run the route and drill-down cases against 2–3 structured-output models, for example two local open-weight models of different sizes (such as Qwen3 4B and 8B) and, optionally, one hosted model on a free tier. For each model, report intent accuracy, drill-down agreement with the expected choice, schema-repair rate, token counts (and dollar cost where one applies, zero for local runs) and p50/p95 planning latency. Live-model runs are opt-in and record exact model IDs. |
| Runtime | Enforce the 60-second server deadline. Report fixture and live p50/p95 with sample size and environment. Aim for p95 below 30 seconds on a 20-request sequential live probe only if the operator opts into that extra usage. |

The runner emits machine-readable results and a readable summary including intent accuracy, retrieval hit rate, metric accuracy, citation integrity, policy failures, costs and latency. Label skipped live checks and unmeasured metrics explicitly. A model judge is optional for manual comparison of answer readability only. Run the retrieval paraphrase set separately from the 24 route cases so expected IDs in the benchmark remain independent of fixture planner inputs.

## 11. Milestones and definition of done

| Milestone | Ship |
| --- | --- |
| 1 | Bootstrap the repository, contracts, and fixture paths. Verify dataset fields and US location where ADC is available. Create the dataset validation report and synthetic nested test records. |
| 2 | Ship the metric layer, reviewed SQL templates, reference calculations, fake client and cost controls. Prove comparisons and funnel with edge-case tests. |
| 3 | Ship FastAPI and the bounded LangGraph routes, including the drill-down loop. Implement citation validation and response renderer. Demo preset questions through the API without network access. |
| 4 | Ship the Streamlit page, curated corpus, pgvector migration/seed, retrieval evaluation and Compose fixture quickstart. Record fixture results and get CI green. |
| 5 | Run authorized live validation and gold cases, run the planner model comparison, measure costs and latency, harden deployment documentation, and write a short demo walkthrough. |

Live operation counts as verified only after an operator's live smoke run. Done means a fresh clone can run the fixture quickstart, an authorized operator can enable and verify live mode, the README states measured results and known data caveats, and a reviewer can reproduce the demo without access to any private systems or material.
