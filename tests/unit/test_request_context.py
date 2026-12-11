"""One deadline for every external call a request makes, and one ID on every log line."""

import json
import logging

import httpx
import pytest
from model_doubles import ScriptedModel
from unit.test_model_drilldown import FIRST
from unit.test_model_planner import ColdModel, draft

from investigator.contracts import InvestigationRequest
from investigator.drilldown import ModelDrillDown, RuleDrillDown
from investigator.embeddings import OllamaEmbedder
from investigator.models import ModelUnavailableError, OllamaModel
from investigator.planner import PLANNING_BUDGET_S, ModelPlanner, PlannerUnavailableError
from investigator.request_context import (
    OVERVIEW_RESERVE_S,
    JsonFormatter,
    cap,
    request_scope,
)
from investigator.retrieval import RetrievalError


def seconds_left(value: float):
    return request_scope("req-1", lambda: value)


def test_outside_a_request_each_adapter_keeps_its_own_limit() -> None:
    assert cap(8.0, reserve_s=100.0) == 8.0


def test_a_cold_load_leaves_time_for_planning_and_the_overview() -> None:
    model = ColdModel(draft(), clock=[0.0])
    with seconds_left(30.0):
        ModelPlanner(model).plan(InvestigationRequest(question="What counts as a session?"))
    assert model.load_timeouts == [30.0 - PLANNING_BUDGET_S - OVERVIEW_RESERVE_S]


def test_no_time_to_load_is_a_planner_outage_without_any_model_call() -> None:
    model = ColdModel(draft(), clock=[0.0])
    with seconds_left(15.0), pytest.raises(PlannerUnavailableError):
        ModelPlanner(model).plan(InvestigationRequest(question="What counts as a session?"))
    assert model.load_timeouts == [] and model.calls == []


def test_planning_never_gets_more_than_the_request_has_left() -> None:
    model = ScriptedModel(draft(intent="definition", topic="sessions"))
    with seconds_left(14.0):
        ModelPlanner(model).plan(InvestigationRequest(question="What counts as a session?"))
    assert model.calls[0]["timeout"] == pytest.approx(14.0 - OVERVIEW_RESERVE_S)


def test_a_nearly_expired_decision_uses_the_rule_without_a_model_call() -> None:
    model = ScriptedModel()
    context = FIRST
    with seconds_left(8.5):  # 0.5 s after keeping a breakdown's time: not worth a call
        decision, trace = ModelDrillDown(model).decide_with_trace(context)
    assert model.calls == [] and trace.attempts == 0
    assert decision.fallback and decision.choice == RuleDrillDown().decide(context).choice


def embedder(handler) -> OllamaEmbedder:
    built = OllamaEmbedder("http://ollama.test", "nomic-embed-text", timeout_s=5.0)
    built._client = httpx.Client(
        base_url="http://ollama.test", transport=httpx.MockTransport(handler)
    )
    return built


def test_slow_vector_search_gets_only_the_time_left() -> None:
    seen: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, json={"embeddings": [[0.1] * 768]})

    with seconds_left(12.0):
        embedder(handler).embed_query("sessions")
    assert seen == [pytest.approx(12.0 - OVERVIEW_RESERVE_S)]


def test_no_time_left_skips_the_embedding_call() -> None:
    calls: list[httpx.Request] = []
    with seconds_left(OVERVIEW_RESERVE_S), pytest.raises(RetrievalError):
        embedder(lambda request: calls.append(request) or httpx.Response(500)).embed_query("x")
    assert calls == []


def test_an_empty_embeddings_array_is_a_retrieval_error_not_an_index_error() -> None:
    empty = embedder(lambda request: httpx.Response(200, json={"embeddings": []}))
    with pytest.raises(RetrievalError):
        empty.embed_query("sessions")


def test_an_empty_batch_makes_no_network_call() -> None:
    calls: list[httpx.Request] = []
    quiet = embedder(lambda request: calls.append(request) or httpx.Response(500))
    assert quiet.embed_documents([]) == [] and calls == []


def test_the_served_model_is_recorded_apart_from_the_configured_tag() -> None:
    model = OllamaModel("http://ollama.test", "qwen3:8b")
    model._client = httpx.Client(
        base_url="http://ollama.test",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, json={"model": "qwen3:8b-q4_K_M", "message": {"content": "{}"}}
            )
        ),
    )
    reply = model.generate("system", "prompt", {}, 5.0)
    assert (model.model, reply.model) == ("qwen3:8b", "qwen3:8b-q4_K_M")


def test_a_model_error_inside_the_deadline_is_still_an_outage() -> None:
    with seconds_left(30.0), pytest.raises(PlannerUnavailableError):
        ModelPlanner(ScriptedModel(ModelUnavailableError("down"))).plan(
            InvestigationRequest(question="What counts as a session?")
        )


def test_log_lines_carry_the_request_id_and_extra_fields_as_json() -> None:
    record = logging.makeLogRecord(
        {"name": "investigator.analytics.bigquery", "msg": "bigquery job finished"}
    )
    record.job_id, record.processed_bytes = "carttrace-1", 1024
    with seconds_left(30.0):
        line = json.loads(JsonFormatter().format(record))
    assert line["request_id"] == "req-1"
    assert (line["job_id"], line["processed_bytes"]) == ("carttrace-1", 1024)
