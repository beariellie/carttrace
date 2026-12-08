# Deployment and operation

carttrace runs on one machine, for one operator, on loopback. It is not built to be exposed to the internet: it has no user accounts, no TLS and a single API worker. This page covers how to run each mode, the limits that protect cost and data, what was measured, and what is still open.

## Modes

| | Fixture (default) | Live (opt-in) |
| --- | --- | --- |
| Data | Synthetic aggregates, labelled "Synthetic demo" | The public GA4 sample in BigQuery, location `US` |
| Planner and drill-down decider | Deterministic keyword rules | Local Ollama model (default `qwen3:8b`), with the rules as fallback for the decider |
| Retrieval | Keyword and tag search | pgvector with `nomic-embed-text` when `DATABASE_URL` is set, keyword search otherwise and as fallback |
| Credentials | None | Google Application Default Credentials and a BigQuery billing project |
| Outbound calls | None | BigQuery, and the local Ollama server |

No paid model API is used anywhere: planning, drill-down decisions, embeddings and the planner comparison all run on the local Ollama server.

## Live mode without Docker

1. Sign in for BigQuery: `gcloud auth application-default login`. The BigQuery sandbox's free tier is enough.
2. Install Ollama and pull the models: `ollama pull qwen3:8b` and `ollama pull nomic-embed-text`.
3. Copy `.env.example` to `.env` and set `BQ_PROJECT_ID`. Keep `.env` out of git (it is ignored) and never commit the project ID.
4. Start the API and UI:

```bash
APP_MODE=live uv run --env-file .env uvicorn --factory investigator.api:create_app
uv run streamlit run ui/app.py
```

Without `DATABASE_URL`, retrieval uses the bundled keyword search.

## Live mode with Docker Compose

`compose.live.yaml` layers onto the fixture `compose.yaml`. It adds:

- a pgvector database that is reachable only on the Compose network;
- a one-shot `kb-init` job that migrates, creates the API's read-only login and seeds the corpus;
- live settings for the API.

```bash
docker compose -f compose.yaml -f compose.live.yaml --env-file .env up --build
```

It needs `BQ_PROJECT_ID`, `KB_ADMIN_PASSWORD` and `KB_READER_PASSWORD` in `.env`, and Ollama running on the host. Generate both passwords with `openssl rand -hex 24`: hex characters are safe inside a connection URL. The admin password is fixed when the database volume is created. To change it, remove the volume with `docker compose ... down -v`; the next start reseeds it. The reader password is reapplied on every start.

## Controls

**BigQuery cost**
- Every job is dry-run first. A job whose estimate is above the per-job cap (5 GiB, lower with `BQ_MAX_BYTES_PER_JOB`) is refused before it runs. The same cap is sent to BigQuery as `maximum_bytes_billed`.
- At most 3 jobs per request, inside a 57-second query deadline.
- The source is the export's daily tables, pruned by date suffix. A one-week comparison scans 18–150 MiB per job.
- BigQuery does not cache results of wildcard-table queries, so repeating a question is billed again.

**Models**
- The runtime model is local. The question goes to the model as delimited, untrusted data.
- Planning makes one schema-constrained call with at most one repair, inside 10 seconds.
- The server applies its own rules on top of the model's draft:
  - form values win over the model;
  - dates that conflict with the form ask for clarification;
  - rolling dates ("last week") ask for a period;
  - dates drawn from a question with no numbers in it are discarded as invented.
- The drill-down decider sees only verified aggregates. It falls back to the deterministic rules if the model is unreachable or replies twice with something unusable, and the response notes "(rule fallback)".
- Ollama is asked to keep the model loaded for 30 minutes. Before planning, the adapter checks whether the model is loaded, which takes milliseconds. If it is not, the adapter loads it first, with a 45-second limit of its own inside the request deadline. Loading the 8B model takes longer than the whole 10-second planning budget, and before this check the first question after startup failed. An unreachable planner returns `503 planner_unavailable`.

**Database**
- The API connects as `kb_app`, a login that only has the `kb_reader` role and can only `SELECT`. The admin login is used only by `kb-init`.
- The database port is not published.

**Containers**
- One locked, non-root image, with base images pinned by digest.
- Read-only root filesystem, all Linux capabilities dropped, `no-new-privileges`.
- Ports bind to `127.0.0.1` only.
- The API reads Google credentials from a read-only mount.

**Data**
- Only aggregate counts and sums leave BigQuery.
- Responses, logs and evaluation files hold no event rows or identifiers.
- Dimension values are mapped to a fixed bucket list before anything is shown.

## Measured operation

Measured on 2026-12-08 on an ARM laptop, with Ollama and `qwen3:8b` local and BigQuery in `US`. The sample sizes are small, so treat these as indications rather than benchmarks.

| Request | BigQuery jobs | Processed | End-to-end time |
| --- | --- | --- | --- |
| Holiday drop preset (overview, then the drill-down by device and medium) | 3 | 184.5 MiB | 16.6 s |
| Holiday funnel preset (overview and funnel) | 2 | 297.4 MiB | 11.7 s |
| Definition, rolling-date clarification, refusal | 0 | 0 | 3.0–4.0 s |

The planning call alone takes 4.0 s at p50 and 5.9 s at p95 (n=48, `eval/planners.py`). Through the Compose live overlay, with the model deliberately unloaded first, a definition answered in 12.4 s, model load included. The next zero-job questions took 3.2–4.4 s. The spec's 60-second request deadline and 30-second p95 aim were not approached. The 20-request sequential probe was not run, because it would process about 5 GiB.

## Compose live overlay check, 2026-12-08

Docker Desktop 29.10.1 on an ARM laptop, with Ollama on the host:

- All four services came up. `db`, `api` and `ui` report healthy, and `kb-init` exits 0 after migrating, creating `kb_app` and embedding 15 chunks. A rebuild reused all 15 vectors.
- `/readyz` reports `live`. The API runs as UID 10001, can read the mounted credentials file, and connects as `kb_app`. That login is refused when it tries to create a table. The database port is not published.
- A BigQuery dry run from inside the API container succeeds (147 MiB estimated, nothing billed).
- Definitions are answered through pgvector with no fallback warning. A rolling date asks for a period, and a request for identifiers is refused. Every request made 0 BigQuery jobs and every citation resolved.

## Operator checklist

- [ ] `uv run pytest -m "not live"` passes, and `uv run python -m eval.runner routes` reports 24/24.
- [ ] `BQ_PROJECT_ID=... uv run pytest -m live` passes: every template's dry run fits the cap.
- [ ] `BQ_PROJECT_ID=... uv run python -m eval.live_gold` reports 4/4 against `eval/live_gold.json`. This processes about 670 MiB.
- [ ] `ollama list` shows the configured `LLM_MODEL` and `EMBEDDING_MODEL`.
- [ ] Ask one question to load the model before a demo.

## Known gaps

- No authentication, TLS or multi-user isolation. Keep it on loopback.
