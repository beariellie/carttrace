"""The structured-output model port and its adapters (spec §4).

The planner and the drill-down decider ask a model for one JSON object that matches a JSON
schema. Everything model-specific sits behind `StructuredModel`, so the planner comparison
can swap models through configuration alone. The only adapter is a local Ollama model, so
planning and drill-down decisions cost nothing and send nothing off the machine.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from pydantic import ValidationError

from investigator.request_context import cap

MAX_ATTEMPTS = 2  # one call plus one schema repair (spec §5 and §8)


class ModelUnavailableError(Exception):
    """The model could not be reached, timed out, refused, or was cut off."""


@dataclass(frozen=True)
class ModelReply:
    text: str
    input_tokens: int
    output_tokens: int
    model: str


class StructuredModel(Protocol):
    provider: str
    model: str

    def generate(
        self, system: str, prompt: str, schema: dict[str, Any], timeout_s: float
    ) -> ModelReply: ...


KEEP_ALIVE = "30m"
# Loading a model from disk is not planning: it gets its own limit, inside the request
# deadline, so the planning budget measures only the planning call and its repair.
LOAD_TIMEOUT_S = 45.0


class OllamaModel:
    """A local Ollama model with JSON-schema constrained output (`POST /api/chat`)."""

    provider = "ollama"

    def __init__(self, base_url: str, model: str, max_output_tokens: int = 500) -> None:
        self.model = model
        self._client = httpx.Client(base_url=base_url)
        self._max_output_tokens = max_output_tokens

    def prepare(self, timeout_s: float = LOAD_TIMEOUT_S) -> None:
        """Load the model if Ollama has unloaded it, before the planning budget starts.

        A cold 8B model can take longer to load than the whole planning budget, which made
        the first question after startup or a long idle spell fail. Checking costs one
        millisecond-scale request; loading uses Ollama's empty-chat load.
        """
        try:
            running = self._client.get("/api/ps", timeout=2.0).json().get("models", [])
            if any(self.model in (entry.get("name"), entry.get("model")) for entry in running):
                return
            body = {"model": self.model, "messages": [], "keep_alive": KEEP_ALIVE}
            self._client.post("/api/chat", json=body, timeout=timeout_s).raise_for_status()
        except (httpx.HTTPError, ValueError, AttributeError) as error:
            raise ModelUnavailableError(
                f"ollama {self.model}: could not load ({type(error).__name__})"
            ) from error

    def generate(
        self, system: str, prompt: str, schema: dict[str, Any], timeout_s: float
    ) -> ModelReply:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "format": schema,
            "stream": False,
            # Planning is a short classification; hidden reasoning would only add latency.
            "think": False,
            "options": {"temperature": 0, "num_predict": self._max_output_tokens},
            # Ollama unloads an idle model after 5 minutes by default; keep it resident.
            "keep_alive": KEEP_ALIVE,
        }
        try:
            response = self._client.post("/api/chat", json=body, timeout=timeout_s)
            response.raise_for_status()
            data = response.json()
            text = data["message"]["content"]
        except (httpx.HTTPError, KeyError, ValueError) as error:
            raise ModelUnavailableError(f"ollama {self.model}: {type(error).__name__}") from error
        if data.get("done_reason") == "length":
            raise ModelUnavailableError(f"ollama {self.model}: output hit the token limit")
        return ModelReply(
            text=text,
            input_tokens=int(data.get("prompt_eval_count", 0)),
            output_tokens=int(data.get("eval_count", 0)),
            # What Ollama says it served, which can differ from the configured tag.
            model=str(data.get("model") or self.model),
        )


def prepare(model: StructuredModel, reserve_s: float = 0.0) -> None:
    """Load the model first when its adapter supports it (raises ModelUnavailableError).

    The load may use at most the request's remaining time minus `reserve_s`, which the caller
    keeps for the work after loading, so a slow load cannot run the request past its deadline.
    """
    load = getattr(model, "prepare", None)
    if load is None:
        return
    timeout_s = cap(LOAD_TIMEOUT_S, reserve_s)
    if timeout_s <= 0:
        raise ModelUnavailableError("no time left in the request to load the model")
    load(timeout_s)


def build_model(spec: str, ollama_base_url: str) -> StructuredModel:
    """`ollama:<model>`, for example `ollama:qwen3:8b`."""
    provider, _, model = spec.partition(":")
    if provider != "ollama" or not model:
        raise ValueError(f"unknown model spec {spec!r}; use ollama:<model>")
    return OllamaModel(ollama_base_url, model)


@dataclass
class CallTrace:
    """What one bounded model call cost: attempts, tokens, latency and rejected replies."""

    attempts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_s: float = 0.0
    errors: list[str] = field(default_factory=list)
    served_by: str | None = None  # the exact model the server reports

    @property
    def repaired(self) -> bool:
        return self.attempts > 1

    def log_fields(self) -> dict[str, object]:
        """For a structured log line: cost and outcome only, never the prompt or reply."""
        return {
            "attempts": self.attempts,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "latency_s": round(self.latency_s, 3),
            "served_by": self.served_by,
            "errors": len(self.errors),
        }


def structured_call[T](
    model: StructuredModel,
    system: str,
    prompt: str,
    schema: dict[str, Any],
    parse: Callable[[dict[str, Any]], T],
    budget_s: float,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[T | None, CallTrace]:
    """Ask once, repair once if the reply fails `parse`, all inside `budget_s`.

    Returns None when both replies are unusable or the budget runs out. Raises
    ModelUnavailableError when the model itself fails, so callers can tell the two apart.
    """
    trace = CallTrace()
    started = clock()
    request = prompt
    try:
        for _ in range(MAX_ATTEMPTS):
            remaining = budget_s - (clock() - started)
            if remaining <= 0:
                trace.errors.append("planning budget used up")
                break
            trace.attempts += 1
            remaining = cap(remaining)  # never past the request's own deadline
            if remaining <= 0:
                trace.errors.append("request deadline reached")
                break
            reply = model.generate(system, request, schema, remaining)
            trace.input_tokens += reply.input_tokens
            trace.output_tokens += reply.output_tokens
            trace.served_by = reply.model
            try:
                return parse(parse_json_object(reply.text)), trace
            except ValueError as error:  # pydantic's ValidationError is a ValueError
                trace.errors.append(describe_error(error))
                request = (
                    f"{prompt}\n\nYour previous reply was rejected: {describe_error(error)}\n"
                    f"Previous reply: {reply.text[:500]}\n"
                    "Reply again with one JSON object that matches the schema exactly."
                )
        return None, trace
    finally:
        trace.latency_s = clock() - started


def describe_error(error: Exception) -> str:
    if isinstance(error, ValidationError):
        problems = [
            f"{'.'.join(map(str, item['loc'])) or 'reply'}: {item['msg']}"
            for item in error.errors()
        ]
        return "; ".join(problems[:5])
    return str(error)[:200]


def parse_json_object(text: str) -> dict[str, Any]:
    """The reply as a JSON object, or a ValueError the repair prompt can quote."""
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("the reply must be a single JSON object")
    return value
