import json

import httpx
import pytest

from investigator.models import ModelUnavailableError, OllamaModel, build_model

SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}


def ollama(handler) -> OllamaModel:
    model = OllamaModel("http://ollama.test", "qwen3:4b")
    model._client = httpx.Client(
        base_url="http://ollama.test", transport=httpx.MockTransport(handler)
    )
    return model


def test_ollama_sends_the_schema_and_turns_reasoning_off() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "message": {"content": '{"a": 1}'},
                "done_reason": "stop",
                "prompt_eval_count": 321,
                "eval_count": 12,
            },
        )

    reply = ollama(handler).generate("sys", "user", SCHEMA, timeout_s=5)
    assert (reply.text, reply.input_tokens, reply.output_tokens) == ('{"a": 1}', 321, 12)
    body = seen[0]
    assert body["format"] == SCHEMA and body["think"] is False and body["stream"] is False
    assert body["options"] == {"temperature": 0, "num_predict": 500}
    assert body["keep_alive"] == "30m"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="boom"),
        httpx.Response(200, json={"oops": True}),
        httpx.Response(200, json={"message": {"content": "{"}, "done_reason": "length"}),
    ],
)
def test_ollama_failures_are_model_outages(response: httpx.Response) -> None:
    with pytest.raises(ModelUnavailableError):
        ollama(lambda request: response).generate("s", "u", SCHEMA, timeout_s=5)


def test_prepare_skips_a_loaded_model() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"models": [{"name": "qwen3:4b", "model": "qwen3:4b"}]})

    ollama(handler).prepare()
    assert calls == ["/api/ps"]


def test_prepare_loads_a_cold_model_with_its_own_limit() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.extensions["timeout"]["read"], request.content))
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        return httpx.Response(200, json={"done": True})

    ollama(handler).prepare(timeout_s=45)
    assert [path for path, _, _ in seen] == ["/api/ps", "/api/chat"]
    load = json.loads(seen[1][2])
    assert seen[1][1] == 45 and load == {"model": "qwen3:4b", "messages": [], "keep_alive": "30m"}


def test_a_failed_load_is_a_model_outage() -> None:
    with pytest.raises(ModelUnavailableError, match="could not load"):
        ollama(lambda request: httpx.Response(500, text="no")).prepare()


def test_model_specs_choose_the_adapter() -> None:
    model = build_model("ollama:qwen3:8b", "http://ollama.test")
    assert isinstance(model, OllamaModel) and model.model == "qwen3:8b"
    for spec in ("hosted:model", "other:model-1", "ollama:"):
        with pytest.raises(ValueError, match="use ollama"):
            build_model(spec, "http://ollama.test")
