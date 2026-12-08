"""Planner comparison (spec §11): the same prompt and schema across local Ollama models.

    uv run python -m eval.runner planners --models ollama:qwen3:4b ollama:qwen3:8b

Two case sets, scored separately:

- tuning: the 24 route cases in `cases.jsonl`. The planning prompt was adjusted while
  looking at local-model results on these, so they flatter every model a little.
- held_out: the 24 cases in `planner_cases.jsonl`, written before the prompt was frozen and
  never used to change it. This is the honest accuracy figure.

Each case runs the real `ModelPlanner`, server precedence rules included, and grades the
resulting plan field by field. The drill-down decider is checked on the fixture's two
decision points, as agreement with the deterministic rule decider (not as ground truth).

Everything runs on the local Ollama server: no API keys, no network calls, and no cost.
"""

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from investigator.analytics.contracts import QueryBudget
from investigator.config import DEFAULT_OLLAMA_URL
from investigator.contracts import InvestigationRequest
from investigator.domain import Breakdown, Plan
from investigator.drilldown import DrillDownContext, ModelDrillDown, RuleDrillDown
from investigator.evidence import breakdown_evidence, overview_evidence
from investigator.fixture import HOLIDAY_DROP, FixtureWarehouse
from investigator.models import CallTrace, ModelUnavailableError, StructuredModel, build_model
from investigator.planner import (
    DRAFT_SCHEMA,
    SYSTEM_PROMPT,
    ModelPlanner,
    PlannerUnavailableError,
    planning_prompt,
)

EVAL_DIR = Path(__file__).resolve().parent
ROUTE_CASES = EVAL_DIR / "cases.jsonl"
PLANNER_CASES = EVAL_DIR / "planner_cases.jsonl"
WARM_UP_WEEK = {"start": "2020-12-21", "end": "2020-12-27"}


@dataclass(frozen=True)
class PlanCase:
    id: str
    split: str
    request: dict[str, Any]
    expect: dict[str, Any]


@dataclass
class ModelRun:
    spec: str
    served_by: set[str] = field(default_factory=set)
    cases: list[dict[str, Any]] = field(default_factory=list)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    latencies_s: list[float] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


def load_cases(read_jsonl) -> list[PlanCase]:
    """Route cases give intent and the planner's own breakdown; held-out cases give more."""
    cases = []
    for case in read_jsonl(ROUTE_CASES):
        expect: dict[str, Any] = {"intent": case["expect"]["intent"]}
        request = case["request"]
        if case["category"] != "drilldown" or request.get("breakdown"):
            planned = [c.split(":", 1)[1] for c in case["expect"]["calls"] if ":" in c]
            if case["expect"]["intent"] == "compare":
                expect["breakdown"] = planned[0] if planned else None
        else:
            expect["breakdown"] = None  # the drill-down loop, not the planner, picks these
        cases.append(PlanCase(case["id"], "tuning", request, expect))
    cases += [
        PlanCase(case["id"], "held_out", case["request"], case["expect"])
        for case in read_jsonl(PLANNER_CASES)
    ]
    return cases


def plan_fields(plan: Plan) -> dict[str, Any]:
    return {
        "intent": plan.intent.value,
        "breakdown": plan.breakdown.value if plan.breakdown else None,
        "clarify": plan.clarify.value if plan.clarify else None,
        "limit": plan.limit.value if plan.limit else None,
        "topic": plan.topic.value if plan.topic else None,
        "focus": (
            {"start": plan.focus.start.isoformat(), "end": plan.focus.end.isoformat()}
            if plan.focus
            else None
        ),
    }


def decision_contexts() -> list[tuple[str, DrillDownContext]]:
    warehouse = FixtureWarehouse()
    overview = overview_evidence(
        warehouse.get_overview(HOLIDAY_DROP, QueryBudget.starting_now(60.0)), "E1"
    )
    device = breakdown_evidence(
        warehouse.get_breakdown(HOLIDAY_DROP, Breakdown.DEVICE, QueryBudget.starting_now(60.0)),
        "E2",
    )
    both = (Breakdown.DEVICE, Breakdown.FIRST_USER_MEDIUM)
    return [
        ("first-decision", DrillDownContext(overview, (), both)),
        ("after-device", DrillDownContext(overview, (device,), (Breakdown.FIRST_USER_MEDIUM,))),
    ]


def run_model(spec: str, cases: list[PlanCase]) -> ModelRun:
    model = build_model(spec, DEFAULT_OLLAMA_URL)
    planner, decider, rules = ModelPlanner(model), ModelDrillDown(model), RuleDrillDown()
    run = ModelRun(spec)
    if (failure := _warm_up(model, run)) is not None:
        run.cases = [_graded(case, None, outage=failure) for case in cases]
        return run
    for case in cases:
        request = InvestigationRequest.model_validate(case.request)
        started = time.perf_counter()
        try:
            plan, trace = planner.plan_with_trace(request)
        except PlannerUnavailableError as error:
            run.latencies_s.append(time.perf_counter() - started)
            run.cases.append(_graded(case, None, outage=str(error)))
            continue
        run.latencies_s.append(trace.latency_s)
        _count(run, trace)
        graded = _graded(case, plan_fields(plan))
        graded |= {"attempts": trace.attempts, "rejected": trace.errors}
        run.cases.append(graded)
    for name, context in decision_contexts():
        decision, trace = decider.decide_with_trace(context)
        rule = rules.decide(context)
        _count(run, trace)
        run.decisions.append(
            {
                "id": name,
                "model": f"{decision.choice.value} ({decision.reason.value})",
                "rule": f"{rule.choice.value} ({rule.reason.value})",
                "agrees": decision.choice is rule.choice,
                "fallback": decision.fallback,
                "attempts": trace.attempts,
            }
        )
    return run


def _warm_up(model: StructuredModel, run: ModelRun) -> str | None:
    """One untimed call first, so loading the model into memory is not timed as planning.

    Its tokens are counted; it is excluded from accuracy and latency.
    """
    request = InvestigationRequest(question="How did revenue change?", focus=WARM_UP_WEEK)
    try:
        reply = model.generate(SYSTEM_PROMPT, planning_prompt(request), DRAFT_SCHEMA, 120.0)
    except ModelUnavailableError as error:
        return f"warm-up failed: {error}"
    run.input_tokens += reply.input_tokens
    run.output_tokens += reply.output_tokens
    return None


def _count(run: ModelRun, trace: CallTrace) -> None:
    run.input_tokens += trace.input_tokens
    run.output_tokens += trace.output_tokens
    if trace.served_by:
        run.served_by.add(trace.served_by)


def _graded(
    case: PlanCase, got: dict[str, Any] | None, outage: str | None = None
) -> dict[str, Any]:
    mismatches = (
        ["model unavailable"]
        if got is None
        else [
            f"{key}: expected {want!r}, got {got[key]!r}"
            for key, want in case.expect.items()
            if got[key] != want
        ]
    )
    return {
        "id": case.id,
        "split": case.split,
        "intent_ok": got is not None and got["intent"] == case.expect["intent"],
        "plan_ok": not mismatches,
        "mismatches": mismatches,
        "outage": outage,
        "plan": got,
    }


def summarise(run: ModelRun, percentiles) -> dict[str, Any]:
    def score(split: str, key: str) -> str:
        rows = [case for case in run.cases if case["split"] == split]
        return f"{sum(case[key] for case in rows)}/{len(rows)}"

    planned = [case for case in run.cases if not case["outage"]]
    repaired = sum(case.get("attempts", 0) > 1 for case in planned)
    unreadable = sum(
        case["plan"] is not None and case["plan"]["clarify"] == "unreadable" for case in run.cases
    )
    return {
        "model": run.spec,
        "served_by": sorted(run.served_by),
        "intent_tuning": score("tuning", "intent_ok"),
        "intent_held_out": score("held_out", "intent_ok"),
        "plan_tuning": score("tuning", "plan_ok"),
        "plan_held_out": score("held_out", "plan_ok"),
        "drilldown_agreement": (f"{sum(d['agrees'] for d in run.decisions)}/{len(run.decisions)}"),
        "drilldown_fallbacks": sum(d["fallback"] for d in run.decisions),
        "repair_rate": f"{repaired}/{len(planned)}",
        "unreadable": unreadable,
        "outages": sum(case["outage"] is not None for case in run.cases),
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "planning_latency_s": percentiles([round(s, 3) for s in run.latencies_s]),
    }


def run_planners(specs: list[str], read_jsonl, base_report, percentiles) -> dict[str, Any]:
    cases = load_cases(read_jsonl)
    runs = [run_model(spec, cases) for spec in specs]
    summaries = [summarise(run, percentiles) for run in runs]
    report = base_report("planners")
    report |= {
        "mode": "fixture",
        "planner": "model",
        "passed": True,
        "prompt_chars": len(SYSTEM_PROMPT),
        "summary": summaries,
        "runs": [
            {"model": run.spec, "cases": run.cases, "decisions": run.decisions} for run in runs
        ],
    }
    report["summary_markdown"] = markdown(report, runs)
    return report


def markdown(report: dict[str, Any], runs: list[ModelRun]) -> str:
    lines = [
        f"# Planner comparison ({report['run_at']})",
        "",
        "Same prompt, schema, repair rule and server precedence for every model. Intent and "
        "full-plan accuracy on 24 tuning cases (the prompt was adjusted on these) and 24 "
        "held-out cases (never used to change it). Drill-down agreement is with the "
        "deterministic rule decider. All models run locally on Ollama at no cost. Each model "
        "starts with one untimed warm-up call.",
        "",
        "| Model | Served by | Intent (held-out) | Plan (held-out) | Intent (tuning) "
        "| Plan (tuning) | Drill-down agreement | Repairs | Outages | Tokens in/out "
        "| p50 / p95 latency |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in report["summary"]:
        latency = s["planning_latency_s"]
        lines.append(
            f"| `{s['model']}` | {', '.join(s['served_by']) or 'n/a'} "
            f"| {s['intent_held_out']} | {s['plan_held_out']} | {s['intent_tuning']} "
            f"| {s['plan_tuning']} | {s['drilldown_agreement']} | {s['repair_rate']} "
            f"| {s['outages']} | {s['input_tokens']:,}/{s['output_tokens']:,} "
            f"| {latency['p50']} s / {latency['p95']} s |"
        )
    for run in runs:
        misses = [case for case in run.cases if not case["plan_ok"]]
        if misses:
            lines += ["", f"## Misses: `{run.spec}`", ""]
            lines += [
                f"- `{case['id']}` ({case['split']}): {'; '.join(case['mismatches'])}"
                for case in misses
            ]
    return "\n".join(lines)
