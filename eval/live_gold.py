"""Live gold cases (spec §10): the app's BigQuery results against independent references.

    BQ_PROJECT_ID=<billing project> uv run python -m eval.live_gold            # compare
    uv run python -m eval.live_gold --freeze eval/results/live-gold-<stamp>.json  # reviewed

Four cases on the holiday week (focus 2020-12-21 to 2020-12-27, baseline the week before):
overview, device breakdown, first-user medium breakdown and the ordered funnel. Each has a
reference query in `eval/live_reference/`, written by hand from spec §3 without the app's
templates or registry. Every query, reference and app, is dry-run first; the run stops before
any job starts if one would pass the per-job cap or all of them together the run cap.

The app must match its reference within the spec tolerances: integers exactly, dollars
within one cent. `--freeze REPORT` copies the reference aggregates of a reviewed, passing
report to `live_gold.json` with template and corpus versions, without querying again.
Later runs also compare against that file, so a change in the data, a reference or a
template shows up. Only aggregate counts and sums are
recorded, never event rows or identifiers. Opt-in only: never run in public CI.
"""

import argparse
import json
import os
import sys
import time
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from google.cloud import bigquery

from investigator.analytics.bigquery import MAX_BYTES_PER_JOB, BigQueryWarehouse, query_parameters
from investigator.analytics.contracts import QueryBudget
from investigator.analytics.registry import (
    LOCATION,
    TEMPLATE_VERSIONS,
    render_breakdown,
    render_funnel,
    render_overview,
)
from investigator.config import DEFAULT_KB_DIR
from investigator.domain import Breakdown, ComparisonWindows, DateWindow
from investigator.kb_store import corpus_version
from investigator.retrieval import load_corpus

EVAL_DIR = Path(__file__).resolve().parent
REFERENCE_DIR = EVAL_DIR / "live_reference"
GOLD_FILE = EVAL_DIR / "live_gold.json"
RESULTS_DIR = EVAL_DIR / "results"
WINDOWS = ComparisonWindows.for_focus(DateWindow(date(2020, 12, 21), date(2020, 12, 27)))
RUN_CAP_BYTES = 2 * 2**30  # the approved run is about 0.7 GiB; this leaves room, no more
CENT = Decimal("0.01")
DIMENSIONS = {"device": Breakdown.DEVICE, "medium": Breakdown.FIRST_USER_MEDIUM}
OVERVIEW_FIELDS = (
    "purchase_events",
    "recorded_revenue_usd",
    "missing_revenue_rows",
    "duplicate_transaction_rows",
    "sessions",
    "invalid_key_starts",
)
FUNNEL_FIELDS = (
    "started",
    "viewed",
    "carted",
    "checked_out",
    "purchased",
    "purchase_sessions_skipping_stage",
)
BUCKET_FIELDS = ("purchase_events", "recorded_revenue_usd", "missing_revenue_rows")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--freeze",
        type=Path,
        metavar="REPORT",
        help="copy a reviewed, passing report's references to live_gold.json (no queries)",
    )
    parser.add_argument("--max-total-bytes", type=int, default=RUN_CAP_BYTES)
    args = parser.parse_args()
    if args.freeze:
        report = json.loads(args.freeze.read_text(encoding="utf-8"))
        if report.get("suite") != "live-gold" or not report["passed"]:
            sys.exit("Not frozen: that report is not a passing live gold run.")
        GOLD_FILE.write_text(json.dumps(frozen(report), indent=2) + "\n", encoding="utf-8")
        sys.exit(f"Froze {GOLD_FILE.relative_to(EVAL_DIR.parent)} from {args.freeze.name}")
    project = os.environ.get("BQ_PROJECT_ID", "").strip()
    if not project:
        sys.exit("Set BQ_PROJECT_ID to the BigQuery billing project (never committed).")
    client = bigquery.Client(project=project, location=LOCATION)
    report = run(client, args.max_total_bytes)
    path = write(report)
    print(report["summary_markdown"])
    print(f"\nWrote {path.relative_to(EVAL_DIR.parent)}")
    sys.exit(0 if report["passed"] else 1)


# Planning: dry-run everything before any job runs --------------------------------------


def reference_parameters() -> list[bigquery.ScalarQueryParameter]:
    days = {
        "baseline_start": WINDOWS.baseline.start,
        "baseline_end": WINDOWS.baseline.end,
        "focus_start": WINDOWS.focus.start,
        "focus_end": WINDOWS.focus.end,
    }
    return [bigquery.ScalarQueryParameter(name, "DATE", day) for name, day in days.items()]


def app_queries() -> dict[str, Any]:
    return {
        "overview": render_overview(WINDOWS),
        "device": render_breakdown(WINDOWS, Breakdown.DEVICE),
        "medium": render_breakdown(WINDOWS, Breakdown.FIRST_USER_MEDIUM),
        "funnel": render_funnel(WINDOWS),
    }


def dry_run(client: bigquery.Client, sql: str, parameters: list[Any]) -> int:
    config = bigquery.QueryJobConfig(
        dry_run=True, use_query_cache=False, query_parameters=parameters
    )
    return client.query(sql, job_config=config).total_bytes_processed or 0


def plan_bytes(client: bigquery.Client, max_total: int) -> dict[str, int]:
    estimates = {}
    for case in ("overview", "device", "medium", "funnel"):
        sql = (REFERENCE_DIR / f"{case}.sql").read_text(encoding="utf-8")
        estimates[f"reference:{case}"] = dry_run(client, sql, reference_parameters())
    for case, query in app_queries().items():
        estimates[f"app:{case}"] = dry_run(client, query.sql, query_parameters(query))
    over = [name for name, size in estimates.items() if size > MAX_BYTES_PER_JOB]
    if over or sum(estimates.values()) > max_total:
        sys.exit(f"Stopped before any job: estimates {estimates} exceed the caps.")
    return estimates


# Running -------------------------------------------------------------------------------


def run_reference(client: bigquery.Client, case: str) -> tuple[list[dict[str, Any]], dict]:
    sql = (REFERENCE_DIR / f"{case}.sql").read_text(encoding="utf-8")
    config = bigquery.QueryJobConfig(
        use_query_cache=False,
        maximum_bytes_billed=MAX_BYTES_PER_JOB,
        query_parameters=reference_parameters(),
        labels={"app": "carttrace", "purpose": "live-gold-reference"},
    )
    started = time.perf_counter()
    job = client.query(sql, job_config=config)
    rows = [dict(row.items()) for row in job.result(timeout=60)]
    stats = {
        "processed_bytes": job.total_bytes_processed,
        "latency_s": round(time.perf_counter() - started, 2),
    }
    return rows, stats


def reference_values(case: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Shape reference rows like the app's results: {period: {field: value}} or buckets."""
    if case == "overview":
        return {row["period"]: {f: _plain(row[f]) for f in OVERVIEW_FIELDS} for row in rows}
    if case == "funnel":
        values: dict[str, dict[str, Any]] = {
            period: dict.fromkeys(FUNNEL_FIELDS, 0) for period in ("baseline", "focus")
        }
        for row in rows:
            values[row["period"]][row["stage"]] = row["n"]
        return values
    buckets: dict[str, dict[str, Any]] = {"baseline": {}, "focus": {}}
    for row in rows:
        buckets[row["period"]][row["bucket"]] = {f: _plain(row[f]) for f in BUCKET_FIELDS}
    return buckets


def app_values(warehouse: BigQueryWarehouse, case: str) -> tuple[dict[str, Any], dict]:
    budget = QueryBudget.starting_now(60.0)
    started = time.perf_counter()
    if case == "overview":
        result = warehouse.get_overview(WINDOWS, budget)
        values = {
            period: {f: _plain(getattr(totals, f)) for f in OVERVIEW_FIELDS}
            for period, totals in (("baseline", result.baseline), ("focus", result.focus))
        }
    elif case == "funnel":
        result = warehouse.get_funnel(WINDOWS, budget)
        values = {
            period: {f: getattr(counts, f) for f in FUNNEL_FIELDS}
            for period, counts in (("baseline", result.baseline), ("focus", result.focus))
        }
    else:
        result = warehouse.get_breakdown(WINDOWS, DIMENSIONS[case], budget)
        values = {
            period: {
                bucket.bucket: {f: _plain(getattr(bucket, f)) for f in BUCKET_FIELDS}
                for bucket in buckets
            }
            for period, buckets in (("baseline", result.baseline), ("focus", result.focus))
        }
    stats = {
        "template_version": result.template_version,
        "processed_bytes": budget.processed_bytes,
        "latency_s": round(time.perf_counter() - started, 2),
    }
    return values, stats


def differences(case: str, want: dict[str, Any], got: dict[str, Any]) -> list[str]:
    """Spec §10 tolerances. Breakdown buckets absent on one side count as all zeros."""
    problems = []
    for period in ("baseline", "focus"):
        if case in ("overview", "funnel"):
            pairs = {"": (want.get(period, {}), got.get(period, {}))}
        else:
            names = set(want.get(period, {})) | set(got.get(period, {}))
            zero = dict.fromkeys(BUCKET_FIELDS, 0)
            pairs = {
                f"{name}.": (want[period].get(name, zero), got[period].get(name, zero))
                for name in sorted(names)
            }
        for prefix, (expected, actual) in pairs.items():
            for field_name, value in expected.items():
                other = actual.get(field_name)
                if not _close(field_name, value, other):
                    problems.append(f"{period}.{prefix}{field_name}: {value} vs {other}")
    return problems


def _close(field_name: str, expected: Any, actual: Any) -> bool:
    if actual is None:
        return expected is None
    if field_name.endswith("_usd"):
        return abs(Decimal(str(expected)) - Decimal(str(actual))) <= CENT
    return expected == actual


def _plain(value: Any) -> Any:
    return str(value) if isinstance(value, Decimal) else value


def run(client: bigquery.Client, max_total: int) -> dict[str, Any]:
    estimates = plan_bytes(client, max_total)
    warehouse = BigQueryWarehouse(client)
    gold = json.loads(GOLD_FILE.read_text(encoding="utf-8")) if GOLD_FILE.exists() else None
    cases = []
    for case in ("overview", "device", "medium", "funnel"):
        rows, ref_stats = run_reference(client, case)
        reference = reference_values(case, rows)
        app, app_stats = app_values(warehouse, case)
        problems = differences(case, reference, app)
        frozen_problems = differences(case, gold["cases"][case]["reference"], app) if gold else None
        cases.append(
            {
                "id": case,
                "passed": not problems and not frozen_problems,
                "mismatches": problems,
                "mismatches_vs_frozen": frozen_problems,
                "reference": reference,
                "app": app,
                "reference_stats": ref_stats,
                "app_stats": app_stats,
            }
        )
    report = {
        "suite": "live-gold",
        "run_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "location": LOCATION,
        "windows": {
            name: {"start": window.start.isoformat(), "end": window.end.isoformat()}
            for name, window in (("baseline", WINDOWS.baseline), ("focus", WINDOWS.focus))
        },
        "template_versions": {str(k): v for k, v in TEMPLATE_VERSIONS.items()},
        "corpus_version": corpus_version(load_corpus(DEFAULT_KB_DIR)),
        "dry_run_bytes": estimates,
        "processed_bytes": sum(
            (c["reference_stats"]["processed_bytes"] or 0) + c["app_stats"]["processed_bytes"]
            for c in cases
        ),
        "compared_with_frozen": gold is not None,
        "passed": all(c["passed"] for c in cases),
        "cases": cases,
    }
    report["summary_markdown"] = markdown(report)
    return report


def frozen(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "frozen_at": report["run_at"],
        "location": report["location"],
        "windows": report["windows"],
        "template_versions": report["template_versions"],
        "corpus_version": report["corpus_version"],
        "note": "Reviewed aggregate outputs of the independent reference queries. No rows or IDs.",
        "cases": {
            case["id"]: {
                "reference_query": f"eval/live_reference/{case['id']}.sql",
                "reference": case["reference"],
            }
            for case in report["cases"]
        },
    }


def markdown(report: dict[str, Any]) -> str:
    mib = 2**20
    lines = [
        f"# Live gold cases ({report['run_at']})",
        "",
        f"Focus {report['windows']['focus']['start']} to {report['windows']['focus']['end']}, "
        f"baseline the 7 days before. BigQuery location {report['location']}. Integers exact, "
        "dollars within one cent. "
        + ("Also compared with the frozen references." if report["compared_with_frozen"] else ""),
        "",
        f"Result: **{sum(c['passed'] for c in report['cases'])}/{len(report['cases'])}** match. "
        f"Processed {report['processed_bytes'] / mib:.1f} MiB in all.",
        "",
        "| Case | Match | App template | App MiB | App latency | Reference latency |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for case in report["cases"]:
        app = case["app_stats"]
        lines.append(
            f"| {case['id']} | {'yes' if case['passed'] else 'no'} | {app['template_version']} "
            f"| {app['processed_bytes'] / mib:.1f} | {app['latency_s']} s "
            f"| {case['reference_stats']['latency_s']} s |"
        )
    for case in report["cases"]:
        problems = case["mismatches"] + (case["mismatches_vs_frozen"] or [])
        if problems:
            lines += ["", f"## Mismatches: {case['id']}", "", *(f"- {p}" for p in problems)]
    return "\n".join(lines)


def write(report: dict[str, Any]) -> Path:
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = report["run_at"].replace(":", "").replace("-", "")
    path = RESULTS_DIR / f"live-gold-{stamp}.json"
    path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    path.with_suffix(".md").write_text(report["summary_markdown"] + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    main()
