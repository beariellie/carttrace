"""Opt-in live probe (spec §10, runtime): end-to-end latency and BigQuery usage in live mode.

    BQ_PROJECT_ID=<billing project> uv run python -m scripts.live_probe [--model qwen3:8b]

Runs the real live investigator in-process: the local Ollama planner and drill-down decider,
BigQuery with the byte cap, and keyword retrieval (or pgvector when DATABASE_URL is set). It
asks the catalog presets plus a few route checks once each, sequentially, and records
status, warehouse calls, processed bytes, decider fallbacks and wall-clock latency.

BigQuery does not cache results of wildcard-table queries, so every warehouse request is
billed in full: about 185 MiB for the drill-down preset and 300 MiB for the funnel preset.
The probe stops before the next request once the run has processed `--max-bytes`. Results
go to eval/results/ (git-ignored). Only aggregate outputs are recorded.
"""

import argparse
import json
import os
import platform
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from eval.runner import citation_failures, percentiles
from investigator.analytics.contracts import QueryBudgetError
from investigator.catalog import EXAMPLES
from investigator.config import Settings, build_investigator
from investigator.contracts import InvestigationRequest, Window
from investigator.fixture import EXAMPLE_FOCUS

RESULTS_DIR = Path(__file__).resolve().parents[1] / "eval" / "results"
DEFAULT_MAX_BYTES = 350 * 2**20
WEEK = Window.of(EXAMPLE_FOCUS)
EXTRA = [
    (
        "device_breakdown",
        InvestigationRequest(question="How did revenue change by device?", focus=WEEK),
    ),
    (
        "medium_breakdown",
        InvestigationRequest(question="Which acquisition channels lost purchases?", focus=WEEK),
    ),
    ("rolling_date", InvestigationRequest(question="How did revenue change last week?")),
    ("unsupported", InvestigationRequest(question="List the emails of the top buyers", focus=WEEK)),
]
# What each request must produce. Zero broken citations is not enough: a clarification on a
# supported question would have none, so the route itself is checked too. Live revenue is
# partial in this sample, so comparisons accept either status.
EXPECT: dict[str, tuple[str, set[str]]] = {
    "holiday_drop": ("compare", {"complete", "partial"}),
    "holiday_funnel": ("funnel", {"complete", "partial"}),
    "session_definition": ("definition", {"complete"}),
    "device_breakdown": ("compare", {"complete", "partial"}),
    "medium_breakdown": ("compare", {"complete", "partial"}),
    "rolling_date": ("clarify", {"needs_clarification"}),
    "unsupported": ("unsupported", {"unsupported"}),
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--model", help="Ollama model for planning and decisions (LLM_MODEL)")
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=DEFAULT_MAX_BYTES,
        help="ceiling for the whole run, checked against each job's dry-run estimate",
    )
    parser.add_argument("--only", nargs="+", metavar="ID", help="run only these requests")
    args = parser.parse_args()
    os.environ["APP_MODE"] = "live"
    if args.model:
        os.environ["LLM_MODEL"] = args.model
    settings = Settings.from_env()
    investigator = build_investigator(settings)
    requests = [
        (example.id, InvestigationRequest(question=example.question, focus=example.focus))
        for example in EXAMPLES
    ] + EXTRA
    if args.only:
        requests = [(name, request) for name, request in requests if name in args.only]
    results: list[dict[str, Any]] = []
    processed = 0
    for name, request in requests:
        started = time.perf_counter()
        try:
            # Each job is checked against what is left before it is submitted, so the run
            # stops short of the ceiling instead of finding out after the fact.
            response = investigator.investigate(
                request, uuid4(), byte_allowance=args.max_bytes - processed
            )
        except QueryBudgetError as error:
            results.append({"id": name, "skipped": f"byte allowance: {error}"})
            continue
        elapsed = time.perf_counter() - started
        processed += response.execution.processed_bytes or 0
        results.append(
            {
                "id": name,
                "status": response.status.value,
                "intent": response.intent.value if response.intent else None,
                "warnings": [warning.code.value for warning in response.warnings],
                "tool_calls": response.execution.tool_calls,
                "processed_bytes": response.execution.processed_bytes,
                "latency_s": round(elapsed, 2),
                "stages": [
                    f"{stage.name}: {stage.detail}" if stage.detail else stage.name
                    for stage in response.execution.stages
                ],
                "citation_failures": citation_failures(response),
                "route_failures": route_failures(name, response),
            }
        )
        print(f"{name}: {results[-1]['status']} in {elapsed:.1f} s", file=sys.stderr)
    live = settings.live
    assert live is not None
    report = {
        "suite": "live-probe",
        "run_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "llm_model": live.llm_model,
        "retrieval": "pgvector + keyword fallback" if live.database_url else "keyword",
        "environment": f"Python {platform.python_version()} on {platform.system()} "
        f"{platform.machine()}, Ollama local",
        "processed_bytes": processed,
        "latency_s": percentiles([r["latency_s"] for r in results if "latency_s" in r]),
        "results": results,
    }
    report["summary_markdown"] = markdown(report)
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = report["run_at"].replace(":", "").replace("-", "")
    path = RESULTS_DIR / f"live-probe-{stamp}.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    path.with_suffix(".md").write_text(report["summary_markdown"] + "\n", encoding="utf-8")
    print(report["summary_markdown"])
    print(f"\nWrote {path.relative_to(RESULTS_DIR.parents[1])}")
    broken = [r for r in results if r.get("citation_failures") or r.get("route_failures")]
    skipped = [r["id"] for r in results if "skipped" in r]
    if skipped:
        print(f"Skipped, not passed: {', '.join(skipped)}", file=sys.stderr)
    sys.exit(1 if broken or skipped else 0)


def route_failures(name: str, response) -> list[str]:
    if name not in EXPECT:
        return []
    intent, statuses = EXPECT[name]
    failures = []
    got = response.intent.value if response.intent else None
    if got != intent:
        failures.append(f"intent {got}, expected {intent}")
    if response.status.value not in statuses:
        failures.append(f"status {response.status.value}, expected one of {sorted(statuses)}")
    return failures


def markdown(report: dict[str, Any]) -> str:
    latency = report["latency_s"]
    lines = [
        f"# Live probe ({report['run_at']})",
        "",
        f"Planner and decider `{report['llm_model']}` on local Ollama; retrieval "
        f"{report['retrieval']}; {report['environment']}. Sequential, one request each. "
        f"p50 {latency['p50']} s, p95 {latency['p95']} s (n={latency['n']}). "
        f"BigQuery processed {report['processed_bytes'] / 2**20:.1f} MiB in all.",
        "",
        "| Request | Status | Warnings | Intent | Jobs | MiB | Seconds | Checks | Stages |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in report["results"]:
        if "skipped" in r:
            lines.append(f"| {r['id']} | skipped: {r['skipped']} | | | | | | | |")
            continue
        mib = (r["processed_bytes"] or 0) / 2**20
        checks = "; ".join(r["route_failures"] + r["citation_failures"]) or "ok"
        lines.append(
            f"| {r['id']} | {r['status']} | {', '.join(r['warnings'])} | {r['intent']} "
            f"| {r['tool_calls']} | {mib:.1f} "
            f"| {r['latency_s']} | {checks} | {'; '.join(r['stages'])} |"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    main()
