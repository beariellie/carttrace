"""A scripted stand-in for the structured-output model port."""

from typing import Any

from investigator.models import ModelReply


class ScriptedModel:
    """Returns the scripted replies in order and records every call."""

    provider = "fake"
    model = "scripted"

    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def generate(self, system, prompt, schema, timeout_s) -> ModelReply:
        call = {"system": system, "prompt": prompt, "schema": schema, "timeout": timeout_s}
        self.calls.append(call)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ModelReply(reply, input_tokens=100, output_tokens=20, model="scripted")
