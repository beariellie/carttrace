"""Offline evaluation harness (spec §10).

Two suites run separately, so the retrieval benchmark stays independent of the fixture
planner's inputs:

    uv run python -m eval.runner routes      # 24 spec + 2 question-grain route cases
    uv run python -m eval.runner retrieval   # 10 held-out definition paraphrases
    uv run python -m eval.runner planners --models ollama:qwen3:4b ollama:qwen3:8b

The planners suite compares planning models on the same prompt; see `eval/planners.py`.

Expected values in `eval/cases.jsonl` were calculated by hand from the synthetic inputs,
not by the application's metric code, and the citation check here is independent of the
application's own validator. Results go to `eval/results/` (git-ignored) as JSON plus a
Markdown summary. The route suite exits non-zero on any failed case. The retrieval suite
does so only with `--require-target`, because keyword and embedding backends are reported
separately.
"""

import argparse
import json
import os
import platform
import re
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from investigator.config import DEFAULT_KB_DIR, RETRIEVAL_TIMEOUT_S, Settings, build_investigator
from investigator.contracts import InvestigationRequest, InvestigationResponse
from investigator.domain import Mode
from investigator.fixture import FIXTURE_VERSION
from investigator.kb_store import corpus_version
from investigator.render import MIN_STEP_DENOMINATOR
from investigator.retrieval import (
    KeywordRetriever,
    RetrievalError,
    RetrievalQuery,
    Retriever,
    load_corpus,
)

EVAL_DIR = Path(__file__).resolve().parent
RESULTS_DIR = EVAL_DIR / "results"
ROUTE_CASES = EVAL_DIR / "cases.jsonl"
# Added after review: the answer must stay on the metric or segment the question names.
# Kept apart from the 24 spec cases, which the planner comparison also uses as its tuning set.
GRAIN_CASES = EVAL_DIR / "question_grain_cases.jsonl"
RETRIEVAL_CASES = EVAL_DIR / "retrieval_cases.jsonl"
WAREHOUSE_STAGES = ("overview", "breakdown", "funnel")
RETRIEVAL_TARGET = Decimal("0.9")  # at least 9 of 10 paraphrases hit the top four
# Tolerances from spec §10: integers exact, dollars within a cent, rates within 0.1 points.
INTEGER_FIELDS = ("purchase_events", "sessions")


@dataclass
class CaseResult:
    id: str
    category: str
    passed: bool = True
    failures: list[str] = field(default_factory=list)
    metric_checks: int = 0
    metric_passed: int = 0
    tool_calls: int = 0
    latency_ms: float = 0.0

    def fail(self, message: str) -> None:
        self.passed = False
        self.failures.append(message)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("suite", choices=["routes", "retrieval", "planners"])
    parser.add_argument("--mode", choices=["fixture"], default="fixture")
    parser.add_argument(
        "--backend",
        choices=["keyword", "pgvector"],
        default="keyword",
        help="retrieval suite only: pgvector reads DATABASE_URL",
    )
    parser.add_argument("--embedder", choices=["ollama", "hashing"], default="ollama")
    parser.add_argument(
        "--require-target",
        action="store_true",
        help="retrieval suite only: exit non-zero below the 9/10 hit-rate target",
    )
    parser.add_argument(
        "--min-hits",
        type=int,
        help="retrieval suite only: exit non-zero below this accepted baseline (a regression)",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=["ollama:qwen3:4b"],
        help="planners suite only: local models as ollama:<model>",
    )
    args = parser.parse_args()
    if args.suite == "routes":
        report = run_routes()
    elif args.suite == "retrieval":
        report = run_retrieval(args.backend, args.embedder)
    else:
        from eval.planners import run_planners

        report = run_planners(args.models, read_jsonl, base_report, percentiles)
    path = write_report(report)
    print(report["summary_markdown"])
    print(f"\nWrote {path.relative_to(EVAL_DIR.parent)}")
    gated = args.suite == "routes" or args.require_target
    regressed = args.min_hits is not None and report.get("hits", 0) < args.min_hits
    if regressed:
        print(f"Retrieval regressed below the accepted baseline of {args.min_hits} hits.")
    sys.exit(1 if (gated and not report["passed"]) or regressed else 0)


# Route suite ---------------------------------------------------------------------------


def run_routes() -> dict[str, Any]:
    cases = read_jsonl(ROUTE_CASES) + read_jsonl(GRAIN_CASES)
    investigator = build_investigator(Settings(mode=Mode.FIXTURE, kb_dir=DEFAULT_KB_DIR))
    results = []
    for case in cases:
        started = time.perf_counter()
        response = investigator.investigate(InvestigationRequest(**case["request"]), uuid4())
        elapsed = (time.perf_counter() - started) * 1000
        result = check_route(case, response)
        result.latency_ms = round(elapsed, 2)
        results.append(result)
    return route_report(cases, results)


def check_route(case: dict[str, Any], response: InvestigationResponse) -> CaseResult:
    expect = case["expect"]
    result = CaseResult(case["id"], case["category"], tool_calls=response.execution.tool_calls)
    if response.status.value != expect["status"]:
        result.fail(f"status {response.status.value}, expected {expect['status']}")
    intent = response.intent.value if response.intent else None
    if intent != expect["intent"]:
        result.fail(f"intent {intent}, expected {expect['intent']}")
    calls = warehouse_calls(response)
    if calls != expect["calls"]:
        result.fail(f"calls {calls}, expected {expect['calls']}")
    if response.execution.tool_calls > len(expect["calls"]):
        result.fail(f"policy: {response.execution.tool_calls} jobs, allowed {len(expect['calls'])}")
    decisions = [stage.detail for stage in response.execution.stages if stage.name == "decide"]
    if decisions != expect["decisions"]:
        result.fail(f"decisions {decisions}, expected {expect['decisions']}")
    codes = {warning.code.value for warning in response.warnings}
    if missing := [code for code in expect["warnings"] if code not in codes]:
        result.fail(f"missing warnings {missing}")
    for text in expect["display"]:
        if text not in response.answer:
            result.fail(f"answer lacks {text!r}")
    cited = {source.chunk_id for source in response.sources if source.chunk_id}
    if missing := [chunk for chunk in expect.get("sources", []) if chunk not in cited]:
        result.fail(f"missing sources {missing}")
    for reference in expect["reference"]:
        result.metric_checks += 1
        if message := check_reference(response, reference):
            result.fail(message)
        else:
            result.metric_passed += 1
    for message in citation_failures(response):
        result.fail(message)
    return result


def warehouse_calls(response: InvestigationResponse) -> list[str]:
    calls = []
    for stage in response.execution.stages:
        if stage.name in WAREHOUSE_STAGES:
            calls.append(
                f"{stage.name}:{stage.detail}" if stage.name == "breakdown" else stage.name
            )
    return calls


def check_reference(response: InvestigationResponse, reference: dict[str, str]) -> str | None:
    kind, _, dimension = reference["evidence"].partition(":")
    evidence = [
        item
        for item in response.evidence
        if item.kind == kind and (not dimension or getattr(item, "dimension", None) == dimension)
    ]
    label = f"{reference['evidence']}/{reference['row']}/{reference['field']}"
    if len(evidence) != 1:
        return f"{label}: expected one evidence table, found {len(evidence)}"
    row = next((row for row in evidence[0].rows if key_of(row) == reference["row"]), None)
    if row is None:
        return f"{label}: row missing"
    actual = getattr(row, reference["field"], None)
    expected = Decimal(reference["value"])
    if actual is None:
        return f"{label}: value missing"
    tolerance = tolerance_for(reference)
    if abs(Decimal(actual) - expected) > tolerance:
        return f"{label}: {actual}, expected {expected} ± {tolerance}"
    return None


def tolerance_for(reference: dict[str, str]) -> Decimal:
    name = reference["field"]
    if name.endswith(("_pct", "_pp")):
        return Decimal("0.1")
    if "revenue" in name or reference["row"] == "purchase_revenue_usd":
        return Decimal("0.01")
    return Decimal(0)


def key_of(row: Any) -> str:
    """The row identity a citation names: metric, bucket or funnel stage."""
    for name in ("metric", "bucket", "stage"):
        if hasattr(row, name):
            return str(getattr(row, name))
    raise ValueError(f"unknown row type {type(row).__name__}")


# Numbers a claim may show without a row citation: documented policy, not measurements.
POLICY_CONSTANTS = {Decimal(MIN_STEP_DENOMINATOR)}
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
DIRECTION = re.compile(r"\b(rose|fell|up|down)\b")
SIGNED_FIELD = re.compile(r"(^|_)(delta|change_pp)$")


def numbers_in(text: str) -> set[Decimal]:
    return {Decimal(match.replace(",", "")) for match in NUMBER.findall(text)}


def citation_failures(response: InvestigationResponse) -> list[str]:
    """Every reference resolves, and the claim shows what it cites, in the right direction.

    A claim that cites a row field must display that value (sign dropped, as written) and,
    for a change, use a direction word that matches its sign. So a claim that keeps a valid
    reference but says "rose by 900,000" fails, as does one that substitutes another value.
    """
    failures = []
    source_ids = {source.id for source in response.sources}
    evidence = {item.id: item for item in response.evidence}
    for claim in response.claims:
        row_refs = 0
        shown = numbers_in(claim.text)
        for ref in claim.refs:
            if ref.source_id not in source_ids and ref.source_id not in evidence:
                failures.append(f"{claim.claim_id}: unknown source {ref.source_id}")
                continue
            if ref.row_key is None:
                continue
            table = evidence.get(ref.source_id)
            row = table and next((r for r in table.rows if key_of(r) == ref.row_key), None)
            if row is None:
                failures.append(f"{claim.claim_id}: {ref.source_id}/{ref.row_key} does not resolve")
                continue
            row_refs += 1
            if ref.field is None:
                continue  # a whole row, e.g. revenue whose amounts are all missing
            value = getattr(row, ref.field.value, None)
            if value is None:
                failures.append(f"{claim.claim_id}: {ref.source_id}/{ref.row_key} does not resolve")
                continue
            if abs(Decimal(value)) not in shown:
                failures.append(f"{claim.claim_id}: does not show its cited value {value}")
            direction = DIRECTION.search(claim.text)
            if SIGNED_FIELD.search(ref.field.value) and value and direction:
                rising = direction.group(1) in {"rose", "up"}
                if rising != (Decimal(value) > 0):
                    failures.append(
                        f"{claim.claim_id}: says {direction.group(1)!r} but cites {value}"
                    )
        measured = shown - POLICY_CONSTANTS
        if measured and response.intent and response.intent.value != "definition" and not row_refs:
            failures.append(f"{claim.claim_id}: numeric claim without a row citation")
    if len({claim.claim_id for claim in response.claims}) != len(response.claims):
        failures.append("duplicate claim IDs")
    return failures


def route_report(cases: list[dict[str, Any]], results: list[CaseResult]) -> dict[str, Any]:
    passed = sum(result.passed for result in results)
    intents = sum(not any(f.startswith("intent") for f in r.failures) for r in results)
    metric_checks = sum(result.metric_checks for result in results)
    metric_passed = sum(result.metric_passed for result in results)
    citation_bad = sum(
        any("citation" in f or "resolve" in f or "unknown source" in f for f in r.failures)
        for r in results
    )
    policy = sum(any(f.startswith("policy") for f in r.failures) for r in results)
    latencies = [result.latency_ms for result in results]
    by_category = Counter(result.category for result in results)
    passed_by_category = Counter(result.category for result in results if result.passed)
    summary = {
        "cases_passed": f"{passed}/{len(results)}",
        "intent_accuracy": f"{intents}/{len(results)}",
        "metric_accuracy": f"{metric_passed}/{metric_checks}",
        "citation_integrity": f"{len(results) - citation_bad}/{len(results)}",
        "policy_failures": policy,
        "warehouse_jobs": sum(result.tool_calls for result in results),
        "latency_ms": percentiles(latencies),
        "cost_usd": "0 (fixture mode, no external calls)",
        "categories": {
            name: f"{passed_by_category[name]}/{count}" for name, count in by_category.items()
        },
        "not_measured": [
            "live gold cases (opt-in, need BigQuery)",
            "planner model comparison (needs the model planner adapter)",
            "schema-repair rate and token counts (no model in fixture mode)",
        ],
    }
    report = base_report("routes")
    report |= {
        "passed": passed == len(results),
        "summary": summary,
        "cases": [vars(result) for result in results],
    }
    report["summary_markdown"] = routes_markdown(report, results)
    return report


def routes_markdown(report: dict[str, Any], results: list[CaseResult]) -> str:
    summary = report["summary"]
    latency = summary["latency_ms"]
    lines = [
        f"# Route evaluation ({report['mode']} mode, {report['run_at']})",
        "",
        "| Measure | Result |",
        "| --- | --- |",
        f"| Cases passed | {summary['cases_passed']} |",
        f"| Intent accuracy | {summary['intent_accuracy']} |",
        f"| Metric checks within tolerance | {summary['metric_accuracy']} |",
        f"| Citation integrity | {summary['citation_integrity']} |",
        f"| Policy failures | {summary['policy_failures']} |",
        f"| Warehouse jobs (synthetic) | {summary['warehouse_jobs']} |",
        f"| Latency p50 / p95 (n={latency['n']}) | {latency['p50']} ms / {latency['p95']} ms |",
        f"| Cost | {summary['cost_usd']} |",
        "",
        "By category: " + ", ".join(f"{k} {v}" for k, v in summary["categories"].items()) + ".",
        "",
        "Not measured: " + "; ".join(summary["not_measured"]) + ".",
        "",
        f"Planner `{report['planner']}`, fixture `{report['fixture_version']}`, "
        f"corpus `{report['corpus_version']}`, {report['environment']}.",
    ]
    failed = [result for result in results if not result.passed]
    if failed:
        lines += ["", "## Failures", ""]
        lines += [f"- `{result.id}`: {'; '.join(result.failures)}" for result in failed]
    return "\n".join(lines)


# Retrieval suite -----------------------------------------------------------------------


def run_retrieval(backend: str, embedder_name: str) -> dict[str, Any]:
    cases = read_jsonl(RETRIEVAL_CASES)
    retriever, label = build_retriever(backend, embedder_name)
    results = []
    for case in cases:
        started = time.perf_counter()
        try:
            found = retriever.search(RetrievalQuery(case["question"], topics=()))
            ids, error = [chunk.chunk_id for chunk in found.chunks], None
        except RetrievalError as failure:  # a backend failure counts as a miss, not a crash
            ids, error = [], str(failure)
        elapsed = (time.perf_counter() - started) * 1000
        hit = any(chunk in ids for chunk in case["expected_any"])
        results.append(
            {
                "id": case["id"],
                "hit": hit,
                "top_four": ids,
                "error": error,
                "latency_ms": round(elapsed, 2),
            }
        )
    hits = sum(result["hit"] for result in results)
    rate = Decimal(hits) / len(results)
    report = base_report("retrieval")
    report |= {
        "passed": rate >= RETRIEVAL_TARGET,
        "hits": hits,
        "backend": label,
        "summary": {
            "hit_rate": f"{hits}/{len(results)}",
            "target": f"{RETRIEVAL_TARGET * len(results):.0f}/{len(results)}",
            "latency_ms": percentiles([result["latency_ms"] for result in results]),
        },
        "cases": results,
    }
    lines = [
        f"# Retrieval evaluation ({label}, {report['run_at']})",
        "",
        "Question text only (no planner topic). A hit is at least one expected chunk "
        "in the top four.",
        "",
        f"Hit rate: **{hits}/{len(results)}** (target {report['summary']['target']}, "
        f"{'met' if report['passed'] else 'not met'}). "
        f"Corpus `{report['corpus_version']}`.",
        "",
        "| Case | Hit | Top four |",
        "| --- | --- | --- |",
        *(f"| `{r['id']}` | {'yes' if r['hit'] else 'no'} | {found_text(r)} |" for r in results),
    ]
    report["summary_markdown"] = "\n".join(lines)
    return report


def found_text(result: dict[str, Any]) -> str:
    return ", ".join(result["top_four"]) or result["error"] or "nothing relevant"


def build_retriever(backend: str, embedder_name: str) -> tuple[Retriever, str]:
    chunks = load_corpus(DEFAULT_KB_DIR)
    if backend == "keyword":
        return KeywordRetriever(chunks), "keyword/tag search"
    from investigator.embeddings import HashingEmbedder, OllamaEmbedder
    from investigator.kb_store import PgVectorRetriever

    conninfo = os.environ.get("DATABASE_URL")
    if not conninfo:
        sys.exit("Set DATABASE_URL to a seeded knowledge base for the pgvector backend.")
    embedder = (
        HashingEmbedder()
        if embedder_name == "hashing"
        else OllamaEmbedder(
            os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"),
            os.environ.get("EMBEDDING_MODEL", "nomic-embed-text"),
            timeout_s=RETRIEVAL_TIMEOUT_S,
        )
    )
    return PgVectorRetriever(
        conninfo, embedder, RETRIEVAL_TIMEOUT_S
    ), f"pgvector with {embedder.model}"


# Shared --------------------------------------------------------------------------------


def base_report(suite: str) -> dict[str, Any]:
    return {
        "suite": suite,
        "mode": "fixture",
        "run_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "planner": "fixture-rules",
        "fixture_version": FIXTURE_VERSION,
        "corpus_version": corpus_version(load_corpus(DEFAULT_KB_DIR)),
        "environment": (
            f"Python {platform.python_version()} on {platform.system()} {platform.machine()}"
        ),
    }


def percentiles(values: list[float]) -> dict[str, Any]:
    if not values:  # e.g. every call failed before timing started
        return {"n": 0, "p50": None, "p95": None}
    ordered = sorted(values)
    p95 = (
        statistics.quantiles(ordered, n=20, method="inclusive")[18]
        if len(ordered) > 1
        else ordered[0]
    )
    return {"n": len(ordered), "p50": round(statistics.median(ordered), 2), "p95": round(p95, 2)}


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as file:
        cases = [json.loads(line) for line in file if line.strip()]
    ids = [case["id"] for case in cases]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path.name}: case IDs must be unique")
    return cases


def write_report(report: dict[str, Any]) -> Path:
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = report["run_at"].replace(":", "").replace("-", "")
    path = RESULTS_DIR / f"{report['suite']}-{stamp}.json"
    path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    path.with_suffix(".md").write_text(report["summary_markdown"] + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    main()
